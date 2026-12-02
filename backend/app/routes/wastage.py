import math
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pydantic import BaseModel, Field, field_validator
from datetime import datetime
from pymongo.errors import PyMongoError
from app.database import db, client
from app.timeutils import local_date, resolve_timezone

router = APIRouter(
    prefix="/wastage",
    tags=["Wastage"]
)

products_collection = db["products"]
transactions_collection = db["transactions"]
wastage_collection = db["wastage"]


class WastageRequest(BaseModel):
    productId: str
    quantity: float = Field(gt=0, allow_inf_nan=False)
    reason: str = Field(min_length=1)
    disposalMethod: str | None = None
    authorizedBy: str | None = None

    @field_validator("productId", "reason")
    @classmethod
    def validate_required_text(cls, value):
        value = value.strip()

        if not value:
            raise ValueError("This field cannot be empty or whitespace.")

        return value


class WastageUpdateRequest(BaseModel):
    """Editable fields of a manually recorded wastage entry.

    The product is intentionally not editable: a write-off belongs to the
    product whose stock was actually reduced, so a correction must target
    that same product rather than silently moving the loss.
    """

    quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    reason: str | None = Field(default=None, min_length=1)
    disposalMethod: str | None = None

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value):
        if value is None:
            return value

        value = value.strip()

        if not value:
            raise ValueError("This field cannot be empty or whitespace.")

        return value


def clean_document(document):
    if document:
        document.pop("_id", None)
    return document


def stock_status(updated, min_stock):
    return (
        "Out of Stock" if updated == 0
        else "Low Stock" if updated <= min_stock
        else "In Stock"
    )


@router.get("/")
def get_wastage_records(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    records = list(
        wastage_collection.find(
            {"businessId": business_id}
        ).sort("_id", -1)
    )

    return [clean_document(record) for record in records]


@router.post("/")
def record_wastage(
    data: WastageRequest,
    current_user: dict = Depends(require_roles("Admin", "Manager", "Staff"))
):
    business_id = get_business_id(current_user)

    def transaction_work(session):
        product = products_collection.find_one(
            {"id": data.productId, "businessId": business_id},
            session=session
        )

        if not product:
            raise HTTPException(
                status_code=404,
                detail="Product not found"
            )

        try:
            previous = float(product.get("currentStock", 0))
            min_stock = float(product.get("minStockLevel", 0))
            purchase_price = float(product.get("purchasePrice", 0))
            quantity = float(data.quantity)

        except (TypeError, ValueError):
            raise HTTPException(
                status_code=500,
                detail="Product contains invalid numeric inventory data."
            )

        if not all(math.isfinite(value) for value in [previous, min_stock, purchase_price, quantity]):
            raise HTTPException(
                status_code=500,
                detail="Product contains non-finite numeric inventory data."
            )

        if previous < 0 or min_stock < 0 or purchase_price < 0:
            raise HTTPException(
                status_code=500,
                detail="Product contains negative inventory data."
            )

        if quantity > previous:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot write off {quantity} units. Only {previous} units available."
            )

        updated = previous - quantity

        status = stock_status(updated, min_stock)

        now = datetime.utcnow()
        date_text = now.strftime("%Y-%m-%d %H:%M")

        result = products_collection.update_one(
            {
                "_id": product["_id"],
                "businessId": business_id,
                "currentStock": product.get("currentStock", 0)
            },
            {
                "$set": {
                    "currentStock": updated,
                    "status": status
                }
            },
            session=session
        )

        if result.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="Product stock changed. Please retry."
            )

        product_name = product["name"]
        cost_lost = purchase_price * quantity

        transaction = {
            "id": f"TX-{now.strftime('%Y%m%d%H%M%S%f')}",
            "productId": product["id"],
            "productName": product_name,
            "sku": product.get("sku", ""),
            "type": "Stock Out",
            "quantity": quantity,
            "previousStock": previous,
            "updatedStock": updated,
            "date": date_text,
            "reason": f"Wastage Write-Off: {data.reason}",
            "performedBy": current_user["fullName"],
            "businessId": business_id
        }

        transactions_collection.insert_one(
            transaction,
            session=session
        )

        wastage_record = {
            "id": f"WST-{now.strftime('%Y%m%d%H%M%S%f')}",
            "productId": product["id"],
            "productName": product_name,
            "sku": product.get("sku", ""),
            "quantity": quantity,
            "costLost": cost_lost,
            "reason": data.reason,
            "disposalMethod": data.disposalMethod or "",
            "authorizedBy": current_user["fullName"],
            # Day-only field: dated on the business's local calendar so the
            # write-off is reported on the day the business saw it.
            "date": local_date(now, resolve_timezone(current_user)).isoformat(),
            "businessId": business_id,
            # Manual / expiry write-off. Damaged-product returns are written
            # with source "Sales Return" so the two stay distinguishable
            # while remaining visible in a single Wastage Records view.
            "source": "Manual Write-Off"
        }

        wastage_collection.insert_one(
            wastage_record,
            session=session
        )

        updated_product = products_collection.find_one(
            {"_id": product["_id"], "businessId": business_id},
            session=session
        )

        return {
            "wastage": clean_document(wastage_record),
            "product": clean_document(updated_product),
            "transaction": clean_document(transaction)
        }

    try:
        with client.start_session() as session:
            result = session.with_transaction(transaction_work)

        return result

    except HTTPException:
        raise

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Wastage recording failed. Please try again."
        )


