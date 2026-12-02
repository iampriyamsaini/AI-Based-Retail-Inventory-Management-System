"""Business-scoped natural-language Q&A engine for Stockify AI.

Every answer is computed directly from the authenticated user's own
business records in MongoDB, respecting role-based access rules and
never fabricating figures or claiming an external LLM when none is used.
"""

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from app.analytics import build_anomalies, build_forecasts
from app.database import db
from app.dependencies import get_business_id
from app.timeutils import (
    DEFAULT_WEEK_START,
    local_date,
    resolve_timezone,
    resolve_week_start,
    start_of_week,
)
# Reuse the exact return-shaping (and the pure, read-only alert builder) the
# rest of the app uses so assistant answers reconcile with the UI.
from app.routes.alerts import build_alerts
from app.routes.returns import load_serialized_returns


products_collection = db["products"]
sales_collection = db["sales"]
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
wastage_collection = db["wastage"]
store_settings_collection = db["store_settings"]
transactions_collection = db["transactions"]

CURRENCY_SYMBOLS = {
    "INR": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}

OPEN_PO_STATUSES = {"Pending", "Approved", "Partially Received", "Ordered"}


def _currency_symbol(business_id):
    settings = store_settings_collection.find_one({"_id": business_id}) or {}
    raw = str(settings.get("currency") or "₹").strip()
    return CURRENCY_SYMBOLS.get(raw.upper(), raw or "₹")


def _store_name(business_id):
    settings = store_settings_collection.find_one({"_id": business_id}) or {}
    return str(settings.get("name") or "your store").strip()


def _fmt_money(amount, symbol):
    return f"{symbol}{float(amount or 0):,.2f}"


def _parse_date(value):
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 2 if fmt == "%Y-%m-%d %H:%M:%S" else len(text)], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _sales_query_for_user(business_id, current_user):
    if current_user.get("role") in ("Admin", "Manager"):
        return {"businessId": business_id}
    return {
        "businessId": business_id,
        "$or": [
            {"cashierId": current_user.get("id")},
            {"cashier": current_user.get("fullName")},
        ],
    }


def _load_products(business_id):
    return list(products_collection.find({"businessId": business_id}))


def _load_sales(business_id, current_user):
    return list(
        sales_collection.find(_sales_query_for_user(business_id, current_user))
    )


def _load_suppliers(business_id):
    return list(suppliers_collection.find({"businessId": business_id}))


def _load_purchase_orders(business_id):
    return list(purchase_orders_collection.find({"businessId": business_id}))


def _load_wastage(business_id):
    return list(wastage_collection.find({"businessId": business_id}).sort("_id", -1))


def _load_returns(business_id):
    return load_serialized_returns(business_id)


def _load_transactions(business_id):
    return list(
        transactions_collection.find(
            {"businessId": business_id},
            {"productId": 1, "date": 1, "updatedStock": 1}
        )
    )


def _load_alerts(business_id, tz=None):
    """Current smart alerts (pure computation; never writes)."""
    try:
        return build_alerts(business_id, tz)
    except Exception:
        return []


def _day_start(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _local_wall(now, tz):
    """The business's local wall-clock for a naive-UTC ``now``.

    Without a timezone the value is already UTC and is returned unchanged, so
    every existing answer stays byte-for-byte identical. With one, calendar
    arithmetic (day / week / month boundaries) is done on the business's own
    clock instead of the server's.
    """
    if tz is None:
        return now

    aware = now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    return aware.astimezone(tz).replace(tzinfo=None)


def _wall_to_utc(local_naive, tz):
    """A local wall-clock datetime -> the naive UTC instant (identity for UTC)."""
    if tz is None:
        return local_naive

    return (
        local_naive.replace(tzinfo=tz)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )


def _local_midnight_utc(now, tz):
    """The business's today midnight as a naive UTC instant."""
    return _wall_to_utc(_day_start(_local_wall(now, tz)), tz)


def _extract_period(text, now, tz=None, week_start=DEFAULT_WEEK_START):
    # Boundaries are computed on the business's local calendar and then
    # converted back to the naive UTC instants the stored sale dates use.
    today = _day_start(_local_wall(now, tz))
    lower = text.lower()

    def window(start_wall, end_wall):
        start = _wall_to_utc(start_wall, tz)
        end = now if end_wall is None else _wall_to_utc(end_wall, tz)
        return start, end

    days_match = re.search(r"(?:last|past)\s+(\d+)\s+days?", lower)
    if days_match:
        n = max(1, min(365, int(days_match.group(1))))
        start, end = window(today - timedelta(days=n - 1), None)
        return f"Last {n} Days", start, end

    if "yesterday" in lower:
        start, end = window(today - timedelta(days=1), today - timedelta(seconds=1))
        return "Yesterday", start, end

    if "today" in lower:
        start, end = window(today, None)
        return "Today", start, end

    if "last week" in lower:
        start_this_week = start_of_week(today, week_start)
        start_last_week = start_this_week - timedelta(days=7)
        end_last_week = start_this_week - timedelta(seconds=1)
        start, end = window(start_last_week, end_last_week)
        return "Last Week", start, end

    if "this week" in lower:
        start_this_week = start_of_week(today, week_start)
        start, end = window(start_this_week, None)
        return "This Week", start, end

    if "last month" in lower:
        first_this_month = today.replace(day=1)
        end_last_month = first_this_month - timedelta(seconds=1)
        start_last_month = end_last_month.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start, end = window(start_last_month, end_last_month)
        return "Last Month", start, end

    if "this month" in lower:
        start, end = window(today.replace(day=1), None)
        return "This Month", start, end

    return None, None, None


def _filter_sales_by_range(sales, start_dt, end_dt):
    if start_dt is None and end_dt is None:
        return sales
    filtered = []
    for sale in sales:
        dt = _parse_date(sale.get("date") or sale.get("createdAt"))
        if not dt:
            continue
        if start_dt and dt < start_dt:
            continue
        if end_dt and dt > end_dt:
            continue
        filtered.append(sale)
    return filtered


def _aggregate_product_sales(sales):
    stats = {}
    for sale in sales:
        for item in sale.get("items") or []:
            name = str(item.get("name") or item.get("productName") or item.get("productId") or "Unknown")
            key = str(item.get("productId") or name)
            qty = float(item.get("quantity") or 0)
            rev = float(item.get("lineTotal") or item.get("subtotal") or (qty * float(item.get("price") or item.get("unitPrice") or 0)))
            entry = stats.setdefault(key, {"name": name, "units": 0.0, "revenue": 0.0})
            entry["units"] += qty
            entry["revenue"] += rev
    return list(stats.values())


def _is_admin_or_manager(current_user):
    return current_user.get("role") in ("Admin", "Manager")


def _answer_forecast(question, products, sales, returns=None, transactions=None, tz=None):
    payload = build_forecasts(products, sales, returns, transactions, tz=tz)
    forecasts = payload.get("productsForecast") or {}
    if not forecasts:
        return {
            "intent": "forecast",
            "text": "📊 No demand projections are available yet. Add products and record sales through the **POS Register**, then ask again — projections are computed from your recorded sales history.",
            "type": "info",
            "suggestions": ["Which products are low in stock?", "What are my top-selling products?"],
        }

    words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) >= 3]
    matched_id = None
    for pid, fc in forecasts.items():
        name_lower = str(fc.get("name") or "").lower()
        if any(w in name_lower for w in words):
            matched_id = pid
            break

    target_id = matched_id or max(
        forecasts.keys(),
        key=lambda k: forecasts[k].get("diagnostics", {}).get("totalUnitsObserved", 0),
    )
    fc = forecasts[target_id]
    observed = fc.get("diagnostics", {}).get("totalUnitsObserved", 0)
    history_days = payload.get("modelMetadata", {}).get("historyDays", 28)

    if not observed:
        return {
            "intent": "forecast",
            "text": (
                f"📊 **{fc['name']}** has no recorded sales in the last {history_days} days, "
                "so a demand projection cannot be computed yet.\n\n"
                "Record sales through the POS to build sales history — I only report statistics from your recorded data."
            ),
            "type": "info",
            "suggestions": ["Show me top-selling products", "Which products are low in stock?"],
        }

    model_name = payload.get("modelMetadata", {}).get("modelName", "Linear trend projection")
    return {
        "intent": "forecast",
        "text": (
            f"🧠 **Demand Projection — {fc['name']}**\n"
            f"(Computed from your recorded sales statistics; no external AI/ML model)\n\n"
            f"• **Current demand rate:** {fc['currentDemandRate']}\n"
            f"• **7-day projected demand:** {fc['predicted7DayTotal']} units\n"
            f"• **15-day projected demand:** {fc['predicted15DayTotal']} units\n"
            f"• **30-day projected demand:** {fc['predicted30DayTotal']} units\n"
            f"• **Trend:** {fc['trend']}\n"
            f"• **Safety stock recommended:** {fc['safetyStockRecommended']} units\n"
            f"• **Suggested reorder quantity:** +{fc['suggestedReorderQuantity']} units\n"
            f"• **Method:** {model_name}"
        ),
        "type": "info",
        "suggestions": ["Which products need reordering?", "What are my top-selling products?"],
    }


