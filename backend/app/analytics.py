
"""Statistical analytics computed from recorded sales data.

Every calculation here is transparent, dependency-free statistics:
ordinary-least-squares trend projection, rolling means and z-score
outlier detection. No machine-learning model is used or implied, so the
values reported to the UI are reproducible from the sales data alone.
"""

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from app.timeutils import DEFAULT_WEEK_START, local_date, start_of_week


SALE_DATE_FORMAT = "%Y-%m-%d %H:%M"

# How many trailing days of sales feed the models.
HISTORY_DAYS = 28

# Minimum trailing days before a trend is considered meaningful.
MIN_DAYS_FOR_TREND = 3

# Absolute z-score above which a day is flagged as an anomaly.
ANOMALY_Z_THRESHOLD = 2.0

# Maximum number of anomalies surfaced, newest first.
MAX_ANOMALIES = 12


def _parse_sale_datetime(value):
    if isinstance(value, datetime):
        return value

    if not value:
        return None

    try:
        return datetime.strptime(str(value), SALE_DATE_FORMAT)
    except (ValueError, TypeError):
        return None


def _day_floor(moment):
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _local_day_start(now, tz):
    """The user's local midnight as a naive wall-clock datetime.

    Stored sale/return stamps are naive UTC wall-clock values, so every
    boundary is ultimately compared in UTC. Without a timezone this is the
    UTC day floor (the original behaviour); with one it is the *local*
    midnight, kept naive so callers can convert it to the matching UTC
    instant in one step.
    """
    if tz is None:
        return _day_floor(now)

    aware = now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    return aware.astimezone(tz).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def _local_to_utc_instant(local_naive, tz):
    """A naive local wall-clock datetime -> the naive UTC instant.

    Without a timezone the value is already UTC and is returned unchanged.
    With one, interpreting the wall clock in the user's zone and converting
    keeps the boundaries aligned with local midnight across month/year
    rollovers and daylight-saving transitions.
    """
    if tz is None:
        return local_naive

    return (
        local_naive.replace(tzinfo=tz)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )


def _day_key(moment, tz):
    """The calendar key a moment is bucketed under.

    Without a timezone the existing UTC day floor (a naive UTC midnight) is
    preserved, so current behaviour is unchanged. With a timezone the
    *business's* local calendar day is used, so a sale recorded at 03:04 IST
    (21:34 UTC the previous day) counts as demand on the local day rather
    than the UTC one.
    """
    if tz is None:
        return _day_floor(moment)

    return local_date(moment, tz)


def build_daily_unit_series(sales, window_days=HISTORY_DAYS, tz=None):
    """Map ``productId`` -> ``{day: units}`` of **gross** units sold."""
    today = _day_key(datetime.utcnow(), tz)
    cutoff = today - timedelta(days=window_days - 1)

    series = defaultdict(lambda: defaultdict(float))

    for sale in sales:
        when = _parse_sale_datetime(sale.get("date"))

        if when is None:
            continue

        day = _day_key(when, tz)

        if day < cutoff or day > today:
            continue

        for item in sale.get("items") or []:
            product_id = item.get("productId")

            if not product_id:
                continue

            try:
                quantity = float(item.get("quantity") or 0)
            except (TypeError, ValueError):
                continue

            if math.isfinite(quantity):
                series[product_id][day] += quantity

    return series


def build_daily_return_series(returns, window_days=HISTORY_DAYS, tz=None):
    """Map ``productId`` -> ``{day: returned units}`` for the window.

    Returns are attributed to the day they were recorded, which is the day
    the demand signal is actually reversed. Damaged and sellable returns
    both reduce net demand: the customer did not keep the goods either way.
    """
    today = _day_key(datetime.utcnow(), tz)
    cutoff = today - timedelta(days=window_days - 1)

    series = defaultdict(lambda: defaultdict(float))

    for record in returns or []:
        when = _parse_sale_datetime(record.get("date"))

        if when is None:
            continue

        day = _day_key(when, tz)

        if day < cutoff or day > today:
            continue

        for item in record.get("items") or []:
            product_id = item.get("productId")

            if not product_id:
                continue

            try:
                quantity = float(item.get("returnedQuantity") or 0)
            except (TypeError, ValueError):
                continue

            if math.isfinite(quantity) and quantity > 0:
                series[product_id][day] += quantity

    return series


