"""Sales Returns module.

A return moves through three independent lifecycles:

1. **Return request** – records what the customer wants to return. Creating
   a return never touches inventory; the units are merely *requested*.
2. **Physical receipt & inspection** – only when the goods actually arrive
   does stock move. Sellable units are added back to available inventory;
   damaged units are recorded in Wastage Records and never become sellable.
3. **Refund** – a purely financial decision. Pending, Rejected or Refunded
   never change inventory, and a rejected refund can be reconsidered later.

Safety rules enforced here:
- ``businessId`` is always derived from the authenticated user and never
  from the request body, so one business can never touch another's data.
- A product can never be returned (requested) beyond the invoiced quantity
  minus everything already requested for that invoice.
- A product can never be *received* beyond the quantity requested, and a
  retried receipt (same ``requestId``) can never double-apply stock.
- Refund status changes never touch inventory.
- The original invoice and its financial records are never modified.
"""

import math
from collections import defaultdict
from datetime import datetime
from typing import List, Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.businesses import businesses_collection
from app.database import db, client, verify_effective_database
from app.dependencies import get_business_id, get_current_user, require_roles
from app.timeutils import local_date, resolve_timezone

router = APIRouter(prefix="/returns", tags=["Sales Returns"])

returns_collection = db["returns"]
sales_collection = db["sales"]
products_collection = db["products"]
transactions_collection = db["transactions"]
store_settings_collection = db["store_settings"]
# Damaged units are held apart from sellable stock so a damaged return can
# never increase the quantity available for sale.
damaged_stock_collection = db["damaged_stock"]
# Wastage records produced by damaged returns live alongside expiry wastage
# so a single "Expiry & Wastage" view explains every written-off unit.
wastage_collection = db["wastage"]
# Physical-receipt events. The unique requestId makes a retried receipt a
# no-op instead of a second stock adjustment.
return_receipts_collection = db["return_receipts"]


# Duplicate prevention: a retried submit carrying the same requestId can
# never create a second return, refund or inventory adjustment.
returns_collection.create_index(
    [("businessId", 1), ("requestId", 1)],
    unique=True,
    partialFilterExpression={"requestId": {"$type": "string"}}
)
returns_collection.create_index([("businessId", 1), ("id", 1)], unique=True)
returns_collection.create_index([("businessId", 1), ("invoiceNumber", 1)])

# A receipt event is unique per (business, requestId) so replaying a receipt
# request can never adjust stock twice.
return_receipts_collection.create_index(
    [("businessId", 1), ("requestId", 1)],
    unique=True,
    partialFilterExpression={"requestId": {"$type": "string"}}
)
return_receipts_collection.create_index([("businessId", 1), ("returnId", 1)])


RETURN_REASONS = {
    "Damaged",
    "Defective",
    "Wrong Product",
    "Customer Changed Mind",
    "Other",
}

PRODUCT_CONDITIONS = {"Sellable", "Damaged"}

REFUND_STATUSES = {"Pending", "Refunded", "Rejected"}

# Return (physical) lifecycle statuses, distinct from the refund status.
RETURN_STATUS_PENDING = "Pending"
RETURN_STATUS_PARTIAL = "Partially Received"
RETURN_STATUS_RECEIVED = "Received"

# Marks returns created by the new request/receipt workflow. Legacy returns
# (created before this change) already pushed sellable stock at creation and
# are therefore excluded from the receive flow.
RECEIPT_WORKFLOW = "receive-inspect"


class ReturnItemRequest(BaseModel):
    productId: str = Field(min_length=1)
    quantity: float = Field(gt=0, allow_inf_nan=False)
    reason: str = Field(min_length=1)
    condition: str = Field(min_length=1)

    @field_validator("productId", "reason", "condition")
    @classmethod
    def _strip_required(cls, value):
        value = value.strip()

        if not value:
            raise ValueError("This field cannot be empty or whitespace.")

        return value


class ReturnRequest(BaseModel):
    invoiceNumber: str = Field(min_length=1)
    items: List[ReturnItemRequest]
    notes: Optional[str] = ""
    # Client-generated idempotency key. Sending the same key again returns
    # the original return instead of creating a duplicate.
    requestId: Optional[str] = None

    @field_validator("invoiceNumber")
    @classmethod
    def _strip_invoice(cls, value):
        value = value.strip()

        if not value:
            raise ValueError("Invoice number is required.")

        return value


