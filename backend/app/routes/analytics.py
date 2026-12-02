
"""Analytics endpoints derived from recorded business data.

Both endpoints are strictly scoped to the authenticated user's business
and never accept a business identifier from the client.
"""

from datetime import datetime

from fastapi import APIRouter, Depends

from app.database import db, verify_effective_database
from app.dependencies import get_current_user, get_business_id
from app.timeutils import resolve_timezone, resolve_week_start
from app.analytics import (
    build_forecasts,
    build_anomalies,
    build_net_daily_series,
    build_stockout_days,
    build_sales_summary,
    MIN_DAYS_FOR_TREND,
)


router = APIRouter(prefix="/analytics", tags=["Analytics"])


sales_collection = db["sales"]
products_collection = db["products"]
returns_collection = db["returns"]
transactions_collection = db["transactions"]
wastage_collection = db["wastage"]
anomaly_acknowledgements_collection = db["anomaly_acknowledgements"]

anomaly_acknowledgements_collection.create_index(
    [("businessId", 1), ("anomalyId", 1)],
    unique=True
)


def _business_sales(business_id):
    return list(
        sales_collection.find(
            {"businessId": business_id},
            {"items": 1, "date": 1}
        )
    )


def _business_returns(business_id):
    """Returns feeding the return-adjusted demand figures.

    Only the return lines and their date are read: the forecasting layer
    needs units returned per product per day, nothing else.
    """
    return list(
        returns_collection.find(
            {"businessId": business_id},
            {"items": 1, "date": 1}
        )
    )


def _business_transactions(business_id):
    """Stock ledger movements used to preserve stockout information."""
    return list(
        transactions_collection.find(
            {"businessId": business_id},
            {"productId": 1, "date": 1, "updatedStock": 1}
        )
    )


def _business_products(business_id):
    return list(
        products_collection.find(
            {"businessId": business_id},
            {
                "id": 1,
                "name": 1,
                "currentStock": 1,
                "minStockLevel": 1,
                "category": 1
            }
        )
    )


def _user_sales_filter(business_id, current_user):
    """Restrict sales to what the caller is allowed to see.

    Admin and Manager see every sale in the business. A Staff member sees only
    the sales they personally created, matched by their authenticated user id
    (with the stored cashier name as a legacy fallback) — never an employee id
    supplied by the client.
    """
    if current_user["role"] in ("Admin", "Manager"):
        return {"businessId": business_id}

    return {
        "businessId": business_id,
        "$or": [
            {"cashierId": current_user["id"]},
            {"cashier": current_user["fullName"]},
        ],
    }


def _business_sales_financials(business_id, current_user=None):
    """Invoice totals, dates and invoice numbers for the caller's scope."""
    query = (
        _user_sales_filter(business_id, current_user)
        if current_user else {"businessId": business_id}
    )

    return list(
        sales_collection.find(query, {"total": 1, "date": 1, "invoiceNumber": 1})
    )


def _business_completed_refunds(business_id, current_user=None, invoice_numbers=None):
    """Only successfully completed refunds feed the financial reporting.

    A Staff member is additionally limited to refunds raised against their own
    invoices, so another colleague's refund can never leak into their figures.
    """
    query = {"businessId": business_id, "refundStatus": "Refunded"}

    if invoice_numbers is not None:
        query["invoiceNumber"] = {"$in": list(invoice_numbers)}

    return list(
        returns_collection.find(
            query,
            {
                "refundAmount": 1,
                "refundStatus": 1,
                "refundCompletedAt": 1,
                "invoiceNumber": 1,
            }
        )
    )


def _business_wastage(business_id):
    """Written-off inventory value (cost basis) for the Wastage Loss figure."""
    return list(
        wastage_collection.find(
            {"businessId": business_id},
            {"costLost": 1, "date": 1}
        )
    )


@router.get("/sales-summary")
def get_sales_summary(current_user=Depends(get_current_user)):
    """Refund-adjusted Gross / Completed Refunds / Net Sales per period.

    Net Sales = Gross Sales - refunds completed during the same period, using
    each refund's completion date. Wastage Loss is reported separately and is
    never subtracted from revenue here.

    Business scoping comes from the authenticated user, so one business can
    never read another's figures. A Staff caller additionally receives figures
    for *their own* sales only: business-wide revenue, refund totals and the
    business-wide wastage figure are withheld server-side, so they cannot be
    obtained through a direct API call, the browser network tab or Ask AI.
    """
    business_id = get_business_id(current_user)
    user_tz = resolve_timezone(current_user)
    # The business's configured week-start day drives the weekly period, so
    # every member's weekly figures use the same calendar week.
    week_start = resolve_week_start(current_user)

    if current_user["role"] in ("Admin", "Manager"):
        sales = _business_sales_financials(business_id, current_user)
        refunds = _business_completed_refunds(business_id)
        wastage = _business_wastage(business_id)
    else:
        sales = _business_sales_financials(business_id, current_user)
        own_invoice_numbers = {
            sale.get("invoiceNumber")
            for sale in sales
            if sale.get("invoiceNumber")
        }
        refunds = _business_completed_refunds(
            business_id, current_user, own_invoice_numbers
        )
        # Wastage Loss is a business-wide cost figure and is withheld from
        # Staff, matching the restricted financial KPIs for their role.
        wastage = []

    return build_sales_summary(
        sales, refunds, wastage, tz=user_tz, week_start=week_start
    )


@router.get("/forecast")
def get_forecast(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    # Demand history is grouped on the business's local calendar, so a sale
    # just after local midnight is not attributed to the previous UTC day.
    return build_forecasts(
        _business_products(business_id),
        _business_sales(business_id),
        _business_returns(business_id),
        _business_transactions(business_id),
        tz=resolve_timezone(current_user)
    )


@router.get("/anomalies")
def get_anomalies(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)
    user_tz = resolve_timezone(current_user)
    products = _business_products(business_id)
    sales = _business_sales(business_id)
    returns = _business_returns(business_id)
    transactions = _business_transactions(business_id)

    day_series = build_net_daily_series(sales, returns, tz=user_tz)
    stockout_days = build_stockout_days(transactions, tz=user_tz)

    evaluated_products = sum(
        1
        for product_id, series in day_series.items()
        if len([
            day
            for day, value in series.items()
            if value > 0 and day not in stockout_days.get(product_id, set())
        ]) >= MIN_DAYS_FOR_TREND
    )

    anomalies = build_anomalies(products, sales, returns, transactions, tz=user_tz)

    acknowledged = {
        document["anomalyId"]
        for document in anomaly_acknowledgements_collection.find(
            {"businessId": business_id},
            {"anomalyId": 1}
        )
    }

    return {
        "anomalies": [
            anomaly
            for anomaly in anomalies
            if anomaly["id"] not in acknowledged
        ],
        "hasSufficientData": evaluated_products > 0,
        "evaluatedProducts": evaluated_products,
    }


@router.post("/anomalies/{anomaly_id}/acknowledge", status_code=201)
def acknowledge_anomaly(
    anomaly_id: str,
    current_user=Depends(get_current_user)
):
    business_id = get_business_id(current_user)

    verify_effective_database()

    anomaly_acknowledgements_collection.update_one(
        {"businessId": business_id, "anomalyId": anomaly_id},
        {
            "$set": {
                "businessId": business_id,
                "anomalyId": anomaly_id,
                "acknowledgedBy": current_user["id"],
                "acknowledgedAt": datetime.utcnow()
            }
        },
        upsert=True
    )

    return {"message": "Anomaly acknowledged"}