@router.put("/{wastage_id}")
def update_wastage(
    wastage_id: str,
    data: WastageUpdateRequest,
    current_user: dict = Depends(require_roles("Admin", "Manager", "Staff"))
):
    """Edit a manually recorded write-off and keep stock in step.

    Only the *delta* between the old and new quantity is applied to inventory
    and recorded as a ledger transaction, so the original write-off and the
    correction are both auditable and stock is never adjusted twice. Records
    auto-created from a Sales Return are owned by that return and cannot be
    edited here, which prevents duplicate inventory adjustments.
    """
    business_id = get_business_id(current_user)

    def transaction_work(session):
        record = wastage_collection.find_one(
            {"id": wastage_id, "businessId": business_id},
            session=session
        )

        if not record:
            raise HTTPException(
                status_code=404,
                detail="Wastage record not found"
            )

        if record.get("source") == "Sales Return":
            raise HTTPException(
                status_code=409,
                detail=(
                    "This wastage entry was created from a Sales Return and is "
                    "managed by that return. Edit the return instead."
                )
            )

        product = products_collection.find_one(
            {"id": record.get("productId"), "businessId": business_id},
            session=session
        )

        if not product:
            raise HTTPException(
                status_code=404,
                detail="Product not found"
            )

        try:
            previous = float(product.get("currentStock", 0))
            min_stock = float(product.get("minStockLevel", 0))
            purchase_price = float(product.get("purchasePrice", 0))
            old_quantity = float(record.get("quantity", 0))
            new_quantity = (
                float(data.quantity) if data.quantity is not None else old_quantity
            )
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=500,
                detail="Product contains invalid numeric inventory data."
            )

        if not all(
            math.isfinite(value)
            for value in [previous, min_stock, purchase_price, old_quantity, new_quantity]
        ):
            raise HTTPException(
                status_code=500,
                detail="Product contains non-finite numeric inventory data."
            )

        delta = new_quantity - old_quantity

        if delta > previous:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot increase the write-off by {delta:g} units. "
                    f"Only {previous:g} units available."
                )
            )

        updated = previous - delta

        result = products_collection.update_one(
            {
                "_id": product["_id"],
                "businessId": business_id,
                "currentStock": product.get("currentStock", 0)
            },
            {
                "$set": {
                    "currentStock": updated,
                    "status": stock_status(updated, min_stock)
                }
            },
            session=session
        )

        if result.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="Product stock changed. Please retry."
            )

        now = datetime.utcnow()

        updates = {
            "quantity": new_quantity,
            "costLost": purchase_price * new_quantity,
            "lastEditedAt": now,
            "lastEditedBy": current_user["fullName"]
        }

        if data.reason is not None:
            updates["reason"] = data.reason

        if data.disposalMethod is not None:
            updates["disposalMethod"] = data.disposalMethod

        wastage_collection.update_one(
            {"id": wastage_id, "businessId": business_id},
            {"$set": updates},
            session=session
        )

        transaction = None

        if delta != 0:
            transaction = {
                "id": f"TX-{now.strftime('%Y%m%d%H%M%S%f')}",
                "productId": product["id"],
                "productName": product["name"],
                "sku": product.get("sku", ""),
                "type": "Stock Out" if delta > 0 else "Stock In",
                "quantity": abs(delta),
                "previousStock": previous,
                "updatedStock": updated,
                "date": now.strftime("%Y-%m-%d %H:%M"),
                "reason": f"Wastage Adjustment: {updates.get('reason', record.get('reason', ''))}",
                "performedBy": current_user["fullName"],
                "businessId": business_id
            }

            transactions_collection.insert_one(transaction, session=session)

        updated_record = wastage_collection.find_one(
            {"id": wastage_id, "businessId": business_id},
            session=session
        )

        updated_product = products_collection.find_one(
            {"_id": product["_id"], "businessId": business_id},
            session=session
        )

        return {
            "wastage": clean_document(updated_record),
            "product": clean_document(updated_product),
            "transaction": clean_document(transaction) if transaction else None
        }

    try:
        with client.start_session() as session:
            return session.with_transaction(transaction_work)

    except HTTPException:
        raise

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Wastage update failed. Please try again."
        )