class ReceiveItemRequest(BaseModel):
    productId: str = Field(min_length=1)
    quantity: float = Field(gt=0, allow_inf_nan=False)
    condition: str = Field(min_length=1)

    @field_validator("productId", "condition")
    @classmethod
    def _strip_required(cls, value):
        value = value.strip()

        if not value:
            raise ValueError("This field cannot be empty or whitespace.")

        return value


class ReceiveRequest(BaseModel):
    # Optional: when omitted (the one-click "Mark as Received / Inspect"
    # action) every still-pending line is received using the quantity and
    # condition already saved on the return request. When provided, it
    # supports a deliberate partial receipt.
    items: Optional[List[ReceiveItemRequest]] = None
    notes: Optional[str] = ""
    requestId: Optional[str] = None


class RefundStatusRequest(BaseModel):
    refundStatus: str
    notes: Optional[str] = None


def _status_for_stock(updated_stock, min_stock):
    return (
        "Out of Stock" if updated_stock == 0
        else "Low Stock" if updated_stock <= min_stock
        else "In Stock"
    )


def _compute_return_status(items):
    """Physical status derived from requested vs. received quantities."""
    if not items:
        return RETURN_STATUS_PENDING

    all_received = True
    any_received = False

    for item in items:
        requested = float(item.get("returnedQuantity") or 0)
        received = float(item.get("receivedQuantity") or 0)

        if received > 0:
            any_received = True

        if received + 1e-9 < requested:
            all_received = False

    if all_received:
        return RETURN_STATUS_RECEIVED

    if any_received:
        return RETURN_STATUS_PARTIAL

    return RETURN_STATUS_PENDING


def _legacy_received_by_return(business_id, return_ids):
    """Sellable units a *legacy* return already pushed into stock.

    Legacy returns adjusted inventory at creation time. Their ledger rows are
    the single source of truth for what was already received, so the new
    receive flow can never add those units a second time.
    """
    received = defaultdict(lambda: defaultdict(float))

    if not return_ids:
        return received

    for transaction in transactions_collection.find({
        "businessId": business_id,
        "type": "Stock In",
        "reason": {"$regex": "^Sales Return - RET-"},
    }):
        reason = str(transaction.get("reason") or "")
        token = reason.split("Sales Return - ", 1)[-1].split(" ", 1)[0]

        if token in return_ids:
            received[token][transaction.get("productId")] += float(
                transaction.get("quantity") or 0
            )

    return received


def _serialize_return(document, legacy_received=None):
    """Client-facing shape.

    ``status`` is the physical return status (Pending / Partially Received /
    Received) and ``refundStatus`` is tracked independently so the two are
    never conflated.
    """
    if not document:
        return None

    document = dict(document)
    document.pop("_id", None)

    legacy_received = legacy_received or {}
    is_new_workflow = document.get("workflow") == RECEIPT_WORKFLOW

    items = []

    for raw_item in document.get("items") or []:
        item = dict(raw_item)

        requested = float(item.get("returnedQuantity") or 0)
        received = float(item.get("receivedQuantity") or 0)
        damaged = float(item.get("damagedQuantity") or 0)

        # Legacy returns have no receipt record; derive their received units
        # from the ledger so the UI never understates what already arrived.
        if not is_new_workflow and received == 0:
            ledger_qty = float(legacy_received.get(item.get("productId"), 0))

            if ledger_qty > 0:
                received = min(requested, ledger_qty)
                item["receivedFromLegacyLedger"] = True

        item["receivedQuantity"] = received
        item["damagedQuantity"] = damaged
        item["sellableReceivedQuantity"] = max(0.0, received - damaged)
        item["pendingQuantity"] = max(0.0, requested - received)

        items.append(item)

    document["items"] = items
    document["status"] = _compute_return_status(items)
    document.setdefault("refundStatus", "Pending")
    document["requestedQuantity"] = sum(
        float(i.get("returnedQuantity") or 0) for i in items
    )
    document["receivedQuantity"] = sum(
        float(i.get("receivedQuantity") or 0) for i in items
    )
    document["pendingQuantity"] = max(
        0.0, document["requestedQuantity"] - document["receivedQuantity"]
    )
    # "Rejected" = received units that failed inspection and were refused
    # from sellable stock (recorded in Wastage Records).
    document["rejectedQuantity"] = sum(
        float(i.get("damagedQuantity") or 0) for i in items
    )

    return document