def _answer_wastage(wastage_records, symbol, can_see_cost):
    if not wastage_records:
        return {
            "intent": "wastage",
            "text": "✅ **No wastage records found.** Your store has no recorded wastage write-offs.",
            "type": "success",
            "suggestions": ["Which products are approaching expiry?", "Show me low stock items"],
        }

    total_units = sum(float(r.get("quantity") or 0) for r in wastage_records)
    total_loss = sum(float(r.get("costLost") or 0) for r in wastage_records)
    lines = [
        f"🗑️ **Wastage Summary ({len(wastage_records)} records):**",
        f"• **Total units written off:** {total_units:g} units",
    ]
    if can_see_cost:
        lines.append(f"• **Total wastage value (at cost):** {_fmt_money(total_loss, symbol)}")

    lines.append("\n**Recent Wastage Records:**")
    for rec in wastage_records[:5]:
        cost_part = f" | Loss: {_fmt_money(rec.get('costLost', 0), symbol)}" if can_see_cost else ""
        lines.append(
            f"• **{rec.get('productName', 'Product')}** — {float(rec.get('quantity') or 0):g} units "
            f"({rec.get('reason', 'No reason')}{cost_part}) on {rec.get('date', 'N/A')}"
        )

    return {
        "intent": "wastage",
        "text": "\n".join(lines),
        "type": "warning",
        "suggestions": ["Which products have expired?", "Which products are approaching expiry?"],
    }


def _answer_returns_summary(scoped, symbol, period_label):
    """Overall Sales Returns summary for a period (or all time)."""
    scope_note = f" for **{period_label}**" if period_label else ""

    if not scoped:
        return {
            "intent": "returns_summary",
            "text": f"📊 No sales returns recorded{scope_note}.",
            "type": "info",
            "suggestions": [
                "Show all pending return requests",
                "How many returned products were physically received?",
            ],
        }

    requested = sum(
        float(i.get("returnedQuantity") or 0)
        for r in scoped for i in r.get("items") or []
    )
    received = sum(
        float(i.get("receivedQuantity") or 0)
        for r in scoped for i in r.get("items") or []
    )
    damaged = sum(
        float(i.get("damagedQuantity") or 0)
        for r in scoped for i in r.get("items") or []
    )
    total_refund = sum(float(r.get("refundAmount") or 0) for r in scoped)
    pending_refund = sum(
        float(r.get("refundAmount") or 0)
        for r in scoped
        if (r.get("refundStatus") or "Pending") == "Pending"
    )

    return_status = defaultdict(int)
    refund_status = defaultdict(int)

    for r in scoped:
        return_status[r.get("status") or "Pending"] += 1
        refund_status[r.get("refundStatus") or "Pending"] += 1

    scope_text = period_label or "All Time"

    lines = [
        f"🔄 **Sales Returns Summary — {scope_text}:**\n",
        f"• **Return requests:** {len(scoped)}",
        f"• **Units requested:** {requested:g}",
        f"• **Units physically received:** {received:g} "
        f"({damaged:g} damaged, {max(0.0, received - damaged):g} sellable)",
        f"• **Return status:** "
        + ", ".join(f"{k}: {v}" for k, v in return_status.items()),
        f"• **Refund status:** "
        + ", ".join(f"{k}: {v}" for k, v in refund_status.items()),
        f"• **Total refund value:** {_fmt_money(total_refund, symbol)}",
        f"• **Pending refund value:** {_fmt_money(pending_refund, symbol)}",
    ]

    return {
        "intent": "returns_summary",
        "text": "\n".join(lines),
        "type": "info",
        "suggestions": [
            "Show all pending return requests",
            "Which products were returned as damaged?",
            "How have returns affected my net sales?",
        ],
    }


def _answer_returns_net_sales(scoped_returns, sales, symbol, start_dt, end_dt, period_label):
    """Net sales after returns: gross sales minus *completed* refunds only.

    Refunds reduce revenue only once they are successfully completed, so a
    Pending or Rejected refund must never lower Net Sales. Net Sales is
    therefore Gross Sales minus the value of returns whose refund status is
    already ``Refunded``; the outstanding (pending/rejected) value is reported
    separately for visibility.
    """
    scoped_sales = (
        _filter_sales_by_range(sales, start_dt, end_dt)
        if (start_dt is not None or end_dt is not None)
        else sales
    )

    gross = sum(float(s.get("total") or 0) for s in scoped_sales)

    completed_refunds = 0.0
    outstanding_refunds = 0.0

    for record in scoped_returns:
        amount = float(record.get("refundAmount") or 0)
        if record.get("refundStatus") == "Refunded":
            completed_refunds += amount
        else:
            outstanding_refunds += amount

    net = gross - completed_refunds
    rate = (completed_refunds / gross * 100) if gross > 0 else 0.0

    scope_text = period_label or "All Time"

    return {
        "intent": "returns_net_sales",
        "text": (
            f"📉 **How Returns Affect Net Sales — {scope_text}:**\n\n"
            f"• **Gross sales:** {_fmt_money(gross, symbol)} "
            f"({len(scoped_sales)} invoice(s))\n"
            f"• **Completed refunds:** {_fmt_money(completed_refunds, symbol)} "
            f"(deducted from revenue)\n"
            f"• **Net sales:** {_fmt_money(net, symbol)}\n"
            f"• **Return rate:** {rate:.1f}% of gross sales\n"
            f"• **Outstanding refunds:** {_fmt_money(outstanding_refunds, symbol)} "
            f"(pending or rejected — not yet deducted)"
        ),
        "type": "info",
        "suggestions": [
            "Which products have the highest return quantities?",
            "Show all pending return requests",
        ],
    }