@router.delete("/{wastage_id}")
def delete_wastage(
    wastage_id: str,
    current_user: dict = Depends(require_roles("Admin", "Manager", "Staff"))
):
    """Delete a manually recorded write-off and restore the written-off stock.

    The reversal is posted to the inventory ledger as a ``Stock In`` movement,
    so the audit trail of the stock change survives the record's removal.
    Sales-Return-sourced entries are managed by the return and cannot be
    deleted here (deleting them would double the inventory adjustment).
    """
    business_id = get_business_id(current_user)

    def transaction_work(session):
        record = wastage_collection.find_one(
            {"id": wastage_id, "businessId": business_id},
            session=session
        )

        if not record:
            raise HTTPException(
                status_code=404,
                detail="Wastage record not found"
            )

        if record.get("source") == "Sales Return":
            raise HTTPException(
                status_code=409,
                detail=(
                    "This wastage entry was created from a Sales Return and is "
                    "managed by that return. Delete the return instead."
                )
            )

        try:
            quantity = float(record.get("quantity", 0) or 0)
        except (TypeError, ValueError):
            quantity = 0.0

        product = products_collection.find_one(
            {"id": record.get("productId"), "businessId": business_id},
            session=session
        )

        transaction = None
        updated_product = None

        if product and quantity > 0:
            try:
                previous = float(product.get("currentStock", 0))
                min_stock = float(product.get("minStockLevel", 0))
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=500,
                    detail="Product contains invalid numeric inventory data."
                )

            if not all(math.isfinite(value) for value in [previous, min_stock, quantity]):
                raise HTTPException(
                    status_code=500,
                    detail="Product contains non-finite numeric inventory data."
                )

            updated = previous + quantity

            result = products_collection.update_one(
                {
                    "_id": product["_id"],
                    "businessId": business_id,
                    "currentStock": product.get("currentStock", 0)
                },
                {
                    "$set": {
                        "currentStock": updated,
                        "status": stock_status(updated, min_stock)
                    }
                },
                session=session
            )

            if result.modified_count != 1:
                raise HTTPException(
                    status_code=409,
                    detail="Product stock changed. Please retry."
                )

            now = datetime.utcnow()

            transaction = {
                "id": f"TX-{now.strftime('%Y%m%d%H%M%S%f')}",
                "productId": product["id"],
                "productName": product["name"],
                "sku": product.get("sku", ""),
                "type": "Stock In",
                "quantity": quantity,
                "previousStock": previous,
                "updatedStock": updated,
                "date": now.strftime("%Y-%m-%d %H:%M"),
                "reason": f"Wastage Write-Off Reversed: {record.get('reason', '')}",
                "performedBy": current_user["fullName"],
                "businessId": business_id
            }

            transactions_collection.insert_one(transaction, session=session)

            updated_product = products_collection.find_one(
                {"_id": product["_id"], "businessId": business_id},
                session=session
            )

        wastage_collection.delete_one(
            {"id": wastage_id, "businessId": business_id},
            session=session
        )

        return {
            "deletedId": wastage_id,
            "product": clean_document(updated_product),
            "transaction": clean_document(transaction) if transaction else None
        }

    try:
        with client.start_session() as session:
            return session.with_transaction(transaction_work)

    except HTTPException:
        raise

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Wastage deletion failed. Please try again."
        )