def load_serialized_returns(business_id):
    """Every return for a business, in the same shape the UI sees.

    Shared with the AI assistant so its answers reconcile exactly with the
    Sales Returns page (including legacy returns whose received units are
    derived from the stock ledger).
    """
    documents = list(returns_collection.find({"businessId": business_id}).sort("_id", -1))
    legacy_received = _legacy_received_by_return(
        business_id, {doc.get("id") for doc in documents}
    )

    return [
        _serialize_return(document, legacy_received.get(document.get("id"), {}))
        for document in documents
    ]


def _compute_line_refund(sale_item, invoice_discount_percent, return_quantity):
    """Refund for ``return_quantity`` units using the invoice's own figures.

    The sale line already stores its post-discount taxable value and tax, so
    a partial return is an exact proportional slice of those stored amounts.
    Falls back to recomputing from the product price and GST slab when an
    older invoice is missing the pre-computed values.
    """
    sold_quantity = float(sale_item.get("quantity") or 0)

    if sold_quantity <= 0 or not math.isfinite(sold_quantity):
        raise HTTPException(
            status_code=400,
            detail="Original invoice line has an invalid quantity"
        )

    proportion = return_quantity / sold_quantity

    taxable = sale_item.get("taxableAmount")
    tax = sale_item.get("taxAmount")

    if taxable is None or tax is None:
        price = float(sale_item.get("price") or 0)
        gst_rate = float(sale_item.get("gstRate") or 0)

        try:
            discount_factor = 1 - float(invoice_discount_percent or 0) / 100
        except (TypeError, ValueError):
            discount_factor = 1.0

        taxable = round(price * return_quantity * discount_factor, 2)
        tax = round(float(taxable) * gst_rate / 100, 2)
    else:
        taxable = round(float(taxable) * proportion, 2)
        tax = round(float(tax) * proportion, 2)

    return {
        "refundTaxable": taxable,
        "refundTax": tax,
        "refundTotal": round(taxable + tax, 2),
    }


@router.get("/")
def get_returns(
    invoice: Optional[str] = None,
    current_user=Depends(get_current_user)
):
    business_id = get_business_id(current_user)

    query = {"businessId": business_id}

    if invoice:
        query["invoiceNumber"] = invoice

    documents = list(
        returns_collection.find(query).sort("_id", -1)
    )

    legacy_received = _legacy_received_by_return(
        business_id, {doc.get("id") for doc in documents}
    )

    return [
        _serialize_return(document, legacy_received.get(document.get("id"), {}))
        for document in documents
    ]