def _answer_returns(question, returns, sales, wastage_records, symbol, now, can_see_cost, business_id, tz=None, week_start=DEFAULT_WEEK_START):
    """Answer Sales Returns questions from the authenticated business data."""
    lower = question.lower()
    period_label, start_dt, end_dt = _extract_period(question, now, tz, week_start)

    scoped = (
        _filter_sales_by_range(returns, start_dt, end_dt)
        if period_label
        else returns
    )

    def item_requested(item):
        return float(item.get("returnedQuantity") or 0)

    def item_received(item):
        return float(item.get("receivedQuantity") or 0)

    def item_damaged(item):
        return float(item.get("damagedQuantity") or 0)

    def item_sellable(item):
        return max(0.0, item_received(item) - item_damaged(item))

    def record_requested(record):
        return sum(item_requested(i) for i in record.get("items") or [])

    def record_received(record):
        return sum(item_received(i) for i in record.get("items") or [])

    def record_damaged(record):
        return sum(item_damaged(i) for i in record.get("items") or [])

    def return_status(record):
        return record.get("status") or "Pending"

    def refund_status(record):
        return record.get("refundStatus") or "Pending"

    scope_note = f" for **{period_label}**" if period_label else ""

    # --- Damaged returns recorded in Wastage Records ---
    if "wastage" in lower or "write-off" in lower or "write off" in lower:
        return_wastage = [
            w for w in wastage_records
            if w.get("source") == "Sales Return" or w.get("returnId")
        ]
        units = sum(float(w.get("quantity") or 0) for w in return_wastage)
        value = sum(float(w.get("costLost") or 0) for w in return_wastage)

        lines = [
            f"🗑️ **Damaged Returns in Wastage Records ({len(return_wastage)} record(s)):**\n",
            f"• **Damaged returned units written off:** {units:g} units",
        ]

        if can_see_cost:
            lines.append(f"• **Value written off (at cost):** {_fmt_money(value, symbol)}")

        for w in return_wastage[:5]:
            lines.append(
                f"• **{w.get('productName', 'Product')}** — "
                f"{float(w.get('quantity') or 0):g} units from return "
                f"{w.get('returnId', 'N/A')} (invoice {w.get('invoiceNumber', 'N/A')}, "
                f"{w.get('date', 'N/A')})"
            )

        other = len(wastage_records) - len(return_wastage)
        lines.append(
            f"\n_Expiry / manual write-offs are tracked separately "
            f"({other} record(s)) — see the **Expiry & Wastage** module._"
        )

        return {
            "intent": "returns_wastage",
            "text": "\n".join(lines),
            "type": "warning" if return_wastage else "info",
            "suggestions": [
                "Which products were returned as damaged?",
                "Show all pending return requests",
            ],
        }

    # --- Return details for a specific invoice ---
    matched_invoice = None
    for record in returns:
        invoice = str(record.get("invoiceNumber") or "")
        if invoice and invoice.lower() in lower:
            matched_invoice = invoice
            break

    if matched_invoice:
        invoice_records = [
            r for r in returns if r.get("invoiceNumber") == matched_invoice
        ]
        lines = [
            f"🧾 **Return Details for Invoice {matched_invoice}** "
            f"({len(invoice_records)} return(s)):\n"
        ]

        for r in invoice_records:
            items_text = ", ".join(
                f"{i.get('name', i.get('productId'))} ×{item_requested(i):g}"
                + (f" ({item_received(i):g} received)" if item_received(i) else "")
                + (f" [{i.get('condition')}]" if i.get("condition") else "")
                for i in r.get("items") or []
            )
            lines.append(
                f"• **{r.get('id')}** — {r.get('date')} | "
                f"Return: {return_status(r)} | Refund: {refund_status(r)} "
                f"({_fmt_money(r.get('refundAmount'), symbol)})\n  {items_text}"
            )

        return {
            "intent": "returns_invoice",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": [
                "Show all pending return requests",
                "What is the total refund amount pending?",
            ],
        }

    if "invoice" in lower and ("return" in lower or "refund" in lower):
        invoices = sorted(
            {r.get("invoiceNumber") for r in returns if r.get("invoiceNumber")}
        )

        if not invoices:
            return {
                "intent": "returns_invoice",
                "text": "📋 No returns have been recorded against any invoice yet.",
                "type": "info",
                "suggestions": [
                    "Show all pending return requests",
                    "How many products have been returned this month?",
                ],
            }

        lines = ["🧾 **Invoices with recorded returns:**\n"]
        for invoice in invoices[:12]:
            count = sum(1 for r in returns if r.get("invoiceNumber") == invoice)
            lines.append(f"• **{invoice}** — {count} return(s)")
        lines.append(
            "\nAsk me e.g. \"Show return details for invoice <number>\"."
        )

        return {
            "intent": "returns_invoice",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": [
                "Show all pending return requests",
                "Which refunds have been rejected?",
            ],
        }

    # --- Net sales impact ---
    if "net sales" in lower or (
        "affected" in lower and ("sale" in lower or "revenue" in lower)
    ):
        return _answer_returns_net_sales(
            scoped, sales, symbol, start_dt, end_dt, period_label
        )

    # --- Rejected refunds ---
    if "reject" in lower:
        rejected = [r for r in scoped if refund_status(r) == "Rejected"]

        if not rejected:
            return {
                "intent": "returns_rejected",
                "text": f"✅ **No rejected refunds{scope_note}.**",
                "type": "success",
                "suggestions": [
                    "Show all pending return requests",
                    "What is the total refund amount pending?",
                ],
            }

        total = sum(float(r.get("refundAmount") or 0) for r in rejected)
        lines = [f"🔴 **Rejected Refunds ({len(rejected)}){scope_note}:**\n"]
        for r in rejected[:10]:
            lines.append(
                f"• **{r.get('id')}** — invoice {r.get('invoiceNumber')} | "
                f"{r.get('customerName', 'Walk-in')} | "
                f"{_fmt_money(r.get('refundAmount'), symbol)}"
            )
        lines.append(f"\n• **Total amount rejected:** {_fmt_money(total, symbol)}")
        lines.append(
            "\n_A rejected refund can be reconsidered later from the return's "
            "detail view; this never changes inventory._"
        )

        return {
            "intent": "returns_rejected",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": [
                "What is the total refund amount pending?",
                "Show all pending return requests",
            ],
        }

    # --- Pending refunds (financial) ---
    if "refund" in lower and "pending" in lower:
        pending = [r for r in scoped if refund_status(r) == "Pending"]
        total = sum(float(r.get("refundAmount") or 0) for r in pending)

        if not pending:
            return {
                "intent": "returns_refund_pending",
                "text": f"✅ **No pending refunds{scope_note}.**",
                "type": "success",
                "suggestions": [
                    "Show all pending return requests",
                    "Which refunds have been rejected?",
                ],
            }

        lines = [
            f"⏳ **Pending Refunds ({len(pending)}){scope_note}:**\n",
            f"• **Total pending refund amount:** {_fmt_money(total, symbol)}\n",
        ]
        for r in pending[:10]:
            lines.append(
                f"• **{r.get('id')}** — invoice {r.get('invoiceNumber')} | "
                f"{_fmt_money(r.get('refundAmount'), symbol)}"
            )

        return {
            "intent": "returns_refund_pending",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": [
                "Which refunds have been rejected?",
                "Show all pending return requests",
            ],
        }

    # --- Pending return requests (physical) ---
    if "pending" in lower:
        pending = [r for r in scoped if return_status(r) == "Pending"]

        if not pending:
            return {
                "intent": "returns_pending",
                "text": (
                    f"✅ **No pending return requests{scope_note}.** All requested "
                    "products have been physically received."
                ),
                "type": "success",
                "suggestions": ["How many returned products were physically received?"],
            }

        lines = [f"📋 **Pending Return Requests ({len(pending)}){scope_note}:**\n"]
        for r in pending[:10]:
            lines.append(
                f"• **{r.get('id')}** — invoice {r.get('invoiceNumber')} | "
                f"{r.get('customerName', 'Walk-in')} | "
                f"requested {record_requested(r):g} unit(s), "
                f"received {record_received(r):g}"
            )

        return {
            "intent": "returns_pending",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": [
                "What is the total refund amount pending?",
                "How many returned products were physically received?",
            ],
        }

    # --- Damaged returns ---
    if "damaged" in lower:
        damage_stats = defaultdict(lambda: {"name": "", "units": 0.0})

        for r in scoped:
            for i in r.get("items") or []:
                qty = item_damaged(i) or (
                    item_requested(i) if i.get("condition") == "Damaged" else 0.0
                )
                if qty <= 0:
                    continue

                key = i.get("productId") or i.get("name")
                damage_stats[key]["name"] = i.get("name", key)
                damage_stats[key]["units"] += qty

        if not damage_stats:
            return {
                "intent": "returns_damaged",
                "text": f"✅ **No products were returned as damaged{scope_note}.**",
                "type": "success",
                "suggestions": ["Which products have the highest return quantities?"],
            }

        ordered = sorted(damage_stats.values(), key=lambda x: x["units"], reverse=True)
        total = sum(x["units"] for x in ordered)

        lines = [f"🔴 **Products Returned as Damaged ({len(ordered)}){scope_note}:**\n"]
        for x in ordered[:10]:
            lines.append(f"• **{x['name']}** — {x['units']:g} damaged unit(s)")
        lines.append(
            f"\n• **Total damaged units:** {total:g} — these are recorded in "
            "**Wastage Records**, never added to sellable stock."
        )

        return {
            "intent": "returns_damaged",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": [
                "How many damaged returned products were added to Wastage Records?",
                "Show all pending return requests",
            ],
        }

    # --- Physically received ---
    if "received" in lower or "physically" in lower or "inspect" in lower:
        total_requested = sum(record_requested(r) for r in scoped)
        total_received = sum(record_received(r) for r in scoped)
        total_damaged = sum(record_damaged(r) for r in scoped)
        total_sellable = sum(
            item_sellable(i) for r in scoped for i in r.get("items") or []
        )
        fully = sum(1 for r in scoped if return_status(r) == "Received")
        partial = sum(1 for r in scoped if return_status(r) == "Partially Received")

        return {
            "intent": "returns_received",
            "text": (
                f"📦 **Physically Received Returns{scope_note}:**\n\n"
                f"• **Units physically received:** {total_received:g}\n"
                f"• **Units still requested (pending receipt):** "
                f"{max(0.0, total_requested - total_received):g}\n"
                f"• **Sellable units added back to inventory:** {total_sellable:g}\n"
                f"• **Damaged units (to Wastage Records):** {total_damaged:g}\n"
                f"• **Fully received returns:** {fully} | "
                f"**Partially received:** {partial}"
            ),
            "type": "info",
            "suggestions": [
                "Which products were returned as damaged?",
                "Show all pending return requests",
            ],
        }

    # --- Highest return quantities ---
    if "highest" in lower or "most returned" in lower or "top return" in lower:
        stats = defaultdict(lambda: {"name": "", "units": 0.0})

        for r in scoped:
            for i in r.get("items") or []:
                qty = item_requested(i)
                if qty <= 0:
                    continue

                key = i.get("productId") or i.get("name")
                stats[key]["name"] = i.get("name", key)
                stats[key]["units"] += qty

        if not stats:
            return {
                "intent": "returns_top",
                "text": f"📊 No returns recorded{scope_note}.",
                "type": "info",
                "suggestions": ["Show all pending return requests"],
            }

        ordered = sorted(stats.values(), key=lambda x: x["units"], reverse=True)

        lines = [
            f"🏆 **Products with Highest Return Quantities "
            f"({period_label or 'All Time'}):**\n"
        ]
        for idx, x in enumerate(ordered[:5], 1):
            lines.append(f"{idx}. **{x['name']}** — {x['units']:g} unit(s) returned")

        return {
            "intent": "returns_top",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": [
                "Which products were returned as damaged?",
                "How have returns affected my net sales?",
            ],
        }

    # --- Default: overall returns summary (e.g. how many returned this month) ---
    return _answer_returns_summary(scoped, symbol, period_label)


