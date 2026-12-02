
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from datetime import datetime
from pydantic import BaseModel, Field
from app.database import db

router = APIRouter(
    prefix="/inventory",
    tags=["Inventory"]
)

products_collection = db["products"]
transactions_collection = db["transactions"]


class InventoryRequest(BaseModel):
    productId: str
    quantity: float | None = Field(default=None, gt=0)
    updatedQuantity: float | None = Field(default=None, ge=0)
    reason: str | None = None
    performedBy: str | None = None


def update_product_stock(business_id, product_id, new_stock):
    product = products_collection.find_one({
        "id": product_id,
        "businessId": business_id
    })

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    min_stock = float(product.get("minStockLevel", 0))

    status = (
        "Out of Stock" if new_stock == 0
        else "Low Stock" if new_stock <= min_stock
        else "In Stock"
    )

    products_collection.update_one(
        {"_id": product["_id"], "businessId": business_id},
        {"$set": {
            "currentStock": new_stock,
            "status": status
        }}
    )

    updated_product = products_collection.find_one({
        "_id": product["_id"],
        "businessId": business_id
    })
    updated_product.pop("_id", None)

    return updated_product


def record_transaction(business_id, product, transaction_type, quantity,
                       previous_stock, updated_stock, reason, performed_by):

    transaction = {
        "id": f"TX-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}",
        "productId": product["id"],
        "productName": product["name"],
        "sku": product["sku"],
        "type": transaction_type,
        "quantity": quantity,
        "previousStock": previous_stock,
        "updatedStock": updated_stock,
        "date": datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
        "reason": reason,
        "performedBy": performed_by,
        "businessId": business_id
    }

    transactions_collection.insert_one(transaction)
    transaction.pop("_id", None)

    return transaction


@router.get("/transactions")
def get_transactions(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    transactions = list(
        transactions_collection.find(
            {"businessId": business_id}
        ).sort("_id", -1)
    )

    for transaction in transactions:
        transaction.pop("_id", None)

    return transactions


@router.post("/stock-in")
def stock_in(data: InventoryRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    product = products_collection.find_one({
        "id": data.productId,
        "businessId": business_id
    })

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    previous = float(product.get("currentStock", 0))
    added = float(data.quantity)
    updated = previous + added

    updated_product = update_product_stock(business_id, data.productId, updated)

    transaction = record_transaction(
        business_id, updated_product, "Stock In", added, previous, updated,
        data.reason or "Manual Stock In Replenishment",
        data.performedBy or "Store Staff"
    )

    return {"product": updated_product, "transaction": transaction}


@router.post("/stock-out")
def stock_out(data: InventoryRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    product = products_collection.find_one({
        "id": data.productId,
        "businessId": business_id
    })

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    previous = float(product.get("currentStock", 0))
    removed = float(data.quantity)

    if removed > previous:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot remove {removed} units. Only {previous} units available."
        )

    updated = previous - removed
    updated_product = update_product_stock(business_id, data.productId, updated)

    transaction = record_transaction(
        business_id, updated_product, "Stock Out", removed, previous, updated,
        data.reason or "Manual Stock Out Delivery / Usage",
        data.performedBy or "Store Staff"
    )

    return {"product": updated_product, "transaction": transaction}


@router.post("/adjustment")
def stock_adjustment(data: InventoryRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    product = products_collection.find_one({
        "id": data.productId,
        "businessId": business_id
    })

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    if data.updatedQuantity is None:
        raise HTTPException(status_code=400, detail="Updated quantity is required")

    previous = float(product.get("currentStock", 0))
    updated = float(data.updatedQuantity)
    difference = updated - previous

    updated_product = update_product_stock(business_id, data.productId, updated)

    transaction = record_transaction(
        business_id, updated_product, "Stock Adjustment", difference, previous, updated,
        data.reason or "Inventory Physical Audit Correction",
        data.performedBy or "Inventory Admin"
    )

    return {"product": updated_product, "transaction": transaction}