@router.get("/{return_id}")
def get_return(return_id: str, current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    document = returns_collection.find_one({
        "businessId": business_id,
        "id": return_id
    })

    if not document:
        raise HTTPException(status_code=404, detail="Return not found")

    legacy_received = _legacy_received_by_return(business_id, {return_id})

    result = _serialize_return(
        document, legacy_received.get(return_id, {})
    )

    # Full return history linked to the original invoice (this return plus
    # every other return recorded against the same invoice).
    history = list(
        returns_collection.find({
            "businessId": business_id,
            "invoiceNumber": document.get("invoiceNumber")
        }).sort("_id", 1)
    )

    result["invoiceReturns"] = [
        {
            "id": entry.get("id"),
            "date": entry.get("date"),
            "refundAmount": entry.get("refundAmount", 0),
            "refundStatus": entry.get("refundStatus", "Pending"),
        }
        for entry in history
    ]

    # Physical receipt & inspection events (newest first).
    result["receipts"] = [
        {
            "id": receipt.get("id"),
            "date": receipt.get("date"),
            "receivedBy": receipt.get("receivedBy"),
            "notes": receipt.get("notes", ""),
            "items": receipt.get("items", []),
        }
        for receipt in return_receipts_collection.find({
            "businessId": business_id,
            "returnId": return_id,
        }).sort("_id", -1)
    ]

    # Display-only enrichment: surface the original invoice's stored cost price
    # (the product's purchase price) and selling price per line, plus the
    # invoice-level discount, so the Refund Summary can show them. This never
    # changes any refund maths — the proportions, tax and partial-return slices
    # stay exactly as recorded above.
    sale = sales_collection.find_one({
        "businessId": business_id,
        "invoiceNumber": document.get("invoiceNumber")
    })
    result["discountPercent"] = float((sale or {}).get("discountPercent") or 0)

    product_ids = [
        item.get("productId") for item in result.get("items") or []
        if item.get("productId")
    ]
    cost_by_product = {
        product.get("id"): float(product.get("purchasePrice") or 0)
        for product in products_collection.find({
            "businessId": business_id,
            "id": {"$in": product_ids}
        })
    }

    for item in result.get("items") or []:
        item["sellingPrice"] = float(item.get("price") or 0)
        item["costPrice"] = cost_by_product.get(item.get("productId"), 0.0)

    return result


@router.post("/", status_code=201)
def create_return(data: ReturnRequest, current_user=Depends(get_current_user)):
    if not data.items:
        raise HTTPException(
            status_code=400,
            detail="Return must contain at least one item"
        )

    business_id = get_business_id(current_user)

    # Safety guard: never write unless the connection targets the required
    # local development database.
    verify_effective_database()

    request_id = (data.requestId or "").strip() or None

    # Idempotency short-circuit: replaying the same request returns the
    # original record instead of creating a duplicate.
    if request_id:
        existing = returns_collection.find_one({
            "businessId": business_id,
            "requestId": request_id
        })

        if existing:
            return _serialize_return(existing)

    # Aggregate the requested quantity per product for the cap check while
    # preserving each line's own reason and condition.
    requested_by_product = defaultdict(float)

    for item in data.items:
        if item.reason not in RETURN_REASONS:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Return reason must be one of: "
                    + ", ".join(sorted(RETURN_REASONS))
                )
            )

        if item.condition not in PRODUCT_CONDITIONS:
            raise HTTPException(
                status_code=422,
                detail="Product condition must be Sellable or Damaged"
            )

        requested_by_product[item.productId] += item.quantity

    try:
        with client.start_session() as session:

            def transaction_operation(active_session):

                sale = sales_collection.find_one(
                    {
                        "businessId": business_id,
                        "invoiceNumber": data.invoiceNumber
                    },
                    session=active_session
                )

                if not sale:
                    sale = sales_collection.find_one(
                        {"businessId": business_id, "id": data.invoiceNumber},
                        session=active_session
                    )

                if not sale:
                    raise HTTPException(
                        status_code=404,
                        detail="Original invoice not found"
                    )

                invoice_number = sale.get("invoiceNumber") or data.invoiceNumber

                sale_items = {}

                for line in sale.get("items") or []:
                    product_id = line.get("productId")

                    if product_id and product_id not in sale_items:
                        sale_items[product_id] = line

                # Everything already *requested* for this invoice, regardless
                # of refund or receipt status: a requested unit is consumed so
                # the customer can never return more than they bought.
                already_requested = defaultdict(float)

                for record in returns_collection.find(
                    {"businessId": business_id, "invoiceNumber": invoice_number},
                    session=active_session
                ):
                    for line in record.get("items") or []:
                        already_requested[line.get("productId")] += float(
                            line.get("returnedQuantity") or 0
                        )

                for product_id, quantity in requested_by_product.items():
                    line = sale_items.get(product_id)

                    if not line:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                "Product was not part of the original invoice: "
                                f"{product_id}"
                            )
                        )

                    sold_quantity = float(line.get("quantity") or 0)
                    remaining = sold_quantity - already_requested.get(
                        product_id, 0.0
                    )

                    # Tolerance absorbs float noise from repeated partials.
                    if quantity > remaining + 1e-9:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"Cannot return {quantity} of "
                                f"{line.get('name', product_id)}: only "
                                f"{remaining} unit(s) still returnable"
                            )
                        )

                discount_percent = sale.get("discountPercent") or 0

                return_items = []
                refund_taxable_total = 0.0
                refund_tax_total = 0.0

                for item in data.items:
                    line = sale_items[item.productId]

                    refund = _compute_line_refund(
                        line, discount_percent, item.quantity
                    )

                    return_items.append({
                        "productId": item.productId,
                        "name": line.get("name", item.productId),
                        "sku": line.get("sku", ""),
                        "soldQuantity": float(line.get("quantity") or 0),
                        # Requested quantity; received/damaged stay at zero
                        # until products physically arrive and are inspected.
                        "returnedQuantity": item.quantity,
                        "receivedQuantity": 0.0,
                        "damagedQuantity": 0.0,
                        "price": line.get("price", 0),
                        "gstRate": line.get("gstRate", 0),
                        "refundTaxable": refund["refundTaxable"],
                        "refundTax": refund["refundTax"],
                        "refundTotal": refund["refundTotal"],
                        "reason": item.reason,
                        "condition": item.condition,
                    })

                    refund_taxable_total += refund["refundTaxable"]
                    refund_tax_total += refund["refundTax"]

                now = datetime.utcnow()
                date_text = now.strftime("%Y-%m-%d %H:%M")

                return_id = f"RET-{now.strftime('%Y%m%d%H%M%S%f')}"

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
                }

                refund_amount = round(
                    refund_taxable_total + refund_tax_total, 2
                )

                return_document = {
                    "id": return_id,
                    "businessId": business_id,
                    "invoiceId": sale.get("id") or sale.get("invoiceNumber"),
                    "invoiceNumber": invoice_number,
                    "customerName": sale.get("customerName", ""),
                    "customerPhone": sale.get("customerPhone", ""),
                    "date": date_text,
                    "items": return_items,
                    "refundTaxable": round(refund_taxable_total, 2),
                    "refundTax": round(refund_tax_total, 2),
                    "refundAmount": refund_amount,
                    # Physical status is Pending until the goods arrive; the
                    # refund is a separate, human-confirmed decision.
                    "status": RETURN_STATUS_PENDING,
                    "refundStatus": "Pending",
                    "notes": (data.notes or "").strip(),
                    "requestId": request_id,
                    "workflow": RECEIPT_WORKFLOW,
                    "createdBy": current_user["fullName"],
                    "createdById": current_user["id"],
                    "businessProfile": business_profile,
                    "history": [{
                        "action": "Return requested",
                        "refundStatus": "Pending",
                        "status": RETURN_STATUS_PENDING,
                        "by": current_user["fullName"],
                        "at": datetime.utcnow(),
                        "notes": (data.notes or "").strip(),
                    }],
                }

                # A new return request never changes inventory: no stock
                # movement, no damaged-stock entry, no wastage record.
                returns_collection.insert_one(
                    return_document,
                    session=active_session
                )

                return return_document

            result = session.with_transaction(transaction_operation)

        return _serialize_return(result)

    except HTTPException:
        raise

    except DuplicateKeyError:
        # A concurrent retry won the race: return the record it created.
        if request_id:
            existing = returns_collection.find_one({
                "businessId": business_id,
                "requestId": request_id
            })

            if existing:
                return _serialize_return(existing)

        raise HTTPException(
            status_code=409,
            detail="This return has already been recorded"
        )

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to complete return transaction"
        )