def build_net_daily_series(sales, returns, window_days=HISTORY_DAYS, tz=None):
    """Return-adjusted demand: gross units sold minus units returned.

    Returned products are therefore never counted as new demand, and a day
    can never carry negative demand (a return recorded on a day with no
    sale floors at zero).
    """
    gross = build_daily_unit_series(sales, window_days, tz)
    returned = build_daily_return_series(returns, window_days, tz)

    series = defaultdict(dict)

    for product_id in set(gross) | set(returned):
        product_gross = gross.get(product_id, {})
        product_returned = returned.get(product_id, {})

        for day in set(product_gross) | set(product_returned):
            series[product_id][day] = max(
                0.0,
                product_gross.get(day, 0.0) - product_returned.get(day, 0.0)
            )

    return series


def build_stockout_days(transactions, window_days=HISTORY_DAYS, tz=None):
    """Map ``productId`` -> set of days the product was out of stock.

    Derived from the existing stock ledger: once a movement leaves a
    product at zero on hand it stays unavailable until a later movement
    raises it again. Those days are reported so recorded zero sales during
    a stockout are never interpreted as genuine zero demand.
    """
    today = _day_key(datetime.utcnow(), tz)
    cutoff = today - timedelta(days=window_days - 1)

    movements = defaultdict(list)

    for transaction in transactions or []:
        product_id = transaction.get("productId")

        if not product_id:
            continue

        when = _parse_sale_datetime(transaction.get("date"))

        if when is None:
            continue

        try:
            updated_stock = float(transaction.get("updatedStock"))
        except (TypeError, ValueError):
            continue

        if not math.isfinite(updated_stock):
            continue

        movements[product_id].append((when, updated_stock))

    stockout_days = {}

    for product_id, entries in movements.items():
        entries.sort(key=lambda entry: entry[0])

        days = set()
        zero_since = None

        for when, updated_stock in entries:
            day = _day_key(when, tz)

            if updated_stock <= 0:
                if zero_since is None:
                    zero_since = day
                continue

            if zero_since is not None and zero_since < day:
                cursor = zero_since

                while cursor < day:
                    days.add(cursor)
                    cursor += timedelta(days=1)

            zero_since = None

        # Still out of stock at the end of the ledger.
        if zero_since is not None:
            cursor = zero_since

            while cursor <= today:
                days.add(cursor)
                cursor += timedelta(days=1)

        stockout_days[product_id] = {day for day in days if day >= cutoff}

    return stockout_days


def _linear_fit_points(points):
    """Ordinary least squares of ``(x, y)`` pairs (x is the day index)."""
    count = len(points)

    if count == 0:
        return 0.0, 0.0

    if count == 1:
        return 0.0, float(points[0][1])

    mean_x = sum(x for x, _ in points) / count
    mean_y = sum(y for _, y in points) / count

    denominator = sum((x - mean_x) ** 2 for x, _ in points)

    if denominator == 0:
        return 0.0, mean_y

    slope = sum(
        (x - mean_x) * (y - mean_y)
        for x, y in points
    ) / denominator

    return slope, mean_y - slope * mean_x


def _r_squared_points(points, slope, intercept):
    """Coefficient of determination; 0.0 when there is no variance."""
    count = len(points)

    if count < 2:
        return 0.0

    mean_y = sum(y for _, y in points) / count
    total_variance = sum((y - mean_y) ** 2 for _, y in points)

    if total_variance == 0:
        return 0.0

    residual = sum(
        (y - (slope * x + intercept)) ** 2
        for x, y in points
    )

    return max(0.0, min(1.0, 1.0 - residual / total_variance))


def _linear_fit(values):
    """Ordinary least squares of ``values`` against their index."""
    return _linear_fit_points(list(enumerate(values)))


def _r_squared(values, slope, intercept):
    """Coefficient of determination; 0.0 when there is no variance."""
    return _r_squared_points(list(enumerate(values)), slope, intercept)


def _project(slope, intercept, last_index, horizon):
    """Project ``horizon`` future daily values from a linear fit."""
    return [
        max(0.0, slope * (last_index + step) + intercept)
        for step in range(1, horizon + 1)
    ]