def _answer_alerts(alerts, business_id):
    """Smart Alerts summary from the same computation the Alerts page uses."""
    if not alerts:
        return {
            "intent": "alerts",
            "text": (
                "✅ **No active smart alerts.** Stock levels, reorder points and "
                "expiry dates are all within their thresholds."
            ),
            "type": "success",
            "suggestions": [
                "Which products are low in stock?",
                "Which products are approaching expiry?",
            ],
        }

    by_severity = defaultdict(list)
    for alert in alerts:
        by_severity[alert.get("severity", "Other")].append(alert)

    lines = [f"🔔 **Smart Alerts ({len(alerts)} active):**\n"]

    for severity, items in sorted(by_severity.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"• **{severity}** — {len(items)} alert(s)")
        for alert in items[:4]:
            lines.append(
                f"  → **{alert.get('productName')}** "
                f"(stock {alert.get('currentStock')}, "
                f"reorder {alert.get('reorderPoint')})"
            )

    return {
        "intent": "alerts",
        "text": "\n".join(lines),
        "type": "warning",
        "suggestions": [
            "Which products are out of stock?",
            "Show pending purchase orders",
        ],
    }


def _answer_expiry(question, products, now, tz=None):
    lower = question.lower()
    # Expiry is a date-only field, so "today" must be the business's own
    # calendar day rather than the UTC day.
    local_today = local_date(now, tz) if tz is not None else now.date()
    today_str = local_today.strftime("%Y-%m-%d")
    days_match = re.search(r"(\d+)\s*days?", lower)
    window_days = int(days_match.group(1)) if days_match else 30

    with_expiry = [p for p in products if p.get("expiryDate")]
    expired = []
    near_expiry = []

    for p in with_expiry:
        exp_str = str(p.get("expiryDate"))[:10]
        exp_dt = _parse_date(exp_str)
        if not exp_dt:
            continue
        diff_days = (exp_dt.date() - local_today).days
        if diff_days < 0:
            expired.append((p, exp_str, diff_days))
        elif diff_days <= window_days:
            near_expiry.append((p, exp_str, diff_days))

    if "expired" in lower and "near" not in lower and "approach" not in lower:
        if not expired:
            return {
                "intent": "expired",
                "text": f"✅ **No expired products.** None of your {len(with_expiry)} tracked products are past their expiry date (checked against {today_str}).",
                "type": "success",
                "suggestions": ["Which products are approaching expiry?", "Show recent wastage records"],
            }
        lines = [f"🔴 **Expired Products ({len(expired)}):**\n"]
        for p, exp_str, diff in expired[:10]:
            lines.append(f"• **{p['name']}** — Expired {exp_str} ({abs(diff)} days ago) | Stock: {p.get('currentStock', 0)}")
        return {
            "intent": "expired",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": ["Show recent wastage records", "Which products are approaching expiry?"],
        }

    if not expired and not near_expiry:
        return {
            "intent": "expiry",
            "text": f"✅ **All clear on expiry!** None of your {len(with_expiry)} products with expiry dates are expired or expiring within {window_days} days.",
            "type": "success",
            "suggestions": ["Show recent wastage records", "Which products are low in stock?"],
        }

    lines = [f"⚠️ **Expiry & Shelf-Life Summary (within {window_days} days):**\n"]
    if expired:
        lines.append(f"• 🔴 **{len(expired)} Expired item(s):**")
        for p, exp_str, _ in expired[:5]:
            lines.append(f"  → **{p['name']}** (Expired: {exp_str}, Stock: {p.get('currentStock', 0)})")
    if near_expiry:
        lines.append(f"• 🟡 **{len(near_expiry)} Approaching expiry (≤{window_days} days):**")
        for p, exp_str, diff in sorted(near_expiry, key=lambda x: x[2])[:8]:
            lines.append(f"  → **{p['name']}** (Expires: {exp_str}, {diff} days left, Stock: {p.get('currentStock', 0)})")

    return {
        "intent": "expiry",
        "text": "\n".join(lines),
        "type": "warning",
        "suggestions": ["Show recent wastage records", "What is the total wastage value?"],
    }


