
import secrets
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pydantic import BaseModel, Field, StrictInt, field_validator
from datetime import datetime
from typing import List
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError, DuplicateKeyError
from app.database import db, client
from app.routes.products import create_catalog_product
from app.routes.settings import ALLOWED_GST_RATES
from app.timeutils import local_date, resolve_timezone

router = APIRouter(
    prefix="/purchase-orders",
    tags=["Purchase Orders"]
)

purchase_orders_collection = db["purchase_orders"]
products_collection = db["products"]
suppliers_collection = db["suppliers"]
transactions_collection = db["transactions"]
po_counters_collection = db["po_counters"]


def resolve_line_gst_rate(explicit, fallback=0):
    """Validate a PO line's GST rate against the documented slabs.

    A missing/blank value falls back (0 by default); an invalid value is
    rejected so a corrupt tax rate never reaches a purchase order total.
    """
    rate = explicit

    if rate is None or rate == "":
        rate = fallback

    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or rate not in ALLOWED_GST_RATES
    ):
        raise HTTPException(
            status_code=400,
            detail="GST rate must be 0, 5, 12, 18 or 28"
        )

    return float(rate)


class PurchaseOrderItem(BaseModel):
    # productId is optional: a manually entered line item has no catalog
    # product yet and is flagged with isManual=True.
    productId: str | None = None
    name: str | None = None
    quantity: StrictInt = Field(gt=0)
    unitCost: float = Field(ge=0, allow_inf_nan=False)
    totalCost: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    receivedQuantity: StrictInt = Field(default=0, ge=0)
    isManual: bool = False
    sku: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, max_length=100)
    gstRate: float | None = None

    @field_validator("unitCost", "totalCost", mode="before")
    @classmethod
    def validate_costs(cls, value):
        if value is None:
            return value

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Cost must be a valid number")

        return value

    @field_validator("gstRate", mode="before")
    @classmethod
    def validate_gst_rate(cls, value):
        if value is None or value == "":
            return None

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("GST rate must be a valid number")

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


class ManualItemResolution(BaseModel):
    """How to resolve a manually entered PO line item at receiving time.

    action "link"   -> map the line to an existing catalog product (productId).
    action "create" -> intentionally create a new catalog product for the line,
                       using the supplied (or line's) SKU and selling price.
    """
    action: str
    productId: str | None = None
    sku: str | None = Field(default=None, max_length=100)
    sellingPrice: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )


class ReceiveRequest(BaseModel):
    receivedQuantities: dict[str, StrictInt]
    manualItemResolutions: dict[str, ManualItemResolution] = Field(
        default_factory=dict
    )


def is_manual_item(item):
    return bool(item.isManual) or not item.productId


def is_manual_line(item):
    """True when a stored PO line is a manually entered (non-catalog) item."""
    if item.get("isManual"):
        return True

    return str(item.get("productId", "")).startswith("MANUAL-")


def clean_document(document):
    if document:
        document.pop("_id", None)
    return document