def _trend_label(slope, daily_average):
    reference = daily_average if daily_average > 0 else 1.0
    relative = slope / reference

    if relative > 0.05:
        return "Rising demand"

    if relative < -0.05:
        return "Declining demand"

    return "Stable demand"


def build_product_forecast(
    product,
    day_series,
    today,
    stockout_days=None,
    gross_series=None,
    return_series=None
):
    """Build one product's forecast block for the UI contract."""
    stockout_days = stockout_days or set()

    days = [
        today - timedelta(days=offset)
        for offset in range(HISTORY_DAYS - 1, -1, -1)
    ]

    units = [day_series.get(day, 0.0) for day in days]

    # Days the product was out of stock are not genuine zero-demand days,
    # so they are excluded from the fit and the error metrics. When no
    # stockout information exists every day is used.
    observed_points = [
        (index, unit)
        for index, (day, unit) in enumerate(zip(days, units))
        if day not in stockout_days
    ]

    slope, intercept = _linear_fit_points(observed_points)
    r_squared = _r_squared_points(observed_points, slope, intercept)

    recent = [
        unit for index, unit in observed_points
        if index >= len(units) - 7
    ] or [unit for _, unit in observed_points] or units

    daily_average = sum(recent) / len(recent) if recent else 0.0

    residuals = [
        unit - (slope * index + intercept)
        for index, unit in observed_points
    ]

    mae = (
        sum(abs(value) for value in residuals) / len(residuals)
        if residuals else 0.0
    )

    rmse = (
        math.sqrt(sum(value ** 2 for value in residuals) / len(residuals))
        if residuals else 0.0
    )

    last_index = len(units) - 1
    projected = _project(slope, intercept, last_index, 30)

    predicted_7 = sum(projected[:7])
    predicted_15 = sum(projected[:15])
    predicted_30 = sum(projected[:30])

    current_stock = float(product.get("currentStock") or 0)
    min_stock = float(product.get("minStockLevel") or 0)

    safety_stock = max(min_stock, round(1.65 * rmse, 1))

    reorder_quantity = max(
        0,
        round(predicted_7 + safety_stock - current_stock)
    )

    # Historical actuals (fitted) followed by the projected horizon.
    history_horizon = 14
    future_horizon = 14

    historical_vs_predicted = []

    for offset, day in enumerate(days[-history_horizon:]):
        index = last_index - (history_horizon - 1 - offset)
        historical_vs_predicted.append({
            "day": day.strftime("%d %b"),
            "actual": round(units[index], 1),
            "predicted": round(max(0.0, slope * index + intercept), 1)
        })

    for step in range(1, future_horizon + 1):
        day = today + timedelta(days=step)
        predicted = projected[step - 1]
        historical_vs_predicted.append({
            "day": day.strftime("%d %b"),
            "actual": None,
            "predicted": round(predicted, 1)
        })

    daily_forecast = []

    for step in range(1, 8):
        day = today + timedelta(days=step)
        predicted = projected[step - 1]
        daily_forecast.append({
            "day": f"Day {step}",
            "date": day.strftime("%d %b"),
            "predicted": round(predicted, 1),
            "lower": round(max(0.0, predicted - rmse), 1),
            "upper": round(predicted + rmse, 1)
        })

    gross_series = gross_series or {}
    return_series = return_series or {}

    gross_units = sum(gross_series.get(day, 0.0) for day in days)
    returned_units = sum(return_series.get(day, 0.0) for day in days)

    return {
        "id": product.get("id"),
        "name": product.get("name", product.get("id", "")),
        "predicted7DayTotal": round(predicted_7),
        "predicted15DayTotal": round(predicted_15),
        "predicted30DayTotal": round(predicted_30),
        "currentDemandRate": f"{daily_average:.1f} units/day",
        "trend": _trend_label(slope, daily_average),
        "confidenceInterval": f"±{rmse:.1f} units",
        "suggestedReorderQuantity": reorder_quantity,
        "safetyStockRecommended": round(safety_stock, 1),
        "historicalVsPredicted": historical_vs_predicted,
        "dailyForecast": daily_forecast,
        "diagnostics": {
            "r2Score": round(r_squared, 2),
            "mae": round(mae, 2),
            "rmse": round(rmse, 2),
            # Net units drive the model; gross and returned units are
            # reported separately so the adjustment stays auditable.
            "totalUnitsObserved": round(sum(units)),
            "grossUnitsObserved": round(gross_units),
            "returnedUnitsObserved": round(returned_units),
            "netUnitsObserved": round(sum(units)),
            "stockoutDaysExcluded": len(
                [day for day in days if day in stockout_days]
            ),
        }
    }