@router.post("/{return_id}/receive", status_code=201)
def receive_return(
    return_id: str,
    data: ReceiveRequest,
    current_user=Depends(require_roles("Admin", "Manager", "Staff"))
):
    """Mark products as physically received and inspected.

    Only here does inventory change: sellable units return to available
    stock; damaged units are written to Wastage Records and never become
    sellable.

    The workflow is one-click: when ``items`` is omitted, every still-pending
    line is received using the quantity and condition already saved on the
    return request, so the user is never asked to re-enter what they have
    already provided. An explicit ``items`` list still supports a deliberate
    partial receipt. A retried request (same ``requestId``) is idempotent and
    a receipt with nothing left to receive is a safe no-op.
    """
    business_id = get_business_id(current_user)

    verify_effective_database()

    request_id = (data.requestId or "").strip() or None

    # Idempotency short-circuit: a replayed receipt returns the current state
    # without touching inventory or wastage again.
    if request_id:
        existing_receipt = return_receipts_collection.find_one({
            "businessId": business_id,
            "requestId": request_id,
        })

        if existing_receipt:
            document = returns_collection.find_one({
                "businessId": business_id,
                "id": return_id,
            })

            if not document:
                raise HTTPException(status_code=404, detail="Return not found")

            return _serialize_return(document)

    now = datetime.utcnow()
    date_text = now.strftime("%Y-%m-%d %H:%M")
    # Damaged-return wastage is a day-only field dated on the business's local
    # calendar, so the loss is reported on the day the business recorded it.
    date_only = local_date(now, resolve_timezone(current_user)).isoformat()

    try:
        with client.start_session() as session:

            def transaction_operation(active_session):

                document = returns_collection.find_one(
                    {"businessId": business_id, "id": return_id},
                    session=active_session
                )

                if not document:
                    raise HTTPException(status_code=404, detail="Return not found")

                invoice_number = document.get("invoiceNumber", "")

                items_by_product = {}

                for line in document.get("items") or []:
                    product_id = line.get("productId")

                    if product_id and product_id not in items_by_product:
                        items_by_product[product_id] = dict(line)

                # Legacy returns already pushed sellable units at creation.
                # Those units count as received so they can never be added
                # again here.
                already_received = defaultdict(float)

                for product_id, line in items_by_product.items():
                    already_received[product_id] += float(
                        line.get("receivedQuantity") or 0
                    )

                if document.get("workflow") != RECEIPT_WORKFLOW:
                    legacy_map = _legacy_received_by_return(
                        business_id, {return_id}
                    ).get(return_id, {})

                    for product_id, qty in legacy_map.items():
                        already_received[product_id] = max(
                            already_received[product_id], float(qty)
                        )

                # Build the list of lines to receive. When the caller omits
                # items (the one-click action) each still-pending line is
                # received at the quantity and condition already saved on the
                # return request, so the user is never asked again. An
                # explicit list supports a deliberate partial receipt.
                receipt_lines = []

                if data.items:
                    for item in data.items:
                        if item.condition not in PRODUCT_CONDITIONS:
                            raise HTTPException(
                                status_code=422,
                                detail=(
                                    "Product condition must be Sellable or Damaged"
                                )
                            )

                        if item.productId not in items_by_product:
                            raise HTTPException(
                                status_code=400,
                                detail=(
                                    "Product is not part of this return: "
                                    f"{item.productId}"
                                )
                            )

                        receipt_lines.append({
                            "productId": item.productId,
                            "quantity": float(item.quantity),
                            "condition": item.condition,
                        })
                else:
                    for product_id, line in items_by_product.items():
                        requested = float(line.get("returnedQuantity") or 0)
                        remaining = requested - already_received.get(
                            product_id, 0.0
                        )

                        if remaining <= 1e-9:
                            continue

                        condition = line.get("condition") or "Sellable"

                        if condition not in PRODUCT_CONDITIONS:
                            condition = "Sellable"

                        receipt_lines.append({
                            "productId": product_id,
                            "quantity": remaining,
                            "condition": condition,
                        })

                # Nothing left to receive: a repeated click is a safe no-op
                # that never adjusts inventory or writes a wastage record.
                if not receipt_lines:
                    return document

                # Validate the receipt against remaining capacity.
                requested_this_receipt = defaultdict(float)

                for line in receipt_lines:
                    requested_this_receipt[line["productId"]] += line["quantity"]

                for product_id, quantity in requested_this_receipt.items():
                    line = items_by_product[product_id]
                    requested = float(line.get("returnedQuantity") or 0)
                    remaining = requested - already_received.get(product_id, 0.0)

                    if quantity > remaining + 1e-9:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"Cannot receive {quantity} of "
                                f"{line.get('name', product_id)}: only "
                                f"{max(0.0, remaining)} unit(s) still pending"
                            )
                        )

                sellable_by_product = defaultdict(float)
                damaged_by_product = defaultdict(float)

                for line in receipt_lines:
                    if line["condition"] == "Sellable":
                        sellable_by_product[line["productId"]] += line["quantity"]
                    else:
                        damaged_by_product[line["productId"]] += line["quantity"]

                transaction_records = []

                # Sellable units are added back to available inventory via
                # the shared stock-transaction ledger.
                for product_id, quantity in sellable_by_product.items():
                    product = products_collection.find_one(
                        {"id": product_id, "businessId": business_id},
                        session=active_session
                    )

                    if not product:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Product not found: {product_id}"
                        )

                    previous_stock = float(product.get("currentStock", 0) or 0)
                    min_stock = float(product.get("minStockLevel", 0) or 0)

                    if not math.isfinite(previous_stock) or previous_stock < 0:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Invalid product data: {product_id}"
                        )

                    updated_stock = previous_stock + quantity

                    stock_result = products_collection.update_one(
                        {
                            "_id": product["_id"],
                            "businessId": business_id,
                            "currentStock": product.get("currentStock", 0)
                        },
                        {
                            "$set": {
                                "currentStock": updated_stock,
                                "status": _status_for_stock(
                                    updated_stock, min_stock
                                )
                            }
                        },
                        session=active_session
                    )

                    if stock_result.modified_count != 1:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                "Product stock changed while recording the "
                                f"receipt for {product.get('name', product_id)}. "
                                "Please retry."
                            )
                        )

                    transaction_records.append({
                        "id": (
                            f"TX-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}"
                        ),
                        "productId": product_id,
                        "productName": product.get("name", product_id),
                        "sku": product.get("sku", ""),
                        "type": "Stock In",
                        "quantity": quantity,
                        "previousStock": previous_stock,
                        "updatedStock": updated_stock,
                        "date": date_text,
                        "reason": (
                            f"Sales Return Receipt - {return_id} "
                            f"({invoice_number})"
                        ),
                        "performedBy": current_user["fullName"],
                        "businessId": business_id
                    })

                # Damaged units are never made sellable. They are recorded in
                # Wastage Records (linked to this return) and held in the
                # damaged-stock ledger for audit. No stock movement is written
                # because the unit never entered available inventory.
                for product_id, quantity in damaged_by_product.items():
                    line = items_by_product[product_id]
                    product = products_collection.find_one(
                        {"id": product_id, "businessId": business_id},
                        session=active_session
                    )

                    product_name = (
                        product.get("name", product_id) if product else
                        line.get("name", product_id)
                    )
                    sku = (
                        product.get("sku", "") if product else
                        line.get("sku", "")
                    )
                    purchase_price = (
                        float(product.get("purchasePrice", 0) or 0)
                        if product else 0.0
                    )

                    damaged_stock_collection.update_one(
                        {"businessId": business_id, "productId": product_id},
                        {
                            "$inc": {"quantity": quantity},
                            "$set": {
                                "businessId": business_id,
                                "productId": product_id,
                                "productName": product_name,
                                "sku": sku,
                                "lastUpdated": date_text,
                            }
                        },
                        upsert=True,
                        session=active_session
                    )

                    wastage_collection.insert_one({
                        "id": (
                            f"WST-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}"
                        ),
                        "productId": product_id,
                        "productName": product_name,
                        "sku": sku,
                        "quantity": quantity,
                        "costLost": round(purchase_price * quantity, 2),
                        "reason": (
                            f"Damaged Sales Return: {line.get('reason', 'Other')}"
                        ),
                        "disposalMethod": "Damaged return - pending disposal",
                        "authorizedBy": current_user["fullName"],
                        "date": date_only,
                        "businessId": business_id,
                        # Link back to the originating return so the two views
                        # reconcile exactly and cannot be double counted.
                        "source": "Sales Return",
                        "returnId": return_id,
                        "invoiceNumber": invoice_number,
                        "returnDate": document.get("date", ""),
                        "condition": "Damaged",
                        "inspectionDate": date_text,
                        "inspectedBy": current_user["fullName"],
                    }, session=active_session)

                if transaction_records:
                    transactions_collection.insert_many(
                        transaction_records,
                        session=active_session
                    )

                # Apply the received / damaged quantities onto the return
                # lines and recompute the physical status.
                updated_items = []

                for line in document.get("items") or []:
                    line = dict(line)
                    product_id = line.get("productId")
                    line["receivedQuantity"] = (
                        float(line.get("receivedQuantity") or 0)
                        + sellable_by_product.get(product_id, 0.0)
                        + damaged_by_product.get(product_id, 0.0)
                    )
                    line["damagedQuantity"] = (
                        float(line.get("damagedQuantity") or 0)
                        + damaged_by_product.get(product_id, 0.0)
                    )
                    updated_items.append(line)

                new_status = _compute_return_status(updated_items)

                receipt_id = f"RCV-{now.strftime('%Y%m%d%H%M%S%f')}"

                receipt_document = {
                    "id": receipt_id,
                    "businessId": business_id,
                    "returnId": return_id,
                    "invoiceNumber": invoice_number,
                    "requestId": request_id,
                    "date": date_text,
                    "receivedBy": current_user["fullName"],
                    "receivedById": current_user["id"],
                    "notes": (data.notes or "").strip(),
                    "items": [
                        {
                            "productId": line["productId"],
                            "name": items_by_product[line["productId"]].get(
                                "name", line["productId"]
                            ),
                            "quantity": line["quantity"],
                            "condition": line["condition"],
                        }
                        for line in receipt_lines
                    ],
                }

                # Unique (businessId, requestId) makes a retried receipt a
                # no-op rather than a second stock adjustment.
                return_receipts_collection.insert_one(
                    receipt_document,
                    session=active_session
                )

                sellable_total = sum(sellable_by_product.values())
                damaged_total = sum(damaged_by_product.values())

                history_notes = (data.notes or "").strip()

                returns_collection.update_one(
                    {"businessId": business_id, "id": return_id},
                    {
                        "$set": {
                            "items": updated_items,
                            "status": new_status,
                        },
                        "$push": {
                            "history": {
                                "action": "Products received & inspected",
                                "status": new_status,
                                "refundStatus": document.get(
                                    "refundStatus", "Pending"
                                ),
                                "by": current_user["fullName"],
                                "at": datetime.utcnow(),
                                "notes": (
                                    f"{sellable_total:g} sellable, "
                                    f"{damaged_total:g} damaged"
                                    + (f" — {history_notes}" if history_notes else "")
                                ),
                            }
                        }
                    },
                    session=active_session
                )

                updated = returns_collection.find_one(
                    {"businessId": business_id, "id": return_id},
                    session=active_session
                )

                return updated

            result = session.with_transaction(transaction_operation)

        return _serialize_return(result)

    except HTTPException:
        raise

    except DuplicateKeyError:
        # A concurrent retry already recorded this receipt; return the
        # current state instead of adjusting stock again.
        document = returns_collection.find_one({
            "businessId": business_id,
            "id": return_id,
        })

        if not document:
            raise HTTPException(status_code=404, detail="Return not found")

        return _serialize_return(document)

    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to record the physical receipt"
        )