def resolve_manual_line_target(item, resolution, business_id, order, session):
    """Map a manually entered PO line to a catalog product at receiving time.

    Returns (product, created) where `created` marks a freshly created catalog
    product. A line must never be received into inventory silently; the caller
    must either link it to an existing product or intentionally create one, and
    duplicate catalog products are rejected.
    """
    manual_id = item["productId"]

    if not resolution:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Manual item '{item.get('name') or manual_id}' needs a "
                "resolution: link it to an existing product or create a new one."
            )
        )

    if resolution.action == "link":
        if not resolution.productId:
            raise HTTPException(
                status_code=400,
                detail="Select an existing product to link this manual item to."
            )

        product = products_collection.find_one(
            {"id": resolution.productId, "businessId": business_id},
            session=session
        )

        if not product:
            raise HTTPException(
                status_code=404,
                detail=f"Product not found: {resolution.productId}"
            )

        return product, False

    if resolution.action == "create":
        sku = (resolution.sku or item.get("sku") or "").strip()

        if not sku:
            raise HTTPException(
                status_code=400,
                detail="A SKU is required to create a new catalog product."
            )

        duplicate = products_collection.find_one(
            {"sku": sku, "businessId": business_id},
            session=session
        )

        if duplicate:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"A product with SKU {sku} already exists. "
                    "Link this item to it instead of creating a duplicate."
                )
            )

        duplicate_name = products_collection.find_one(
            {"name": item.get("name"), "businessId": business_id},
            session=session
        )

        if duplicate_name:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"A product named '{item.get('name')}' already exists. "
                    "Link this item to it instead of creating a duplicate."
                )
            )

        unit_cost = float(item.get("unitCost", 0))
        selling_price = (
            float(resolution.sellingPrice)
            if resolution.sellingPrice is not None
            else unit_cost
        )

        product = create_catalog_product(
            business_id,
            {
                "name": item.get("name"),
                "sku": sku,
                "barcode": "",
                "category": item.get("category") or "Uncategorized",
                "description": item.get("description") or "",
                "purchasePrice": unit_cost,
                "sellingPrice": selling_price,
                "gstRate": item.get("gstRate", 0),
                "currentStock": 0,
                "minStockLevel": item.get("minStockLevel", 0),
                "supplierId": order.get("supplierId"),
                "supplierName": order.get("supplierName"),
                "expiryDate": "",
                "image": ""
            },
            session=session
        )

        return product, True

    raise HTTPException(
        status_code=400,
        detail="Manual item resolution action must be 'link' or 'create'."
    )


