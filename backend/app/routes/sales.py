
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user
from pydantic import BaseModel, Field
from datetime import datetime
import math
from typing import List
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import db, client

router = APIRouter(
    prefix="/sales",
    tags=["Sales"],
    dependencies=[Depends(get_current_user)]
)

sales_collection = db["sales"]
products_collection = db["products"]
transactions_collection = db["transactions"]
store_settings_collection = db["store_settings"]


class SaleItem(BaseModel):
    productId: str
    quantity: float = Field(gt=0, allow_inf_nan=False)


class SaleRequest(BaseModel):
    invoiceNumber: str
    customerName: str
    customerPhone: str
    items: List[SaleItem]
    discountPercent: float = Field(
        ge=0,
        le=100,
        allow_inf_nan=False
    )
    paymentMethod: str


@router.get("/")
def get_sales(current_user=Depends(get_current_user)):
    if current_user["role"] in ["Admin", "Manager"]:
        query = {}
    else:
        query = {
            "$or": [
                {"cashierId": current_user["id"]},
                {"cashier": current_user["fullName"]}
            ]
        }

    sales = list(
        sales_collection.find(query).sort("_id", -1)
    )

    for sale in sales:
        sale.pop("_id", None)

    return sales




@router.post("/")
def create_sale(
    data: SaleRequest,
    current_user=Depends(get_current_user)
):
    if not data.items:
        raise HTTPException(
            status_code=400,
            detail="Sale must contain at least one item"
        )

    requested_quantities = {}

    for item in data.items:
        requested_quantities[item.productId] = (
            requested_quantities.get(item.productId, 0)
            + item.quantity
        )

    try:
        with client.start_session() as session:

            def transaction_operation(active_session):

                existing_sale = sales_collection.find_one(
                    {"invoiceNumber": data.invoiceNumber},
                    session=active_session
                )

                if existing_sale:
                    raise HTTPException(
                        status_code=409,
                        detail="Invoice number already exists"
                    )

                store_settings = store_settings_collection.find_one(
                    {"_id": "default"},
                    session=active_session
                )

                tax_rate = (
                    store_settings.get("taxRate", 5)
                    if store_settings else 5
                )

                if (
                    isinstance(tax_rate, bool)
                    or not isinstance(tax_rate, (int, float))
                    or not math.isfinite(tax_rate)
                    or tax_rate not in {0, 5, 12, 18, 28}
                ):
                    raise HTTPException(
                        status_code=500,
                        detail="Invalid store GST configuration"
                    )

                products = {}
                transaction_records = []

                for product_id, quantity in requested_quantities.items():

                    product = products_collection.find_one(
                        {"id": product_id},
                        session=active_session
                    )

                    if not product:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Product not found: {product_id}"
                        )

                    try:
                        if product.get("sellingPrice") is None:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Selling price is missing for product: {product_id}"
                            )

                        price = float(product["sellingPrice"])

                        previous_stock = float(
                            product.get("currentStock", 0)
                        )
                        min_stock = float(
                            product.get("minStockLevel", 0)
                        )
                    except (TypeError, ValueError, OverflowError):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Invalid product data: {product_id}"
                        )

                    if (
                        not math.isfinite(price)
                        or not math.isfinite(previous_stock)
                        or not math.isfinite(min_stock)
                        or price < 0
                        or previous_stock < 0
                        or min_stock < 0
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Invalid product data: {product_id}"
                        )

                    if quantity > previous_stock:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"Insufficient stock for {product['name']}. "
                                f"Available: {previous_stock}, "
                                f"Requested: {quantity}"
                            )
                        )

                    products[product_id] = {
                        "name": product.get("name", product_id),
                        "price": price,
                        "previousStock": previous_stock,
                        "minStock": min_stock
                    }

                sale_items = []
                subtotal = 0

                for item in data.items:
                    product = products[item.productId]

                    item_total = round(
                        product["price"] * item.quantity,
                        2
                    )

                    sale_items.append({
                        "productId": item.productId,
                        "name": product["name"],
                        "quantity": item.quantity,
                        "price": product["price"],
                        "total": item_total
                    })

                    subtotal += item_total

                subtotal = round(subtotal, 2)

                discount_amount = round(
                    subtotal * data.discountPercent / 100,
                    2
                )

                taxable_amount = round(
                    subtotal - discount_amount,
                    2
                )

                tax_amount = round(
                    taxable_amount * tax_rate / 100,
                    2
                )

                total = round(
                    taxable_amount + tax_amount,
                    2
                )

                for product_id, quantity in requested_quantities.items():

                    product = products[product_id]
                    previous_stock = product["previousStock"]
                    updated_stock = previous_stock - quantity

                    product_status = (
                        "Out of Stock" if updated_stock == 0
                        else "Low Stock"
                        if updated_stock <= product["minStock"]
                        else "In Stock"
                    )

                    stock_result = products_collection.update_one(
                        {
                            "id": product_id,
                            "currentStock": {"$gte": quantity}
                        },
                        {
                            "$inc": {"currentStock": -quantity},
                            "$set": {"status": product_status}
                        },
                        session=active_session
                    )

                    if stock_result.modified_count != 1:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"Stock changed or insufficient for "
                                f"{product['name']}"
                            )
                        )

                    transaction_records.append({
                        "id": (
                            f"TX-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}"
                        ),
                        "productId": product_id,
                        "productName": product["name"],
                        "type": "Stock Out",
                        "quantity": quantity,
                        "previousStock": previous_stock,
                        "updatedStock": updated_stock,
                        "date": datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                        "reason": f"POS Sale - {data.invoiceNumber}",
                        "performedBy": current_user["fullName"]
                    })

                sale = data.model_dump()

                sale.update({
                    "id": data.invoiceNumber,
                    "items": sale_items,
                    "subtotal": subtotal,
                    "discountAmount": discount_amount,
                    "taxRate": tax_rate,
                    "taxAmount": tax_amount,
                    "total": total,
                    "cashier": current_user["fullName"],
                    "cashierId": current_user["id"],
                    "date": datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                    "status": "Completed"
                })

                sales_collection.insert_one(
                    sale,
                    session=active_session
                )

                if transaction_records:
                    transactions_collection.insert_many(
                        transaction_records,
                        session=active_session
                    )

                return sale

            result = session.with_transaction(transaction_operation)

        result.pop("_id", None)
        return result

    except DuplicateKeyError:
        raise HTTPException(
            status_code=409,
            detail="Invoice number already exists"
        )

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to complete sale transaction"
        )