def build_forecasts(products, sales, returns=None, transactions=None, now=None, tz=None):
    """Return the full forecast payload for every supplied product.

    Demand is return-adjusted (gross units sold less units returned) and
    days the product was out of stock are excluded so a stockout is never
    read as zero demand.
    """
    now = now or datetime.utcnow()
    today = _day_key(now, tz)

    gross_series = build_daily_unit_series(sales, tz=tz)
    return_series = build_daily_return_series(returns, tz=tz)
    day_series = build_net_daily_series(sales, returns, tz=tz)
    stockout_days = build_stockout_days(transactions, tz=tz)

    products_forecast = {}

    for product in products:
        product_id = product.get("id")

        if not product_id:
            continue

        products_forecast[product_id] = build_product_forecast(
            product,
            day_series.get(product_id, {}),
            today,
            stockout_days=stockout_days.get(product_id, set()),
            gross_series=gross_series.get(product_id, {}),
            return_series=return_series.get(product_id, {})
        )

    evaluated = list(products_forecast.values())

    def _average(field):
        values = [
            entry["diagnostics"][field]
            for entry in evaluated
        ]
        return round(sum(values) / len(values), 2) if values else 0.0

    return {
        "productsForecast": products_forecast,
        "modelMetadata": {
            "modelName": (
                "Linear Trend Projection (OLS) + 7-Day Rolling Mean"
            ),
            "r2Score": _average("r2Score"),
            "mae": _average("mae"),
            "rmse": _average("rmse"),
            "lastTrained": now.strftime("%Y-%m-%d %H:%M"),
            "historyDays": HISTORY_DAYS,
            "returnAdjusted": True
        }
    }


# ---------------------------------------------------------------------------
# Refund-adjusted sales summary
#
# The single source of truth for "how much did we actually sell" across the
# Dashboard and the Sales Analytics page. Every period uses the same rule:
#
#     Net Sales = Gross Sales - Completed Refunds
#
# Gross Sales is what the invoices recorded. A refund only reduces revenue
# once it has actually been completed (``refundStatus == "Refunded"``) and it
# is counted in the period of its completion date (``refundCompletedAt``),
# never the invoice or return-request date. Wastage Loss is reported
# separately: it is an inventory-cost expense, not a revenue deduction, so it
# is never subtracted from Net Sales here.
# ---------------------------------------------------------------------------

# The reporting periods offered to the UI. "yesterday" exists only so the
# Today figure can be compared against a like-for-like refined yesterday.
SALES_PERIODS = ("yesterday", "today", "weekly", "monthly", "yearly")

# Trend breakdown lengths used by the Dashboard / Analytics charts.
DAILY_TREND_DAYS = 7
MONTHLY_TREND_MONTHS = 6
YEARLY_TREND_YEARS = 5


def _parse_financial_date(value):
    """Parse a sale stamp (``YYYY-MM-DD HH:MM``) or a date (``YYYY-MM-DD``)."""
    if isinstance(value, datetime):
        return value

    if not value:
        return None

    text = str(value)

    for date_format in (SALE_DATE_FORMAT, "%Y-%m-%d"):
        try:
            return datetime.strptime(text, date_format)
        except (ValueError, TypeError):
            continue

    return None


def _month_floor(anchor, month_offset):
    """First day of the month ``month_offset`` months from ``anchor``."""
    index = anchor.month - 1 + month_offset

    return anchor.replace(
        year=anchor.year + index // 12, month=index % 12 + 1, day=1
    )