def _answer_purchase_orders(question, purchase_orders, symbol, now, tz=None):
    lower = question.lower()
    # "Overdue" is a date-only comparison, so it runs on the business's day.
    today_date = local_date(now, tz) if tz is not None else now.date()

    overdue = []
    pending = []
    for po in purchase_orders:
        status = po.get("status", "")
        if status in OPEN_PO_STATUSES:
            pending.append(po)
            exp_dt = _parse_date(po.get("expectedDelivery"))
            if exp_dt and exp_dt.date() < today_date:
                overdue.append(po)

    if "overdue" in lower or "late" in lower or "delayed" in lower:
        if not overdue:
            return {
                "intent": "po_overdue",
                "text": f"✅ **No overdue purchase orders.** All {len(pending)} open purchase order(s) are within their expected delivery dates.",
                "type": "success",
                "suggestions": ["Show pending purchase orders", "What is my total purchase value?"],
            }
        lines = [f"⏰ **Overdue Purchase Orders ({len(overdue)}):**\n"]
        for po in overdue[:8]:
            lines.append(
                f"• **{po.get('poNumber', po.get('id'))}** — {po.get('supplierName', 'Unknown Supplier')} | "
                f"Status: {po.get('status')} | Expected: {po.get('expectedDelivery')} | "
                f"Amount: {_fmt_money(po.get('totalAmount', 0), symbol)}"
            )
        return {
            "intent": "po_overdue",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": ["Show pending purchase orders", "Which suppliers do I have?"],
        }

    if "total purchase value" in lower or "purchase value" in lower or "total po" in lower:
        total_val = sum(float(po.get("totalAmount") or 0) for po in purchase_orders)
        completed_val = sum(
            float(po.get("totalAmount") or 0)
            for po in purchase_orders
            if po.get("status") in ("Completed", "Received")
        )
        pending_val = sum(float(po.get("totalAmount") or 0) for po in pending)
        return {
            "intent": "po_value",
            "text": (
                f"🧾 **Purchase Order Valuation ({len(purchase_orders)} total POs):**\n\n"
                f"• **Total Purchase Value:** {_fmt_money(total_val, symbol)}\n"
                f"• **Completed / Received Value:** {_fmt_money(completed_val, symbol)}\n"
                f"• **Open / Pending PO Value:** {_fmt_money(pending_val, symbol)} ({len(pending)} orders)"
            ),
            "type": "info",
            "suggestions": ["Show pending purchase orders", "Which purchase orders are overdue?"],
        }

    if not purchase_orders:
        return {
            "intent": "po_pending",
            "text": "📋 **No purchase orders found** for your business yet.",
            "type": "info",
            "suggestions": ["Which products need reordering?", "Which suppliers do I have?"],
        }

    if not pending:
        return {
            "intent": "po_pending",
            "text": f"✅ **No pending purchase orders.** All {len(purchase_orders)} purchase order(s) have been completed or closed.",
            "type": "success",
            "suggestions": ["What is my total purchase value?", "Which products need reordering?"],
        }

    lines = [
        f"📋 **Pending / Open Purchase Orders ({len(pending)}):**\n",
    ]
    for po in pending[:8]:
        is_late = False
        exp_dt = _parse_date(po.get("expectedDelivery"))
        if exp_dt and exp_dt.date() < today_date:
            is_late = True
        late_tag = " 🔴 OVERDUE" if is_late else ""
        lines.append(
            f"• **{po.get('poNumber', po.get('id'))}** ({po.get('status')}{late_tag}) — "
            f"{po.get('supplierName', 'Unknown')} | {_fmt_money(po.get('totalAmount', 0), symbol)} | "
            f"Expected: {po.get('expectedDelivery', 'N/A')}"
        )

    return {
        "intent": "po_pending",
        "text": "\n".join(lines),
        "type": "warning" if overdue else "info",
        "suggestions": ["Which purchase orders are overdue?", "What is my total purchase value?"],
    }


def _answer_suppliers(question, suppliers, products, purchase_orders):
    lower = question.lower()
    # Check if user is asking which supplier supplies a specific product
    product_query = re.search(r"suppl(?:y|ies|ier for|iers for)\s+(?:the\s+)?(.+?)(?:\?|$)", lower)
    if product_query:
        target = product_query.group(1).strip()
        # Ignore generic phrases like "a particular product" or "my products"
        if target and target not in ("a particular product", "products", "items"):
            matched_products = [
                p for p in products
                if target in str(p.get("name") or "").lower()
                or target in str(p.get("sku") or "").lower()
            ]
            if matched_products:
                lines = [f"🚛 **Supplier Lookup for \"{target}\":**\n"]
                for p in matched_products[:5]:
                    sup_names = set()
                    if p.get("supplierName"):
                        sup_names.add(p["supplierName"])
                    for po in purchase_orders:
                        for item in po.get("items") or []:
                            if item.get("productId") == p.get("id") or str(item.get("name") or "").lower() == str(p.get("name") or "").lower():
                                if po.get("supplierName"):
                                    sup_names.add(po["supplierName"])
                    sup_text = ", ".join(sorted(sup_names)) if sup_names else "No supplier assigned yet"
                    lines.append(f"• **{p['name']}** (SKU: {p.get('sku', 'N/A')}) → {sup_text}")
                return {
                    "intent": "supplier_for_product",
                    "text": "\n".join(lines),
                    "type": "info",
                    "suggestions": ["Which suppliers do I have?", "Show pending purchase orders"],
                }

    if not suppliers:
        return {
            "intent": "suppliers",
            "text": "🚛 **No suppliers recorded yet.** Add vendors in the **Suppliers** module to track lead times and purchase orders.",
            "type": "info",
            "suggestions": ["Show pending purchase orders", "Which products are low in stock?"],
        }

    lines = [f"🚛 **Active Suppliers ({len(suppliers)}):**\n"]
    for s in suppliers[:10]:
        lead = f"{s.get('leadTime')} days" if s.get("leadTime") is not None else "N/A"
        lines.append(
            f"• **{s.get('name', 'Unnamed')}** — Contact: {s.get('contactPerson', 'N/A')} | "
            f"Phone: {s.get('phone', 'N/A')} | Lead Time: {lead}"
        )

    return {
        "intent": "suppliers",
        "text": "\n".join(lines),
        "type": "info",
        "suggestions": ["Show pending purchase orders", "Which purchase orders are overdue?"],
    }