@router.patch("/{return_id}/refund-status")
def update_refund_status(
    return_id: str,
    data: RefundStatusRequest,
    current_user=Depends(require_roles("Admin", "Manager", "Staff"))
):
    if data.refundStatus not in REFUND_STATUSES:
        raise HTTPException(
            status_code=422,
            detail="Refund status must be Pending, Refunded or Rejected"
        )

    business_id = get_business_id(current_user)

    verify_effective_database()

    document = returns_collection.find_one({
        "businessId": business_id,
        "id": return_id
    })

    if not document:
        raise HTTPException(status_code=404, detail="Return not found")

    # Idempotent: re-applying the same status changes nothing, so a retried
    # request can never double-process a refund. A previously rejected refund
    # can be reconsidered here (Rejected -> Refunded/Pending).
    if document.get("refundStatus") == data.refundStatus:
        return _serialize_return(document)

    note = (data.notes or "").strip()
    now = datetime.utcnow()

    set_fields = {
        "refundStatus": data.refundStatus,
        "refundUpdatedBy": current_user["fullName"],
        "refundUpdatedAt": now,
    }

    update_operation = {
        "$set": set_fields,
        "$push": {
            "history": {
                "action": f"Refund marked {data.refundStatus}",
                "from": document.get("refundStatus", "Pending"),
                "refundStatus": data.refundStatus,
                "status": document.get("status", RETURN_STATUS_PENDING),
                "by": current_user["fullName"],
                "at": now,
                "notes": note,
            }
        }
    }

    # The refund completion date is the ONLY date financial reporting uses:
    # revenue is reduced when (and only when) the refund actually completes.
    if data.refundStatus == "Refunded":
        set_fields["refundCompletedAt"] = now
        update_operation["$push"]["history"]["refundCompletedAt"] = now
    else:
        # Moving away from Refunded retires the completion date so a
        # Pending/Rejected refund never reduces revenue.
        update_operation["$unset"] = {"refundCompletedAt": ""}

    # Inventory is deliberately untouched here: a refund status change must
    # never run, or re-run, a stock adjustment.
    returns_collection.update_one(
        {"businessId": business_id, "id": return_id},
        update_operation
    )

    updated = returns_collection.find_one({
        "businessId": business_id,
        "id": return_id
    })

    return _serialize_return(updated)