def _period_windows(now, tz=None, week_start=DEFAULT_WEEK_START):
    """Half-open ``[start, end)`` bounds for every reporting period.

    When a user timezone is supplied the day, month and year boundaries are
    the user's *local* calendar boundaries, each converted to the matching
    UTC instant so they compare correctly against the UTC-stored timestamps.

    The weekly period is the business's *calendar* week: it begins on the
    configured week-start day (Monday by default, Sunday for a Sunday-start
    business, etc.) and runs to the end of the current local day. This
    replaces the old rolling "trailing 7 days" window so weekly figures line
    up with the business's own calendar.

    Period starts are derived from the local calendar and then converted —
    never by editing the ``day`` / ``month`` fields of the UTC-represented
    instant, which would land on the wrong day (and, for months and years,
    the wrong period) whenever the user's local midnight falls on the
    previous UTC day, as it does for Asia/Kolkata.
    """
    local_day = _local_day_start(now, tz)

    day = _local_to_utc_instant(local_day, tz)
    tomorrow = _local_to_utc_instant(local_day + timedelta(days=1), tz)
    yesterday = _local_to_utc_instant(local_day - timedelta(days=1), tz)
    week_local_start = start_of_week(local_day, week_start)
    week_start_utc = _local_to_utc_instant(week_local_start, tz)
    month_start = _local_to_utc_instant(local_day.replace(day=1), tz)
    year_start = _local_to_utc_instant(local_day.replace(month=1, day=1), tz)

    return {
        "yesterday": (yesterday, day),
        "today": (day, tomorrow),
        "weekly": (week_start_utc, tomorrow),
        "monthly": (month_start, tomorrow),
        "yearly": (year_start, tomorrow),
    }


def _sum_in_window(records, date_field, amount_field, start, end):
    """Sum ``amount_field`` for records whose ``date_field`` is in the window."""
    total = 0.0

    for record in records or []:
        when = _parse_financial_date(record.get(date_field))

        if when is None or when < start or when >= end:
            continue

        try:
            total += float(record.get(amount_field) or 0)
        except (TypeError, ValueError):
            continue

    return total


def _completed_refunds(returns):
    """Only successfully completed refunds ever reduce revenue."""
    return [
        record for record in returns or []
        if record.get("refundStatus") == "Refunded"
        and record.get("refundCompletedAt") is not None
    ]


def _window_totals(sales, returns, wastage_records, start, end):
    gross = _sum_in_window(sales, "date", "total", start, end)
    refunds = _sum_in_window(
        _completed_refunds(returns), "refundCompletedAt", "refundAmount", start, end
    )
    wastage_loss = _sum_in_window(wastage_records, "date", "costLost", start, end)

    return {
        "grossSales": round(gross, 2),
        "completedRefunds": round(refunds, 2),
        "netSales": round(gross - refunds, 2),
        "wastageLoss": round(wastage_loss, 2),
    }


def build_sales_summary(
    sales, returns, wastage_records=None, now=None, tz=None,
    week_start=DEFAULT_WEEK_START
):
    """Refund-adjusted sales for every reporting period plus chart trends.

    Returns a ``periods`` block (Today / Weekly / Monthly / Yearly, with the
    prior day for comparison) and ``daily`` / ``monthly`` / ``yearly`` trend
    series so the Dashboard and Sales Analytics charts use exactly the same
    figures as the period cards.

    ``tz`` is the user's IANA timezone; when supplied every period and trend
    boundary is computed on the user's local calendar (day, month and year)
    and converted to the matching UTC instant, so the figures reflect the
    user's timezone rather than the server's.

    ``week_start`` (Monday==0 .. Sunday==6) is the business's configured
    week-start day and only affects the weekly period, which is the business's
    calendar week rather than a rolling 7-day window.
    """
    now = now or datetime.utcnow()

    windows = _period_windows(now, tz, week_start)

    periods = {
        period: _window_totals(
            sales, returns, wastage_records, windows[period][0], windows[period][1]
        )
        for period in SALES_PERIODS
    }

    local_day = _local_day_start(now, tz)

    daily = []

    for offset in range(DAILY_TREND_DAYS - 1, -1, -1):
        bucket = local_day - timedelta(days=offset)
        start = _local_to_utc_instant(bucket, tz)
        end = _local_to_utc_instant(bucket + timedelta(days=1), tz)

        daily.append({
            "date": bucket.strftime("%Y-%m-%d"),
            **_window_totals(sales, returns, wastage_records, start, end),
        })

    monthly = []

    base_month = local_day.replace(day=1)

    for offset in range(MONTHLY_TREND_MONTHS - 1, -1, -1):
        start_local = _month_floor(base_month, -offset)
        end_local = _month_floor(base_month, 1 - offset)
        start = _local_to_utc_instant(start_local, tz)
        end = _local_to_utc_instant(end_local, tz)

        monthly.append({
            "month": start_local.strftime("%Y-%m"),
            **_window_totals(sales, returns, wastage_records, start, end),
        })

    yearly = []

    base_year = local_day.replace(month=1, day=1)

    for offset in range(YEARLY_TREND_YEARS - 1, -1, -1):
        start_local = base_year.replace(year=base_year.year - offset)
        end_local = start_local.replace(year=start_local.year + 1)
        start = _local_to_utc_instant(start_local, tz)
        end = _local_to_utc_instant(end_local, tz)

        yearly.append({
            "year": start_local.year,
            **_window_totals(sales, returns, wastage_records, start, end),
        })

    return {
        "periods": periods,
        "daily": daily,
        "monthly": monthly,
        "yearly": yearly,
    }