def _answer_top_products(question, products, sales, symbol, now, tz=None, week_start=DEFAULT_WEEK_START):
    lower = question.lower()
    period_label, start_dt, end_dt = _extract_period(question, now, tz, week_start)
    scoped_sales = _filter_sales_by_range(sales, start_dt, end_dt)
    agg = _aggregate_product_sales(scoped_sales)

    if not agg:
        scope_note = f" for **{period_label}**" if period_label else ""
        return {
            "intent": "top_products",
            "text": f"📊 No recorded sales{scope_note} yet. Record sales in the **POS Register** to see top-selling products.",
            "type": "info",
            "suggestions": ["Which products are low in stock?", "What is the total inventory value?"],
        }

    by_revenue = any(kw in lower for kw in ("revenue", "earning", "highest value", "most money"))
    slow_moving = any(kw in lower for kw in ("slow", "least", "lowest selling", "worst"))

    if slow_moving:
        sold_map = {entry["name"]: entry for entry in agg}
        zero_or_low = []
        for p in products:
            entry = sold_map.get(p["name"], {"name": p["name"], "units": 0.0, "revenue": 0.0})
            zero_or_low.append(entry)
        zero_or_low.sort(key=lambda x: (x["units"], x["revenue"]))
        lines = [f"🐢 **Slow-Moving Products ({period_label or 'All Recorded Sales'}):**\n"]
        for i, item in enumerate(zero_or_low[:5], 1):
            lines.append(f"{i}. **{item['name']}** — {item['units']:g} units sold ({_fmt_money(item['revenue'], symbol)})")
        return {
            "intent": "slow_products",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": ["What are my top-selling products?", "Which products have the highest stock levels?"],
        }

    agg.sort(key=lambda x: x["revenue"] if by_revenue else x["units"], reverse=True)
    metric_label = "Revenue" if by_revenue else "Volume"
    scope_text = period_label or f"{len(scoped_sales)} recorded invoices"
    lines = [f"🏆 **Top-Selling Products by {metric_label}** ({scope_text}):\n"]
    for i, item in enumerate(agg[:5], 1):
        lines.append(
            f"{i}. **{item['name']}** — {item['units']:g} units sold | Revenue: {_fmt_money(item['revenue'], symbol)}"
        )

    return {
        "intent": "top_products",
        "text": "\n".join(lines),
        "type": "success",
        "suggestions": ["Which products generated the highest revenue?", "What were my sales this week?"],
    }


def _sales_stats(sales_list):
    revenue = sum(float(s.get("total") or 0) for s in sales_list)
    units = sum(
        float(i.get("quantity") or 0)
        for s in sales_list
        for i in (s.get("items") or [])
    )
    count = len(sales_list)
    avg = revenue / count if count else 0.0
    return {"revenue": revenue, "units": units, "count": count, "avg": avg}


def _answer_sales_comparison(question, sales, symbol, now, tz=None, week_start=DEFAULT_WEEK_START):
    lower = question.lower()
    # Period edges are computed on the business's local calendar, then turned
    # back into the naive UTC instants the stored sale dates use.
    today = _day_start(_local_wall(now, tz))

    def span(start_wall, end_wall):
        start = _wall_to_utc(start_wall, tz)
        end = now if end_wall is None else _wall_to_utc(end_wall, tz)
        return start, end

    if "yesterday" in lower or "today" in lower:
        p1_label = "Today"; p1_start, p1_end = span(today, None)
        p2_label = "Yesterday"; p2_start, p2_end = span(today - timedelta(days=1), today - timedelta(seconds=1))
    elif "month" in lower:
        first_this = today.replace(day=1)
        end_last = first_this - timedelta(seconds=1)
        start_last = end_last.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        p1_label = "This Month"; p1_start, p1_end = span(first_this, None)
        p2_label = "Last Month"; p2_start, p2_end = span(start_last, end_last)
    else:
        start_this_week = start_of_week(today, week_start)
        start_last_week = start_this_week - timedelta(days=7)
        end_last_week = start_this_week - timedelta(seconds=1)
        p1_label = "This Week"; p1_start, p1_end = span(start_this_week, None)
        p2_label = "Last Week"; p2_start, p2_end = span(start_last_week, end_last_week)

    s1 = _sales_stats(_filter_sales_by_range(sales, p1_start, p1_end))
    s2 = _sales_stats(_filter_sales_by_range(sales, p2_start, p2_end))

    if s2["revenue"] > 0:
        pct = ((s1["revenue"] - s2["revenue"]) / s2["revenue"]) * 100
        delta_text = f"{pct:+.1f}% vs {p2_label}"
    elif s1["revenue"] > 0:
        delta_text = f"No sales recorded in {p2_label} for baseline"
    else:
        delta_text = "No sales recorded in either period"

    return {
        "intent": "sales_comparison",
        "text": (
            f"📊 **Sales Comparison: {p1_label} vs {p2_label}**\n\n"
            f"• **{p1_label}:** {_fmt_money(s1['revenue'], symbol)} ({s1['count']} orders, {s1['units']:g} units)\n"
            f"• **{p2_label}:** {_fmt_money(s2['revenue'], symbol)} ({s2['count']} orders, {s2['units']:g} units)\n"
            f"• **Change:** {delta_text}"
        ),
        "type": "info",
        "suggestions": ["What were my sales today?", "What are my top-selling products?"],
    }


def _answer_sales_summary(question, sales, symbol, now, business_id, tz=None, week_start=DEFAULT_WEEK_START):
    period_label, start_dt, end_dt = _extract_period(question, now, tz, week_start)
    today = _local_midnight_utc(now, tz)
    today_stats = _sales_stats(_filter_sales_by_range(sales, today, now))

    if period_label:
        scoped = _sales_stats(_filter_sales_by_range(sales, start_dt, end_dt))
        return {
            "intent": "sales_summary",
            "text": (
                f"💰 **Sales Summary — {period_label} ({_store_name(business_id)}):**\n\n"
                f"• **Revenue:** {_fmt_money(scoped['revenue'], symbol)}\n"
                f"• **Orders:** {scoped['count']} invoices\n"
                f"• **Units Sold:** {scoped['units']:g} units\n"
                f"• **Average Order Value:** {_fmt_money(scoped['avg'], symbol)}"
            ),
            "type": "info",
            "suggestions": ["Compare sales this week vs last week", "What are my top-selling products?"],
        }

    all_stats = _sales_stats(sales)
    return {
        "intent": "sales_summary",
        "text": (
            f"💰 **Sales & Revenue Summary ({_store_name(business_id)}):**\n\n"
            f"• **Today's Sales:** {_fmt_money(today_stats['revenue'], symbol)} ({today_stats['count']} orders)\n"
            f"• **Total Recorded Revenue:** {_fmt_money(all_stats['revenue'], symbol)} ({all_stats['count']} invoices)\n"
            f"• **Total Units Sold:** {all_stats['units']:g} units\n"
            f"• **Average Ticket Size:** {_fmt_money(all_stats['avg'], symbol)}"
        ),
        "type": "info",
        "suggestions": ["What were my sales this week?", "Compare sales this week vs last week"],
    }


