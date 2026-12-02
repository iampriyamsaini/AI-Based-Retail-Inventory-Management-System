"""Cross-module business search for the global header search bar.

Every query is derived from the authenticated user's token and matched
against that business's own records only. A business identifier is never
accepted from the client, so one tenant can never see another's data.

Results include role-appropriate details for quick inspection without
exposing sensitive credentials, tokens, OTPs, or cost-basis figures to
unauthorized roles.
"""

import re

from fastapi import APIRouter, Depends, Query

from app.database import db
from app.dependencies import get_current_user, get_business_id


router = APIRouter(
    prefix="/search",
    tags=["Search"]
)


products_collection = db["products"]
inventory_collection = db["transactions"]
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
sales_collection = db["sales"]
users_collection = db["users"]


# Maximum matches returned per record type.
DEFAULT_SECTION_LIMIT = 6

# Shortest query accepted; prevents scanning on single keystrokes.
MIN_QUERY_LENGTH = 2


def _contains(query):
    """Case-insensitive, literal (non-regex) substring match."""
    return {"$regex": re.escape(query), "$options": "i"}


def _search_products(business_id, pattern, limit, can_see_cost=False):
    matches = products_collection.find(
        {
            "businessId": business_id,
            "$or": [
                {"name": pattern},
                {"sku": pattern},
                {"barcode": pattern},
                {"category": pattern},
                {"supplierName": pattern},
            ],
        },
        {
            "_id": 0,
            "id": 1,
            "name": 1,
            "sku": 1,
            "barcode": 1,
            "category": 1,
            "description": 1,
            "sellingPrice": 1,
            "purchasePrice": 1,
            "currentStock": 1,
            "minStockLevel": 1,
            "supplierId": 1,
            "supplierName": 1,
            "gstRate": 1,
            "expiryDate": 1,
            "image": 1,
            "status": 1,
        },
    ).limit(limit)

    results = []

    for product in matches:
        stock = product.get("currentStock", 0)
        sku = product.get("sku") or "—"
        details = {
            "id": product.get("id"),
            "name": product.get("name"),
            "sku": product.get("sku"),
            "barcode": product.get("barcode"),
            "category": product.get("category"),
            "description": product.get("description"),
            "sellingPrice": product.get("sellingPrice"),
            "currentStock": stock,
            "minStockLevel": product.get("minStockLevel"),
            "supplierId": product.get("supplierId"),
            "supplierName": product.get("supplierName"),
            "gstRate": product.get("gstRate"),
            "expiryDate": product.get("expiryDate"),
            "image": product.get("image"),
            "status": product.get("status"),
        }
        if can_see_cost:
            details["purchasePrice"] = product.get("purchasePrice")

        results.append({
            "type": "product",
            "id": product.get("id"),
            "title": product.get("name") or product.get("id"),
            "subtitle": f"SKU: {sku} • Stock: {stock} units",
            "section": "Products",
            "route": "/products",
            "details": details,
        })

    return results


def _search_inventory(business_id, pattern, limit):
    matches = inventory_collection.find(
        {
            "businessId": business_id,
            "$or": [
                {"productName": pattern},
                {"sku": pattern},
                {"reason": pattern},
                {"id": pattern},
                {"performedBy": pattern},
            ],
        },
        {
            "_id": 0,
            "id": 1,
            "productId": 1,
            "productName": 1,
            "sku": 1,
            "type": 1,
            "quantity": 1,
            "previousStock": 1,
            "updatedStock": 1,
            "date": 1,
            "reason": 1,
            "performedBy": 1,
        },
    ).sort("_id", -1).limit(limit)

    results = []

    for tx in matches:
        tx_type = tx.get("type") or "Stock Movement"
        qty = tx.get("quantity", 0)
        results.append({
            "type": "inventory",
            "id": tx.get("id"),
            "title": tx.get("productName") or tx.get("id"),
            "subtitle": f"{tx_type} ({qty}) • {tx.get('date') or ''}".strip(" •"),
            "section": "Inventory",
            "route": "/inventory",
            "details": tx,
        })

    return results


def _search_suppliers(business_id, pattern, limit):
    matches = suppliers_collection.find(
        {
            "businessId": business_id,
            "$or": [
                {"name": pattern},
                {"contactPerson": pattern},
                {"phone": pattern},
                {"email": pattern},
                {"id": pattern},
            ],
        },
        {
            "_id": 0,
            "id": 1,
            "name": 1,
            "contactPerson": 1,
            "phone": 1,
            "email": 1,
            "address": 1,
            "leadTime": 1,
            "rating": 1,
            "status": 1,
            "suppliedCategories": 1,
        },
    ).limit(limit)

    results = []

    for supplier in matches:
        detail = (
            supplier.get("contactPerson")
            or supplier.get("phone")
            or supplier.get("email")
            or "Supplier"
        )
        results.append({
            "type": "supplier",
            "id": supplier.get("id"),
            "title": supplier.get("name") or supplier.get("id"),
            "subtitle": detail,
            "section": "Suppliers",
            "route": "/suppliers",
            "details": supplier,
        })

    return results


