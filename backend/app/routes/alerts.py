
from datetime import date, datetime
from math import ceil, isfinite
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.database import db
from app.timeutils import local_date, resolve_timezone


router = APIRouter(
    prefix="/alerts",
    tags=["Alerts"]
)

products_collection = db["products"]
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
alert_states_collection = db["alert_states"]

alert_states_collection.create_index(
    [("businessId", 1), ("alertKey", 1)],
    unique=True
)


def get_numeric(value, default=0):
    try:
        number = float(value)
        return number if isfinite(number) else default
    except (TypeError, ValueError):
        return default


def get_pending_quantities(business_id):
    pending = {}

    orders = purchase_orders_collection.find({
        "businessId": business_id,
        "status": {
            "$in": ["Pending", "Approved", "Partially Received"]
        }
    })

    for order in orders:
        for item in order.get("items", []):
            product_id = item.get("productId")

            if not product_id:
                continue

            ordered = get_numeric(item.get("quantity"))
            received = get_numeric(item.get("receivedQuantity"))

            remaining = max(0, ordered - received)

            pending[product_id] = (
                pending.get(product_id, 0) + remaining
            )

    return pending


def build_alerts(business_id, tz):
    # Expiry windows are computed on the business's *local* calendar day, not
    # the server's (or UTC's): an "expiring today" alert must flip at the
    # business's own midnight.
    today = local_date(datetime.utcnow(), tz)
    pending_quantities = get_pending_quantities(business_id)

    suppliers = {
        supplier.get("id"): supplier
        for supplier in suppliers_collection.find({"businessId": business_id})
        if supplier.get("id")
    }

    generated = []

    for product in products_collection.find({"businessId": business_id}):
        product_id = product.get("id")
        product_name = product.get("name", "Unknown Product")

        if not product_id:
            continue

        stock = get_numeric(product.get("currentStock"))
        reorder_point = get_numeric(product.get("minStockLevel"))

        if stock < 0 or reorder_point < 0:
            continue

        supplier_id = product.get("supplierId")
        supplier = suppliers.get(supplier_id, {})

        supplier_name = supplier.get(
            "name",
            product.get("supplierName", "Unmapped Supplier")
        )

        lead_time = supplier.get("leadTime")

        common = {
            "productId": product_id,
            "productName": product_name,
            "category": product.get("category", ""),
            "currentStock": stock,
            "reorderPoint": reorder_point,
            "supplierId": supplier_id,
            "supplierName": supplier_name,
            "leadTimeDays": lead_time,
        }

        expiry_date = None
        raw_expiry = product.get("expiryDate")

        if raw_expiry:
            try:
                expiry_date = date.fromisoformat(str(raw_expiry)[:10])
            except (TypeError, ValueError):
                expiry_date = None

        is_expired = expiry_date is not None and expiry_date < today

        # Stock alerts are suppressed for expired products.
        if not is_expired:
            severity = None

            if stock == 0:
                severity = "Out of Stock"
            elif reorder_point > 0 and stock <= reorder_point * 0.5:
                severity = "Critical Stock"
            elif reorder_point > 0 and stock <= reorder_point:
                severity = "Low Stock"

            if severity:
                incoming = pending_quantities.get(product_id, 0)
                target_stock = reorder_point * 2

                recommended_qty = max(
                    0,
                    ceil(target_stock - stock - incoming)
                )

                generated.append({
                    **common,
                    "alertKey": f"{business_id}:{product_id}:{severity}",
                    "severity": severity,
                    "recommendedOrderQty": recommended_qty,
                })

        # Independent expiry alerts.
        if expiry_date is not None:
            days_remaining = (expiry_date - today).days

            expiry_severity = None

            if days_remaining < 0:
                expiry_severity = "Expired Product"
            elif days_remaining == 0:
                expiry_severity = "Expiring Today"
            elif days_remaining <= 30:
                expiry_severity = "Expiring Soon"

            if expiry_severity:
                generated.append({
                    **common,
                    "alertKey": f"{business_id}:{product_id}:{expiry_severity}",
                    "severity": expiry_severity,
                    "recommendedOrderQty": 0,
                    "expiryDate": expiry_date.isoformat(),
                    "daysToExpiry": days_remaining,
                })

    return generated


