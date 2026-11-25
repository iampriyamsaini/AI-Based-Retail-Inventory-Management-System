import math
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles
from pydantic import BaseModel, Field, field_validator
from datetime import datetime
from pymongo.errors import PyMongoError
from app.database import db, client

router = APIRouter(
    prefix="/wastage",
    tags=["Wastage"],
    dependencies=[Depends(get_current_user)]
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


def clean_document(document):
    if document:
        document.pop("_id", None)
    return document


@router.get("/")
def get_wastage_records():
    records = list(
        wastage_collection.find().sort("_id", -1)
    )

    return [clean_document(record) for record in records]


@router.post("/")
def record_wastage(
    data: WastageRequest,
    current_user: dict = Depends(require_roles("Admin", "Manager"))
):

    def transaction_work(session):
        product = products_collection.find_one(
            {"id": data.productId},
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

        status = (
            "Out of Stock" if updated == 0
            else "Low Stock" if updated <= min_stock
            else "In Stock"
        )

        now = datetime.utcnow()
        date_text = now.strftime("%Y-%m-%d %H:%M")

        result = products_collection.update_one(
            {
                "_id": product["_id"],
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
            "performedBy": current_user["fullName"]
        }

        transactions_collection.insert_one(
            transaction,
            session=session
        )

        wastage_record = {
            "id": f"WST-{now.strftime('%Y%m%d%H%M%S%f')}",
            "productId": product["id"],
            "productName": product_name,
            "quantity": quantity,
            "costLost": cost_lost,
            "reason": data.reason,
            "disposalMethod": data.disposalMethod or "",
            "authorizedBy": current_user["fullName"],
            "date": now.strftime("%Y-%m-%d")
        }

        wastage_collection.insert_one(
            wastage_record,
            session=session
        )

        updated_product = products_collection.find_one(
            {"_id": product["_id"]},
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

    except PyMongoError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Wastage recording failed: {str(error)}"
        )