def _answer_stock_levels(question, products, symbol, can_see_cost, business_id):
    lower = question.lower()
    out_of_stock = [p for p in products if float(p.get("currentStock") or 0) <= 0]
    low_stock = [
        p for p in products
        if 0 < float(p.get("currentStock") or 0) <= float(p.get("minStockLevel") or 0)
    ]
    approaching = [
        p for p in products
        if float(p.get("minStockLevel") or 0) > 0
        and float(p.get("minStockLevel") or 0) < float(p.get("currentStock") or 0) <= float(p.get("minStockLevel") or 0) * 1.25
    ]

    if "out of stock" in lower or "zero stock" in lower or "no stock" in lower:
        if not out_of_stock:
            return {
                "intent": "out_of_stock",
                "text": f"✅ **No out-of-stock products.** All {len(products)} products have positive stock.",
                "type": "success",
                "suggestions": ["Which products are low in stock?", "What is the total inventory value?"],
            }
        lines = [f"🔴 **Out-of-Stock Products ({len(out_of_stock)}):**\n"]
        for p in out_of_stock[:10]:
            lines.append(f"• **{p['name']}** (SKU: {p.get('sku', 'N/A')}, Min Stock: {p.get('minStockLevel', 0)})")
        return {
            "intent": "out_of_stock",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": ["Which products need reordering?", "Show pending purchase orders"],
        }

    if "highest stock" in lower or "most stock" in lower or "overstock" in lower:
        if not products:
            return {
                "intent": "highest_stock",
                "text": "📦 No products found in your inventory yet.",
                "type": "info",
                "suggestions": ["What is the total inventory value?"],
            }
        top_stock = sorted(products, key=lambda p: float(p.get("currentStock") or 0), reverse=True)[:5]
        lines = ["📦 **Products with Highest Stock Levels:**\n"]
        for i, p in enumerate(top_stock, 1):
            lines.append(f"{i}. **{p['name']}** — {float(p.get('currentStock') or 0):g} units (Min: {p.get('minStockLevel', 0)})")
        return {
            "intent": "highest_stock",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": ["Which products are low in stock?", "What is the total inventory value?"],
        }

    if "approaching" in lower and "reorder" in lower:
        items = low_stock + approaching
        if not items and not out_of_stock:
            return {
                "intent": "approaching_reorder",
                "text": f"✅ All {len(products)} products are comfortably above their reorder levels.",
                "type": "success",
                "suggestions": ["What is the total inventory value?", "What are my top-selling products?"],
            }
        lines = [f"🟡 **Products At or Approaching Reorder Level ({len(out_of_stock) + len(items)}):**\n"]
        for p in out_of_stock[:5]:
            lines.append(f"• 🔴 **{p['name']}** — 0 units (Min: {p.get('minStockLevel', 0)})")
        for p in low_stock[:5]:
            lines.append(f"• 🟠 **{p['name']}** — {p.get('currentStock', 0)}/{p.get('minStockLevel', 0)} units (Below min)")
        for p in approaching[:5]:
            lines.append(f"• 🟡 **{p['name']}** — {p.get('currentStock', 0)}/{p.get('minStockLevel', 0)} units (Approaching min)")
        return {
            "intent": "approaching_reorder",
            "text": "\n".join(lines),
            "type": "warning",
            "suggestions": ["Show pending purchase orders", "Which products are out of stock?"],
        }

    if any(kw in lower for kw in ("inventory value", "stock value", "valuation", "total stock", "total products")):
        total_units = sum(float(p.get("currentStock") or 0) for p in products)
        retail_val = sum(float(p.get("currentStock") or 0) * float(p.get("sellingPrice") or 0) for p in products)
        cost_val = sum(float(p.get("currentStock") or 0) * float(p.get("purchasePrice") or 0) for p in products)
        lines = [
            f"📦 **Inventory Valuation ({_store_name(business_id)}):**\n",
            f"• **Total SKUs:** {len(products)} products",
            f"• **Total Units in Stock:** {total_units:,.0f} units",
            f"• **Retail Value (at selling price):** {_fmt_money(retail_val, symbol)}",
        ]
        if can_see_cost:
            lines.append(f"• **Inventory Cost Value (at purchase price):** {_fmt_money(cost_val, symbol)}")
        else:
            lines.append("• **Inventory Cost Value:** Restricted to Admin and Manager roles")
        lines.append(f"• **Low Stock:** {len(low_stock)} | **Out of Stock:** {len(out_of_stock)}")
        return {
            "intent": "inventory_value",
            "text": "\n".join(lines),
            "type": "info",
            "suggestions": ["Which products are low in stock?", "Which products have the highest stock levels?"],
        }

    # Default: low stock / reorder
    if not low_stock and not out_of_stock:
        return {
            "intent": "low_stock",
            "text": f"✅ **Great news!** All {len(products)} products have stock above their minimum thresholds.",
            "type": "success",
            "suggestions": ["What is the total inventory value?", "What are my top-selling products?"],
        }

    lines = [f"📦 **{len(out_of_stock) + len(low_stock)} product(s) need restocking:**\n"]
    for p in out_of_stock[:6]:
        lines.append(f"• 🔴 **{p['name']}** — OUT OF STOCK (Min: {p.get('minStockLevel', 0)})")
    for p in low_stock[:8]:
        suggested = max(int(float(p.get("minStockLevel") or 0) * 3), 20)
        sup = p.get("supplierName") or "default supplier"
        lines.append(
            f"• 🟡 **{p['name']}** — {p.get('currentStock', 0)}/{p.get('minStockLevel', 0)} units "
            f"(Suggested reorder: +{suggested} via {sup})"
        )
    return {
        "intent": "low_stock",
        "text": "\n".join(lines),
        "type": "warning",
        "suggestions": ["Show pending purchase orders", "Which products are out of stock?"],
    }


def _answer_business_overview(products, sales, purchase_orders, wastage_records, symbol, now, business_id, returns=None, transactions=None, tz=None, week_start=DEFAULT_WEEK_START):
    today = _local_midnight_utc(now, tz)
    today_stats = _sales_stats(_filter_sales_by_range(sales, today, now))
    # "This Week" is the business's calendar week (configured week-start day),
    # not a rolling 7-day window, so it matches the Dashboard / Analytics card.
    week_local_start = start_of_week(_day_start(_local_wall(now, tz)), week_start)
    week_stats = _sales_stats(
        _filter_sales_by_range(sales, _wall_to_utc(week_local_start, tz), now)
    )
    local_today = local_date(now, tz) if tz is not None else now.date()
    out_of_stock = [p for p in products if float(p.get("currentStock") or 0) <= 0]
    low_stock = [
        p for p in products
        if 0 < float(p.get("currentStock") or 0) <= float(p.get("minStockLevel") or 0)
    ]
    expired = [
        p for p in products
        if p.get("expiryDate") and (_parse_date(str(p.get("expiryDate"))[:10]) or now).date() < local_today
    ]
    open_pos = [po for po in purchase_orders if po.get("status") in OPEN_PO_STATUSES]
    overdue_pos = [
        po for po in open_pos
        if _parse_date(po.get("expectedDelivery")) and _parse_date(po.get("expectedDelivery")).date() < local_today
    ]
    anomalies = build_anomalies(products, sales, returns, transactions, now=now, tz=tz)

    returns = returns or []
    pending_returns = [
        r for r in returns if (r.get("status") or "Pending") == "Pending"
    ]
    pending_refund = sum(
        float(r.get("refundAmount") or 0)
        for r in returns
        if (r.get("refundStatus") or "Pending") == "Pending"
    )

    issues = []
    if out_of_stock:
        issues.append(f"{len(out_of_stock)} product(s) out of stock")
    if low_stock:
        issues.append(f"{len(low_stock)} product(s) low in stock")
    if expired:
        issues.append(f"{len(expired)} expired product(s)")
    if overdue_pos:
        issues.append(f"{len(overdue_pos)} overdue purchase order(s)")
    if anomalies:
        issues.append(f"{len(anomalies)} unusual sales activity alert(s)")

    issues_line = ", ".join(issues) if issues else "No critical inventory or sales issues detected"

    return {
        "intent": "business_overview",
        "text": (
            f"📈 **Business Performance Summary — {_store_name(business_id)}**\n\n"
            f"• **Today's Sales:** {_fmt_money(today_stats['revenue'], symbol)} ({today_stats['count']} orders)\n"
            f"• **This Week Sales:** {_fmt_money(week_stats['revenue'], symbol)} ({week_stats['count']} orders)\n"
            f"• **Catalog & Stock:** {len(products)} products | {len(low_stock)} low stock | {len(out_of_stock)} out of stock\n"
            f"• **Open Purchase Orders:** {len(open_pos)} ({len(overdue_pos)} overdue)\n"
            f"• **Sales Returns:** {len(returns)} ({len(pending_returns)} pending receipt) | "
            f"Pending refunds: {_fmt_money(pending_refund, symbol)}\n"
            f"• **Wastage Records:** {len(wastage_records)} recorded write-offs "
            f"(incl. damaged returns)\n"
            f"• **Key Attention Areas:** {issues_line}"
        ),
        "type": "warning" if issues else "success",
        "suggestions": ["Which products are low in stock?", "What are my top-selling products?", "Show pending purchase orders"],
    }