def _anomaly_confidence(z_score):
    return min(0.99, 0.5 + abs(z_score) / 4)


def build_anomalies(products, sales, returns=None, transactions=None, now=None, tz=None):
    """Detect z-score demand outliers per product from recorded sales.

    Demand is return-adjusted, and days the product was out of stock are
    left out of the baseline so an unavailable product's zero sales are
    never reported as a demand drop.
    """
    now = now or datetime.utcnow()
    today = _day_key(now, tz)

    day_series = build_net_daily_series(sales, returns, tz=tz)
    stockout_days = build_stockout_days(transactions, tz=tz)

    product_names = {
        product.get("id"): product.get("name", product.get("id", ""))
        for product in products
        if product.get("id")
    }

    anomalies = []

    for product_id, series in day_series.items():
        days = [
            today - timedelta(days=offset)
            for offset in range(HISTORY_DAYS - 1, -1, -1)
        ]

        excluded = stockout_days.get(product_id, set())

        samples = [
            (day, series.get(day, 0.0))
            for day in days
            if day not in excluded
        ]

        units = [value for _, value in samples]

        if len([value for value in units if value > 0]) < MIN_DAYS_FOR_TREND:
            continue

        mean = sum(units) / len(units)

        variance = sum((value - mean) ** 2 for value in units) / len(units)
        std_dev = math.sqrt(variance)

        if std_dev == 0:
            continue

        for day, value in samples:
            z_score = (value - mean) / std_dev

            if abs(z_score) < ANOMALY_Z_THRESHOLD:
                continue

            is_spike = z_score > 0

            day_label = day.strftime("%d %b %Y")

            anomalies.append({
                "id": f"AN-{product_id}-{day.strftime('%Y%m%d')}",
                "productId": product_id,
                "productName": product_names.get(product_id, product_id),
                "detectedType": (
                    "Demand Spike" if is_spike else "Demand Drop"
                ),
                "impact": (
                    f"{value:.0f} units vs {mean:.1f} daily average"
                ),
                # Explicit observed vs baseline values so the UI can show what
                # actually happened against the product's normal level.
                "observedValue": f"{value:.0f} units",
                "baselineValue": f"{mean:.1f} units/day",
                # Raw numbers for the comparison chart (no display formatting).
                "observedUnits": round(value, 1),
                "baselineUnits": round(mean, 1),
                # Plain-language wording for shop owners: no statistical
                # jargon. The possible reasons are phrased as suggestions, not
                # confirmed causes, because the sales data alone cannot prove
                # what drove the change.
                "explanation": (
                    f"Sold {value:.0f} units on {day_label}, which is much "
                    f"higher than this product's usual {mean:.1f} units a "
                    "day. It may be worth checking whether a promotion, "
                    "seasonal demand or a bulk order is behind the jump."
                    if is_spike else
                    f"Only {value:.0f} units sold on {day_label}, which is "
                    f"much lower than this product's usual {mean:.1f} units a "
                    "day. It may be worth checking its price, stock "
                    "availability or whether customer demand has changed."
                ),
                "suspectedCause": (
                    "Possible bulk purchase, promotion or seasonal demand"
                    if is_spike else
                    "Possible stockout, reduced footfall or recording gap"
                ),
                "date": day_label,
                "confidence": f"{_anomaly_confidence(z_score):.0%}",
                "status": "Pending",
                "_sortKey": day
            })

    anomalies.sort(key=lambda entry: entry["_sortKey"], reverse=True)

    for entry in anomalies:
        entry.pop("_sortKey", None)

    return anomalies[:MAX_ANOMALIES]