def reconcile_alerts(business_id, tz):
    # Alert timestamps are stored in UTC like every other business timestamp;
    # the server's local wall clock must never be written as if it were UTC.
    now = datetime.utcnow()
    generated = build_alerts(business_id, tz)

    current_keys = {
        alert["alertKey"] for alert in generated
    }

    # Close conditions that no longer exist.
    existing_active = alert_states_collection.find({
        "businessId": business_id,
        "conditionActive": True
    })

    for existing in existing_active:
        if existing.get("alertKey") not in current_keys:
            alert_states_collection.update_one(
                {
                    "_id": existing["_id"],
                    "businessId": business_id,
                    "conditionActive": True
                },
                {
                    "$set": {
                        "conditionActive": False,
                        "status": "resolved",
                        "resolvedAt": now,
                        "resolutionReason": "condition_cleared"
                    }
                }
            )

    # Create new alerts or refresh existing ones.
    for alert in generated:
        key = alert["alertKey"]

        existing = alert_states_collection.find_one({
            "businessId": business_id,
            "alertKey": key
        })

        if not existing:
            document = {
                **alert,
                "businessId": business_id,
                "id": f"ALT-{alert['productId']}-{alert['severity'].upper().replace(' ', '-')}",
                "status": "active",
                "conditionActive": True,
                "createdAt": now.strftime("%Y-%m-%d %H:%M"),
                "resolvedAt": None,
                "resolutionReason": None,
            }

            try:
                alert_states_collection.update_one(
                    {"businessId": business_id, "alertKey": key},
                    {"$setOnInsert": document},
                    upsert=True
                )
            except PyMongoError:
                pass

            continue

        # A cleared condition has returned: reopen it.
        if not existing.get("conditionActive", False):
            alert_states_collection.update_one(
                {"_id": existing["_id"], "businessId": business_id},
                {
                    "$set": {
                        **alert,
                        "status": "active",
                        "conditionActive": True,
                        "createdAt": now.strftime("%Y-%m-%d %H:%M"),
                        "resolvedAt": None,
                        "resolutionReason": None,
                    }
                }
            )
        else:
            # Refresh current inventory and supplier details.
            # Preserve a user's existing resolution.
            alert_states_collection.update_one(
                {"_id": existing["_id"], "businessId": business_id},
                {"$set": alert}
            )

    records = list(
        alert_states_collection.find(
            {"businessId": business_id}
        ).sort("createdAt", -1)
    )

    result = []

    for record in records:
        record.pop("_id", None)
        record.pop("alertKey", None)
        record.pop("conditionActive", None)
        result.append(record)

    return result


@router.get("/")
def get_alerts(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)
    tz = resolve_timezone(current_user)

    try:
        return reconcile_alerts(business_id, tz)
    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve alerts. Please try again."
        )


@router.put("/{alert_id}/resolve")
def resolve_alert(alert_id: str, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)
    tz = resolve_timezone(current_user)

    try:
        # Reconcile first so newly cleared conditions are handled.
        reconcile_alerts(business_id, tz)

        alert = alert_states_collection.find_one_and_update(
            {
                "id": alert_id,
                "businessId": business_id,
                "status": "active",
                "conditionActive": True
            },
            {
                "$set": {
                    "status": "resolved",
                    "resolvedAt": datetime.utcnow(),
                    "resolutionReason": "acknowledged"
                }
            },
            return_document=ReturnDocument.AFTER
        )

        if not alert:
            raise HTTPException(
                status_code=404,
                detail="Active alert not found."
            )

        alert.pop("_id", None)
        alert.pop("alertKey", None)
        alert.pop("conditionActive", None)

        return alert

    except HTTPException:
        raise

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to resolve alert. Please try again."
        )