def answer_business_question(question: str, current_user: dict, now: datetime | None = None) -> dict:
    """Answer a business question using the authenticated user's live DB data."""
    now = now or datetime.utcnow()
    business_id = get_business_id(current_user)
    # Every period boundary, "today" comparison and demand grouping below is
    # evaluated on the signed-in business's own timezone, never the server's.
    tz = resolve_timezone(current_user)
    # Weekly answers follow the business's configured calendar-week start so
    # Ask AI agrees with the Dashboard and Sales Analytics.
    week_start = resolve_week_start(current_user)
    text = (question or "").strip()
    lower = text.lower()
    can_see_cost = _is_admin_or_manager(current_user)
    symbol = _currency_symbol(business_id)

    if not text or lower in ("help", "hi", "hello") or "what can you" in lower or "what do you" in lower:
        return {
            "intent": "help",
            "text": (
                f"👋 **Hello! I'm the Stockify AI Assistant for {_store_name(business_id)}.**\n\n"
                "I answer questions from your live business records. Try asking:\n"
                "• **Sales:** \"What are my top-selling products?\", \"What were my sales this week?\", \"Compare sales this week vs last week\"\n"
                "• **Inventory:** \"Which products are low in stock?\", \"Which products are out of stock?\", \"What is the total inventory value?\"\n"
                "• **Purchasing:** \"Which suppliers do I have?\", \"Show pending purchase orders\", \"Which purchase orders are overdue?\"\n"
                "• **Sales Returns:** \"How many products have been returned this month?\", \"What is the total refund amount pending?\", \"Which products were returned as damaged?\"\n"
                "• **Expiry & Wastage:** \"Which products are approaching expiry?\", \"What is the total wastage value?\", \"How many damaged returned products were added to Wastage Records?\"\n"
                "• **AI Demand Forecasting:** \"Which products should I restock?\", \"Forecast demand for the next 30 days\"\n"
                "• **Smart Alerts:** \"What alerts do I have?\"\n"
                "• **Overview:** \"Give me a business performance summary\""
            ),
            "type": "info",
            "suggestions": [
                "What are my top-selling products?",
                "How many products have been returned this month?",
                "What is the total refund amount pending?",
                "Give me a business performance summary",
            ],
        }

    products = _load_products(business_id)
    sales = _load_sales(business_id, current_user)
    suppliers = _load_suppliers(business_id)
    purchase_orders = _load_purchase_orders(business_id)
    wastage_records = _load_wastage(business_id)
    returns = _load_returns(business_id)
    transactions = _load_transactions(business_id)

    # 1. Forecast / demand projection
    if re.search(r"forecast|demand|predict|projection|reorder point|restock point", lower):
        return _answer_forecast(text, products, sales, returns, transactions, tz=tz)

    # 2. Sales Returns (includes returns whose damaged units land in Wastage
    #    Records). Checked early so "returns", "refund" and "returned ... damaged"
    #    questions are not swallowed by the generic wastage/sales rules below.
    returns_kw = ("return", "refund", "returned")
    if any(kw in lower for kw in returns_kw):
        return _answer_returns(
            text, returns, sales, wastage_records, symbol, now, can_see_cost, business_id, tz=tz, week_start=week_start
        )

    # 3. Wastage
    if any(kw in lower for kw in ("wastage", "waste", "write-off", "write off", "disposal", "spoilage")):
        return _answer_wastage(wastage_records, symbol, can_see_cost)

    # 4. Expiry
    if any(kw in lower for kw in ("expir", "shelf life")):
        return _answer_expiry(text, products, now, tz=tz)

    # 5. Smart Alerts
    if any(kw in lower for kw in ("alert", "notification", "needs attention", "restock alert")):
        return _answer_alerts(_load_alerts(business_id, tz), business_id)

    # 6. Purchase orders (checked BEFORE generic "reorder" so "pending purchase orders" routes here)
    if any(kw in lower for kw in ("purchase order", "overdue po", "pending po", "po status", "purchase value")) or re.search(r"\bpos?\b", lower):
        return _answer_purchase_orders(text, purchase_orders, symbol, now, tz=tz)

    # 7. Suppliers
    if any(kw in lower for kw in ("supplier", "vendor", "lead time", "who supplies", "which supplies")):
        return _answer_suppliers(text, suppliers, products, purchase_orders)

    # 8. Business overview / issues / recent activity
    if any(kw in lower for kw in ("business performance", "business summary", "overview", "recent activity", "recent business", "important inventory", "sales issues", "health check", "what needs attention")):
        return _answer_business_overview(products, sales, purchase_orders, wastage_records, symbol, now, business_id, returns, transactions, tz=tz, week_start=week_start)

    # 9. Top-selling / highest revenue / slow-moving products
    if any(kw in lower for kw in ("top sell", "top-sell", "best sell", "best-sell", "selling the most", "most sold", "popular product", "fast moving", "highest revenue", "top revenue", "slow moving", "slow-moving", "least selling")):
        return _answer_top_products(text, products, sales, symbol, now, tz=tz, week_start=week_start)

    # 10. Sales comparisons
    if "compare" in lower and ("sale" in lower or "revenue" in lower or "week" in lower or "month" in lower or "today" in lower or "yesterday" in lower):
        return _answer_sales_comparison(text, sales, symbol, now, tz=tz, week_start=week_start)

    # 11. Sales & revenue summaries
    if any(kw in lower for kw in ("sales", "revenue", "earning", "how much did we sell", "how much", "average order", "ticket size")):
        return _answer_sales_summary(text, sales, symbol, now, business_id, tz=tz, week_start=week_start)

    # 12. Inventory & stock levels
    if any(kw in lower for kw in ("low stock", "low in stock", "running low", "low inventory", "out of stock", "zero stock", "no stock", "highest stock", "most stock", "overstock", "reorder", "replenish", "inventory value", "stock value", "valuation", "total stock", "total products", "inventory status")):
        return _answer_stock_levels(text, products, symbol, can_see_cost, business_id)

    return {
        "intent": "unknown",
        "text": (
            f"🤔 I couldn't match **\"{text}\"** to a specific report.\n\n"
            "I can answer questions using your real business data about:\n"
            "• Top-selling products, sales summaries & period comparisons\n"
            "• Low stock, out-of-stock, highest stock & inventory value\n"
            "• Suppliers, pending & overdue purchase orders\n"
            "• Sales returns, refunds, damaged returns & net sales impact\n"
            "• Expiry alerts, wastage records (incl. damaged returns) & demand forecasts\n"
            "• Smart alerts across stock, expiry and reorder thresholds"
        ),
        "type": "default",
        "suggestions": [
            "What are my top-selling products?",
            "How many products have been returned this month?",
            "Which products are low in stock?",
            "Give me a business performance summary",
        ],
    }
