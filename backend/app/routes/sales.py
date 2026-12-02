
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, get_business_id
from app.businesses import businesses_collection
from bson import ObjectId
from pydantic import BaseModel, Field
from datetime import datetime
import math
from typing import List, Optional
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import db, client, verify_effective_database
from app.routes.auth import normalize_phone
from app.routes.settings import ALLOWED_GST_RATES, DEFAULT_GST_RATE
from app.invoice_verification import (
    attach_invoice_verification,
    build_public_invoice_payload,
    verify_invoice_signature,
)

router = APIRouter(
    prefix="/sales",
    tags=["Sales"]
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
    # Free-text postal address. Mandatory: at least one non-empty line is
    # required (validated below) so an invoice can never be issued without
    # a customer address.
    customerAddress: str = ""
    items: List[SaleItem]
    discountPercent: float = Field(
        ge=0,
        le=100,
        allow_inf_nan=False
    )
    paymentMethod: str
    # Optional cashier-selected GST override for the whole invoice.
    # When omitted, each line uses its product's own GST slab.
    taxRate: Optional[float] = None


@router.get("/")
def get_sales(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    if current_user["role"] in ["Admin", "Manager"]:
        query = {"businessId": business_id}
    else:
        query = {
            "businessId": business_id,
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
        # Attach the signed verification URL / QR so the invoice can render
        # (and print) its scannable verification code anywhere it is shown.
        attach_invoice_verification(sale)

    return sales


@router.get("/verify")
def verify_invoice(business: str, invoice: str, sig: str):
    """Public, privacy-controlled invoice verification (target of the QR code).

    Reached without authentication by scanning the QR printed on a Stockify
    invoice. Access is gated by the HMAC signature bound to
    ``(business, invoice)``, so the link cannot be forged or enumerated and
    one business can never read another business's invoice. Only a
    privacy-filtered summary is returned.
    """
    verify_effective_database()

    if not verify_invoice_signature(business, invoice, sig):
        # Deliberately identical to "not found" so a bad signature does not
        # reveal whether the invoice exists.
        raise HTTPException(status_code=404, detail="Invoice verification failed")

    sale = sales_collection.find_one(
        {"businessId": business, "invoiceNumber": invoice}
    )

    if not sale:
        sale = sales_collection.find_one({"businessId": business, "id": invoice})

    if not sale:
        raise HTTPException(status_code=404, detail="Invoice verification failed")

    return build_public_invoice_payload(sale)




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

    # Customer name and phone are mandatory. Validate before opening the
    # transaction so no incomplete sale or inventory change can be created.
    customer_name = (data.customerName or "").strip()

    if not customer_name:
        raise HTTPException(
            status_code=422,
            detail="Customer name is required"
        )

    customer_phone = (data.customerPhone or "").strip()

    if not customer_phone:
        raise HTTPException(
            status_code=422,
            detail="Customer phone number is required"
        )

    # Reuses the platform's phone validation (country code + valid number).
    normalized_phone = normalize_phone(customer_phone)

    # The customer address is mandatory. At least one non-empty line must be
    # supplied; blank/whitespace-only input can never bypass this check.
    address_lines = [
        line.strip()
        for line in (data.customerAddress or "").splitlines()
        if line.strip()
    ]

    if not address_lines:
        raise HTTPException(
            status_code=422,
            detail="Customer address is required"
        )

    customer_address = "\n".join(address_lines)

    business_id = get_business_id(current_user)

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
                    {"invoiceNumber": data.invoiceNumber, "businessId": business_id},
                    session=active_session
                )

                if existing_sale:
                    raise HTTPException(
                        status_code=409,
                        detail="Invoice number already exists"
                    )

                store_settings = store_settings_collection.find_one(
                    {"_id": business_id},
                    session=active_session
                )
                business = businesses_collection.find_one(
                    {"_id": ObjectId(business_id)}
                    if ObjectId.is_valid(business_id)
                    else {"_id": business_id},
                    session=active_session
                )
                business_profile = {
                    "name": (business or {}).get("businessName", "") or "",
                    "logoUrl": (store_settings or {}).get("logoUrl", "") or "",
                    "address": (store_settings or {}).get("address", "") or "",
                    "phone": (store_settings or {}).get("phone", "") or "",
                    "email": (store_settings or {}).get("email", "") or "",
                    "gstNumber": (store_settings or {}).get("gstNumber", "") or "",
                    "receiptHeader": (store_settings or {}).get("receiptHeader", "") or "",
                    "receiptFooter": (store_settings or {}).get("receiptFooter", "") or "",
                }

                store_default_rate = (
                    store_settings.get("taxRate", DEFAULT_GST_RATE)
                    if store_settings else DEFAULT_GST_RATE
                )

                if (
                    isinstance(store_default_rate, bool)
                    or not isinstance(store_default_rate, (int, float))
                    or not math.isfinite(store_default_rate)
                    or store_default_rate not in ALLOWED_GST_RATES
                ):
                    raise HTTPException(
                        status_code=500,
                        detail="Invalid store GST configuration"
                    )

                # Optional cashier override applied to every line. When it is
                # omitted, each line is taxed at its product's own GST slab.
                override_rate = data.taxRate

                if override_rate is not None:
                    if (
                        isinstance(override_rate, bool)
                        or not isinstance(override_rate, (int, float))
                        or not math.isfinite(override_rate)
                        or override_rate not in ALLOWED_GST_RATES
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail="GST rate must be 0, 5, 12, 18 or 28"
                        )

                products = {}
                transaction_records = []

                for product_id, quantity in requested_quantities.items():

                    product = products_collection.find_one(
                        {"id": product_id, "businessId": business_id},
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

                    product_gst_rate = product.get("gstRate", store_default_rate)

                    if product_gst_rate is None:
                        product_gst_rate = store_default_rate

                    if (
                        isinstance(product_gst_rate, bool)
                        or not isinstance(product_gst_rate, (int, float))
                        or not math.isfinite(product_gst_rate)
                        or product_gst_rate not in ALLOWED_GST_RATES
                    ):
                        raise HTTPException(
                            status_code=500,
                            detail=(
                                "Invalid GST configuration for product: "
                                f"{product_id}"
                            )
                        )

                    products[product_id] = {
                        "name": product.get("name", product_id),
                        "sku": product.get("sku", ""),
                        "price": price,
                        "previousStock": previous_stock,
                        "minStock": min_stock,
                        "gstRate": product_gst_rate
                    }

                sale_items = []
                tax_groups = {}
                subtotal = 0
                taxable_amount = 0
                tax_amount = 0

                # The discount is spread proportionally across every line so
                # each item's taxable base matches the printed invoice.
                discount_factor = 1 - data.discountPercent / 100

                for item in data.items:
                    product = products[item.productId]

                    item_total = round(
                        product["price"] * item.quantity,
                        2
                    )

                    line_rate = (
                        override_rate
                        if override_rate is not None
                        else product["gstRate"]
                    )

                    line_taxable = round(item_total * discount_factor, 2)
                    line_tax = round(line_taxable * line_rate / 100, 2)

                    sale_items.append({
                        "productId": item.productId,
                        "name": product["name"],
                        "sku": product["sku"],
                        "quantity": item.quantity,
                        "price": product["price"],
                        "total": item_total,
                        "gstRate": line_rate,
                        "taxableAmount": line_taxable,
                        "taxAmount": line_tax
                    })

                    subtotal += item_total
                    taxable_amount += line_taxable
                    tax_amount += line_tax

                    group = tax_groups.setdefault(
                        line_rate,
                        {
                            "rate": line_rate,
                            "taxableAmount": 0.0,
                            "taxAmount": 0.0
                        }
                    )

                    group["taxableAmount"] = round(
                        group["taxableAmount"] + line_taxable, 2
                    )
                    group["taxAmount"] = round(
                        group["taxAmount"] + line_tax, 2
                    )

                subtotal = round(subtotal, 2)
                taxable_amount = round(taxable_amount, 2)
                tax_amount = round(tax_amount, 2)
                discount_amount = round(subtotal - taxable_amount, 2)

                # A single rate is stored for display; mixed baskets fall back
                # to the per-rate breakup below instead of one blended figure.
                distinct_rates = {item["gstRate"] for item in sale_items}
                tax_rate = (
                    distinct_rates.pop()
                    if len(distinct_rates) == 1
                    else None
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
                            "businessId": business_id,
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
                        "sku": product["sku"],
                        "type": "Stock Out",
                        "quantity": quantity,
                        "previousStock": previous_stock,
                        "updatedStock": updated_stock,
                        "date": datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                        "reason": f"POS Sale - {data.invoiceNumber}",
                        "performedBy": current_user["fullName"],
                        "businessId": business_id
                    })

                sale = data.model_dump()

                sale.update({
                    "id": data.invoiceNumber,
                    "customerName": customer_name,
                    "customerPhone": normalized_phone,
                    "customerAddress": customer_address,
                    "items": sale_items,
                    "subtotal": subtotal,
                    "discountAmount": discount_amount,
                    "taxRate": tax_rate,
                    "taxAmount": tax_amount,
                    "taxBreakup": list(tax_groups.values()),
                    "total": total,
                    "cashier": current_user["fullName"],
                    "cashierId": current_user["id"],
                    "businessId": business_id,
                    "businessProfile": business_profile,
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
        # Include the verification URL + QR so the receipt shown right after
        # checkout is scannable without a second round-trip.
        attach_invoice_verification(result)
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