def get_next_po_number():
    # PO numbers are globally unique (the purchase_orders collection has a
    # unique index on poNumber), so the counter is shared across businesses.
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
def get_purchase_orders(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    orders = list(
        purchase_orders_collection.find(
            {"businessId": business_id}
        ).sort("_id", -1)
    )

    return [clean_document(order) for order in orders]


@router.post("/")
def create_purchase_order(data: PurchaseOrderRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    supplier = suppliers_collection.find_one(
        {"id": data.supplierId, "businessId": business_id}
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

    # The "today" a purchase order is checked against and dated by is the
    # business's local calendar day, never the UTC (or server) day.
    business_today = local_date(datetime.utcnow(), resolve_timezone(current_user))

    if expected_date.date() < business_today:
        raise HTTPException(
            status_code=400,
            detail="Expected delivery date cannot be in the past"
        )

    product_ids = [
        item.productId for item in data.items if not is_manual_item(item)
    ]

    if len(product_ids) != len(set(product_ids)):
        raise HTTPException(
            status_code=400,
            detail="Duplicate products in purchase order are not allowed"
        )

    validated_items = []
    calculated_total = 0.0

    for item in data.items:
        quantity = item.quantity
        unit_cost = float(item.unitCost)
        line_total = round(quantity * unit_cost, 2)

        if is_manual_item(item):
            # A manually entered product that is not (yet) in the catalog.
            # It is stored on the purchase order only. No catalog product is
            # created here so inventory is never changed implicitly.
            name = (item.name or "").strip()

            if not name:
                raise HTTPException(
                    status_code=400,
                    detail="Product name is required for manually entered items"
                )

            validated_items.append({
                # Synthetic, unique line id used to reference this line during
                # receiving without inventing a catalog product id.
                "productId": f"MANUAL-{secrets.token_hex(8)}",
                "isManual": True,
                "name": name,
                "sku": (item.sku or "").strip() or None,
                "description": (item.description or "").strip() or None,
                "category": (item.category or "").strip() or None,
                "gstRate": resolve_line_gst_rate(item.gstRate),
                "quantity": quantity,
                "unitCost": unit_cost,
                "totalCost": line_total,
                "receivedQuantity": 0,
            })
        else:
            product = products_collection.find_one(
                {"id": item.productId, "businessId": business_id}
            )

            if not product:
                raise HTTPException(
                    status_code=404,
                    detail=f"Product not found: {item.productId}"
                )

            validated_items.append({
                "productId": product["id"],
                "isManual": False,
                "name": product["name"],
                "sku": product.get("sku"),
                "quantity": quantity,
                "unitCost": unit_cost,
                "totalCost": line_total,
                "receivedQuantity": 0,
            })

        calculated_total += line_total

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
        "orderDate": business_today.isoformat(),
        "expectedDelivery": data.expectedDelivery,
        "deliveredDate": None,
        "totalAmount": calculated_total,
        "notes": data.notes,
        "items": validated_items,
        "businessId": business_id
    }

    purchase_orders_collection.insert_one(order)

    return clean_document(order)


@router.put("/{po_id}/status")
def update_purchase_order_status(po_id: str, data: StatusRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    if data.status not in ["Approved", "Rejected"]:
        raise HTTPException(
            status_code=400,
            detail="Status must be Approved or Rejected"
        )

    order = purchase_orders_collection.find_one(
        {"id": po_id, "businessId": business_id}
    )

    if not order:
        raise HTTPException(status_code=404, detail="Purchase Order not found")

    if order.get("status") != "Pending":
        raise HTTPException(
            status_code=400,
            detail="Only Pending purchase orders can be approved or rejected"
        )

    result = purchase_orders_collection.update_one(
        {"id": po_id, "businessId": business_id, "status": "Pending"},
        {"$set": {"status": data.status}}
    )

    if result.modified_count != 1:
        raise HTTPException(
            status_code=409,
            detail="Purchase Order status was changed by another request"
        )

    return clean_document(
        purchase_orders_collection.find_one(
            {"id": po_id, "businessId": business_id}
        )
    )


@router.post("/{po_id}/receive")
def receive_purchase_order_items(po_id: str, data: ReceiveRequest, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    def transaction_work(session):
        order = purchase_orders_collection.find_one(
            {"id": po_id, "businessId": business_id},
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
                if is_manual_line(item):
                    resolution = data.manualItemResolutions.get(
                        item["productId"]
                    )
                    product, created = resolve_manual_line_target(
                        item, resolution, business_id, order, session
                    )

                    if created:
                        updated_item["createdProductId"] = product["id"]
                    else:
                        updated_item["linkedProductId"] = product["id"]
                else:
                    product = products_collection.find_one(
                        {"id": item["productId"], "businessId": business_id},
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
                        "businessId": business_id,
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
                        "performedBy": "Receiving Staff",
                        "businessId": business_id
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
            update_fields["deliveredDate"] = local_date(
                datetime.utcnow(), resolve_timezone(current_user)
            ).isoformat()

        result = purchase_orders_collection.update_one(
            {
                "_id": order["_id"],
                "businessId": business_id,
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
            {"id": po_id, "businessId": business_id},
            session=session
        )

    try:
        with client.start_session() as session:
            updated_order = session.with_transaction(transaction_work)

        return clean_document(updated_order)

    except HTTPException:
        raise

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Goods receiving failed. Please try again."
        )


@router.post("/migrate")
def migrate_purchase_orders(orders: List[dict], current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)
    migrated = 0
    skipped = 0

    for order in orders:
        order_id = order.get("id")

        if not order_id or not order.get("poNumber"):
            skipped += 1
            continue

        if purchase_orders_collection.find_one({"id": str(order_id), "businessId": business_id}):
            skipped += 1
            continue

        supplier = suppliers_collection.find_one(
            {"id": order.get("supplierId"), "businessId": business_id}
        )

        if not supplier:
            skipped += 1
            continue

        valid_items = True

        for item in order.get("items", []):
            product = products_collection.find_one(
                {"id": item.get("productId"), "businessId": business_id}
            )

            if not product:
                valid_items = False
                break

        if not valid_items or not order.get("items"):
            skipped += 1
            continue

        order.pop("_id", None)
        order.pop("businessId", None)
        order["id"] = str(order_id)
        order["businessId"] = business_id

        purchase_orders_collection.insert_one(order)
        migrated += 1

    return {
        "message": "Purchase Order migration completed",
        "migrated_count": migrated,
        "skipped_count": skipped
    }