def _search_purchase_orders(business_id, pattern, limit, can_see_cost=False):
    matches = purchase_orders_collection.find(
        {
            "businessId": business_id,
            "$or": [
                {"poNumber": pattern},
                {"supplierName": pattern},
                {"id": pattern},
                {"status": pattern},
            ],
        },
        {
            "_id": 0,
            "id": 1,
            "poNumber": 1,
            "supplierId": 1,
            "supplierName": 1,
            "status": 1,
            "expectedDelivery": 1,
            "totalAmount": 1,
            "notes": 1,
            "createdAt": 1,
            "items": 1,
        },
    ).limit(limit)

    results = []

    for order in matches:
        identifier = order.get("poNumber") or order.get("id")
        detail = " • ".join(
            str(value)
            for value in (order.get("supplierName"), order.get("status"))
            if value
        )
        items_summary = [
            {
                "productId": it.get("productId"),
                "name": it.get("name"),
                "quantity": it.get("quantity"),
                "receivedQuantity": it.get("receivedQuantity", 0),
                **({"unitCost": it.get("unitCost")} if can_see_cost else {}),
            }
            for it in (order.get("items") or [])
        ]
        details = {
            "id": order.get("id"),
            "poNumber": identifier,
            "supplierId": order.get("supplierId"),
            "supplierName": order.get("supplierName"),
            "status": order.get("status"),
            "expectedDelivery": order.get("expectedDelivery"),
            "notes": order.get("notes"),
            "createdAt": order.get("createdAt"),
            "items": items_summary,
        }
        if can_see_cost:
            details["totalAmount"] = order.get("totalAmount")

        results.append({
            "type": "purchase_order",
            "id": identifier,
            "title": identifier,
            "subtitle": detail or "Purchase order",
            "section": "Purchase Orders",
            "route": "/purchase-orders",
            "details": details,
        })

    return results


def _search_sales(business_id, pattern, limit, current_user):
    query_filter = {
        "businessId": business_id,
        "$or": [
            {"invoiceNumber": pattern},
            {"customerName": pattern},
            {"customerPhone": pattern},
            {"id": pattern},
        ],
    }

    # Staff can only inspect their own POS invoices (mirrors GET /sales/).
    if current_user.get("role") not in ("Admin", "Manager"):
        query_filter = {
            "$and": [
                query_filter,
                {
                    "$or": [
                        {"cashierId": current_user.get("id")},
                        {"cashier": current_user.get("fullName")},
                    ]
                },
            ]
        }

    matches = sales_collection.find(
        query_filter,
        {
            "_id": 0,
            "id": 1,
            "invoiceNumber": 1,
            "customerName": 1,
            "customerPhone": 1,
            "date": 1,
            "subtotal": 1,
            "discountAmount": 1,
            "taxAmount": 1,
            "taxRate": 1,
            "total": 1,
            "paymentMethod": 1,
            "cashier": 1,
            "status": 1,
            "items": 1,
        },
    ).sort("_id", -1).limit(limit)

    results = []

    for sale in matches:
        inv = sale.get("invoiceNumber") or sale.get("id")
        cust = sale.get("customerName") or "Customer"
        total = sale.get("total", 0)
        results.append({
            "type": "sale",
            "id": inv,
            "title": inv,
            "subtitle": f"{cust} • ₹{total}",
            "section": "Sales Invoices",
            "route": "/sales",
            "details": sale,
        })

    return results


def _search_users(business_id, pattern, limit):
    # Explicit safe projection: NEVER return passwordHash, tokens, OTPs, etc.
    matches = users_collection.find(
        {
            "businessId": business_id,
            "$or": [
                {"fullName": pattern},
                {"email": pattern},
                {"phone": pattern},
                {"role": pattern},
                {"jobDesignation": pattern},
                {"department": pattern},
            ],
        },
        {
            "_id": 1,
            "fullName": 1,
            "email": 1,
            "phone": 1,
            "role": 1,
            "jobDesignation": 1,
            "department": 1,
            "isActive": 1,
            "avatarUrl": 1,
        },
    ).limit(limit)

    results = []

    for member in matches:
        member_id = str(member["_id"])
        role = member.get("role") or "Staff"
        email = member.get("email") or ""
        results.append({
            "type": "user",
            "id": member_id,
            "title": member.get("fullName") or email or member_id,
            "subtitle": f"{role} • {email}".strip(" •"),
            "section": "Team Members",
            "route": "/users",
            "details": {
                "id": member_id,
                "fullName": member.get("fullName", ""),
                "email": email,
                "phone": member.get("phone", ""),
                "role": role,
                "jobDesignation": member.get("jobDesignation", ""),
                "department": member.get("department", ""),
                "isActive": bool(member.get("isActive", True)),
                "avatarUrl": member.get("avatarUrl", ""),
            },
        })

    return results


@router.get("")
@router.get("/")
def global_search(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=DEFAULT_SECTION_LIMIT, ge=1, le=20),
    current_user=Depends(get_current_user)
):
    business_id = get_business_id(current_user)

    query = (q or "").strip()

    if len(query) < MIN_QUERY_LENGTH:
        return {"query": query, "results": []}

    pattern = _contains(query)
    can_manage = current_user.get("role") in ("Admin", "Manager")

    results = (
        _search_products(business_id, pattern, limit, can_see_cost=can_manage)
        + _search_inventory(business_id, pattern, limit)
        + _search_suppliers(business_id, pattern, limit)
        + _search_purchase_orders(business_id, pattern, limit, can_see_cost=can_manage)
        + _search_sales(business_id, pattern, limit, current_user)
    )

    if can_manage:
        results += _search_users(business_id, pattern, limit)

    return {"query": query, "results": results}
