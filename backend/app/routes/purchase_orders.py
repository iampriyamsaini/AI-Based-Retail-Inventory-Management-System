
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles
from pydantic import BaseModel, Field, StrictInt, field_validator
from datetime import datetime
from typing import List
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError, DuplicateKeyError
from app.database import db, client

router = APIRouter(
    prefix="/purchase-orders",
    tags=["Purchase Orders"],
    dependencies=[Depends(get_current_user)]
)

purchase_orders_collection = db["purchase_orders"]
products_collection = db["products"]
suppliers_collection = db["suppliers"]
transactions_collection = db["transactions"]
po_counters_collection = db["po_counters"]


class PurchaseOrderItem(BaseModel):
    productId: str
    name: str | None = None
    quantity: StrictInt = Field(gt=0)
    unitCost: float = Field(ge=0, allow_inf_nan=False)
    totalCost: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    receivedQuantity: StrictInt = Field(default=0, ge=0)

    @field_validator("unitCost", "totalCost", mode="before")
    @classmethod
    def validate_costs(cls, value):
        if value is None:
            return value

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Cost must be a valid number")

        return value


class PurchaseOrderRequest(BaseModel):
    supplierId: str
    supplierName: str | None = None
    expectedDelivery: str
    notes: str | None = None
    totalAmount: float = Field(ge=0, allow_inf_nan=False)
    items: List[PurchaseOrderItem] = Field(min_length=1)

    @field_validator("totalAmount", mode="before")
    @classmethod
    def validate_total_amount(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Total amount must be a valid number")

        return value



class StatusRequest(BaseModel):
    status: str


class ReceiveRequest(BaseModel):
    receivedQuantities: dict[str, StrictInt]


def clean_document(document):
    if document:
        document.pop("_id", None)
    return document





def get_next_po_number():
    current_year = datetime.utcnow().year
    year_prefix = f"PO-{current_year}-"

    existing_orders = purchase_orders_collection.find(
        {"poNumber": {"$regex": f"^{year_prefix}\\d+$"}},
        {"poNumber": 1}
    )

    max_sequence = 0

    for order in existing_orders:
        try:
            sequence = int(order["poNumber"].split("-")[-1])
            max_sequence = max(max_sequence, sequence)
        except (ValueError, IndexError):
            continue

    try:
        po_counters_collection.update_one(
            {"_id": current_year},
            {"$max": {"sequence": max_sequence}},
            upsert=True
        )
    except DuplicateKeyError:
        po_counters_collection.update_one(
            {"_id": current_year},
            {"$max": {"sequence": max_sequence}}
        )

    counter = po_counters_collection.find_one_and_update(
        {"_id": current_year},
        {"$inc": {"sequence": 1}},
        return_document=ReturnDocument.AFTER
    )

    if not counter:
        raise RuntimeError("Failed to generate Purchase Order number")

    return f"{year_prefix}{counter['sequence']:03d}"






@router.get("/")
def get_purchase_orders():
    orders = list(
        purchase_orders_collection.find().sort("_id", -1)
    )

    return [clean_document(order) for order in orders]


@router.post(
    "/",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def create_purchase_order(data: PurchaseOrderRequest):
    supplier = suppliers_collection.find_one(
        {"id": data.supplierId}
    )

    if not supplier:
        raise HTTPException(status_code=404, detail="Supplier not found")

    if supplier.get("status") != "Active":
        raise HTTPException(status_code=400, detail="Supplier is inactive")




    try:
        expected_date = datetime.strptime(data.expectedDelivery, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Expected delivery date must be in YYYY-MM-DD format"
        )

    if expected_date.date() < datetime.utcnow().date():
        raise HTTPException(
            status_code=400,
            detail="Expected delivery date cannot be in the past"
        )




    product_ids = [item.productId for item in data.items]

    if len(product_ids) != len(set(product_ids)):
        raise HTTPException(
            status_code=400,
            detail="Duplicate products in purchase order are not allowed"
        )

    validated_items = []
    calculated_total = 0

    for item in data.items:
        product = products_collection.find_one(
            {"id": item.productId}
        )

        if not product:
            raise HTTPException(
                status_code=404,
                detail=f"Product not found: {item.productId}"
            )

        total_cost = round(item.quantity * item.unitCost, 2)
        calculated_total += total_cost

        validated_items.append({
            "productId": product["id"],
            "name": product["name"],
            "quantity": item.quantity,
            "unitCost": item.unitCost,
            "totalCost": total_cost,
            "receivedQuantity": 0
        })

    calculated_total = round(calculated_total, 2)

    if abs(calculated_total - data.totalAmount) > 0.01:
        raise HTTPException(
            status_code=400,
            detail="Purchase order total does not match item totals"
        )

    now = datetime.utcnow()

    order = {
        "id": f"PO-{now.strftime('%Y%m%d%H%M%S%f')}",
        "poNumber": get_next_po_number(),
        "supplierId": supplier["id"],
        "supplierName": supplier["name"],
        "status": "Pending",
        "orderDate": now.strftime("%Y-%m-%d"),
        "expectedDelivery": data.expectedDelivery,
        "deliveredDate": None,
        "totalAmount": calculated_total,
        "notes": data.notes,
        "items": validated_items
    }

    purchase_orders_collection.insert_one(order)

    return clean_document(order)


@router.put(
    "/{po_id}/status",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def update_purchase_order_status(po_id: str, data: StatusRequest):
    if data.status not in ["Approved", "Rejected"]:
        raise HTTPException(
            status_code=400,
            detail="Status must be Approved or Rejected"
        )

    order = purchase_orders_collection.find_one({"id": po_id})

    if not order:
        raise HTTPException(status_code=404, detail="Purchase Order not found")

    if order.get("status") != "Pending":
        raise HTTPException(
            status_code=400,
            detail="Only Pending purchase orders can be approved or rejected"
        )

    result = purchase_orders_collection.update_one(
        {"id": po_id, "status": "Pending"},
        {"$set": {"status": data.status}}
    )

    if result.modified_count != 1:
        raise HTTPException(
            status_code=409,
            detail="Purchase Order status was changed by another request"
        )

    return clean_document(
        purchase_orders_collection.find_one({"id": po_id})
    )




@router.post(
    "/{po_id}/receive",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def receive_purchase_order_items(po_id: str, data: ReceiveRequest):

    def transaction_work(session):
        order = purchase_orders_collection.find_one(
            {"id": po_id},
            session=session
        )

        if not order:
            raise HTTPException(status_code=404, detail="Purchase Order not found")

        if order.get("status") not in ["Approved", "Partially Received"]:
            raise HTTPException(
                status_code=400,
                detail="Only Approved or Partially Received orders can receive stock"
            )

        if not data.receivedQuantities:
            raise HTTPException(status_code=400, detail="No quantities provided")

        items = order.get("items", [])
        product_ids = [item["productId"] for item in items]

        if len(product_ids) != len(set(product_ids)):
            raise HTTPException(
                status_code=400,
                detail="Duplicate products in purchase order are not supported"
            )

        item_map = {item["productId"]: item for item in items}

        for product_id, quantity in data.receivedQuantities.items():
            if product_id not in item_map:
                raise HTTPException(
                    status_code=400,
                    detail=f"Product {product_id} does not belong to this order"
                )

            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
                raise HTTPException(
                    status_code=400,
                    detail="Received quantities must be non-negative integers"
                )

            item = item_map[product_id]
            remaining = item["quantity"] - item.get("receivedQuantity", 0)

            if quantity > remaining:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot receive {quantity} units of {product_id}. Remaining: {remaining}"
                )

        if not any(qty > 0 for qty in data.receivedQuantities.values()):
            raise HTTPException(
                status_code=400,
                detail="At least one received quantity must be greater than zero"
            )

        updated_items = []

        for item in items:
            updated_item = dict(item)
            quantity = data.receivedQuantities.get(item["productId"], 0)

            if quantity > 0:
                product = products_collection.find_one(
                    {"id": item["productId"]},
                    session=session
                )

                if not product:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Product not found: {item['productId']}"
                    )

                previous = product.get("currentStock", 0)
                updated = previous + quantity
                min_stock = product.get("minStockLevel", 0)

                status = (
                    "Out of Stock" if updated == 0
                    else "Low Stock" if updated <= min_stock
                    else "In Stock"
                )

                result = products_collection.update_one(
                    {
                        "_id": product["_id"],
                        "currentStock": previous
                    },
                    {
                        "$inc": {"currentStock": quantity},
                        "$set": {"status": status}
                    },
                    session=session
                )

                if result.matched_count != 1:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Product stock update failed: {item['productId']}"
                    )

                updated_item["receivedQuantity"] = (
                    item.get("receivedQuantity", 0) + quantity
                )

                now = datetime.utcnow()

                transactions_collection.insert_one(
                    {
                        "id": f"TX-{now.strftime('%Y%m%d%H%M%S%f')}",
                        "productId": product["id"],
                        "productName": product["name"],
                        "sku": product["sku"],
                        "type": "Stock In",
                        "quantity": quantity,
                        "previousStock": previous,
                        "updatedStock": updated,
                        "date": now.strftime("%Y-%m-%d %H:%M"),
                        "reason": f"PO Goods Received - {order['poNumber']}",
                        "performedBy": "Receiving Staff"
                    },
                    session=session
                )

            updated_items.append(updated_item)

        all_received = all(
            item.get("receivedQuantity", 0) >= item["quantity"]
            for item in updated_items
        )

        new_status = "Completed" if all_received else "Partially Received"

        update_fields = {
            "items": updated_items,
            "status": new_status
        }

        if all_received:
            update_fields["deliveredDate"] = datetime.utcnow().strftime("%Y-%m-%d")

        result = purchase_orders_collection.update_one(
            {
                "_id": order["_id"],
                "status": order["status"],
                "items": order["items"]
            },
            {"$set": update_fields},
            session=session
        )

        if result.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="Purchase Order changed during receiving. Please retry."
            )

        return purchase_orders_collection.find_one(
            {"id": po_id},
            session=session
        )

    try:
        with client.start_session() as session:
            updated_order = session.with_transaction(transaction_work)

        return clean_document(updated_order)

    except HTTPException:
        raise

    except PyMongoError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Goods receiving failed: {str(error)}"
        )









@router.post(
    "/migrate",
    dependencies=[Depends(require_roles("Admin"))]
)
def migrate_purchase_orders(orders: List[dict]):
    migrated = 0
    skipped = 0

    for order in orders:
        order_id = order.get("id")

        if not order_id or not order.get("poNumber"):
            skipped += 1
            continue

        if purchase_orders_collection.find_one({"id": str(order_id)}):
            skipped += 1
            continue

        supplier = suppliers_collection.find_one(
            {"id": order.get("supplierId")}
        )

        if not supplier:
            skipped += 1
            continue

        valid_items = True

        for item in order.get("items", []):
            product = products_collection.find_one(
                {"id": item.get("productId")}
            )

            if not product:
                valid_items = False
                break

        if not valid_items or not order.get("items"):
            skipped += 1
            continue

        order.pop("_id", None)
        order["id"] = str(order_id)

        purchase_orders_collection.insert_one(order)
        migrated += 1

    return {
        "message": "Purchase Order migration completed",
        "migrated_count": migrated,
        "skipped_count": skipped
    }
