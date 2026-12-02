"""Stockify AI - application-wide timezone audit tests (database-free).

These tests pin the shared helpers that make date/time handling correct
across every module: ``local_date`` (day-only business fields), the
user-scoped timezone resolution (``timezone_name`` / ``resolve_timezone``)
and ``local_day_start_utc``. A short analytics regression is included so a
future change cannot silently reintroduce a UTC/local boundary bug.

Everything here is deterministic — no machine clock and no database — so it
can be run anywhere:

    .venv/Scripts/python.exe tests/test_timezone_audit.py

Covers:
- Asia/Kolkata (India) local day vs the stored UTC instant
- 11:59 PM / 12:00 AM local-day boundaries
- December -> January month rollover and leap-year boundaries
- different business timezones (Asia/Kolkata, UTC, America/New_York)
- date-only values that must never shift a day
- missing / invalid timezone fallback
- multi-tenant isolation (one user's zone never leaks into another's)
- an analytics financial-boundary regression
- AI forecasting demand / stockout / anomaly day-grouping uses the local calendar
"""

import sys
import traceback
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.timeutils import (
    DEFAULT_TIMEZONE,
    local_date,
    local_day_start_utc,
    normalize_timezone,
    resolve_timezone,
    timezone_name,
)
from app.analytics import (
    build_anomalies,
    build_daily_unit_series,
    build_forecasts,
    build_sales_summary,
    build_stockout_days,
)


IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")
NY = ZoneInfo("America/New_York")


class Checker:
    def __init__(self):
        self.passed = 0
        self.failed = 0

    def check(self, label, condition):
        if condition:
            self.passed += 1
            print(f"  PASS  {label}")
        else:
            self.failed += 1
            print(f"  FAIL  {label}")


checks = Checker()


def sale(date_text, total):
    return {"date": date_text, "total": total}


# ---------------------------------------------------------------------------
# local_date — day-only fields must reflect the business's local calendar
# ---------------------------------------------------------------------------
def test_local_date_india():
    print("\nlocal_date - Asia/Kolkata (India)")

    # 2026-11-30 21:34 UTC == 2026-12-01 03:04 IST (the canonical example)
    checks.check(
        "21:34 UTC is the NEXT local day in IST (2026-12-01)",
        local_date(datetime(2026, 11, 30, 21, 34), IST) == date(2026, 12, 1)
    )

    # The same instant, expressed directly in IST, is the same local day
    checks.check(
        "the same moment via 03:04 IST is 2026-12-01",
        local_date(datetime(2026, 12, 1, 3, 4, tzinfo=IST), IST) == date(2026, 12, 1)
    )

    # 11:59 PM IST belongs to the day that is ending
    # 2026-12-01 23:59 IST == 2026-12-01 18:29 UTC
    checks.check(
        "23:59 IST (18:29 UTC) still belongs to 2026-12-01",
        local_date(datetime(2026, 12, 1, 18, 29), IST) == date(2026, 12, 1)
    )

    # 12:00 AM IST belongs to the new day
    # 2026-12-02 00:00 IST == 2026-12-01 18:30 UTC
    checks.check(
        "00:00 IST (18:30 UTC) belongs to the new day 2026-12-02",
        local_date(datetime(2026, 12, 1, 18, 30), IST) == date(2026, 12, 2)
    )

    checks.check(
        "one minute before local midnight is still the previous day",
        local_date(datetime(2026, 12, 1, 18, 29), IST) == date(2026, 12, 1)
    )


def test_local_date_other_zones():
    print("\nlocal_date - other business timezones")

    checks.check(
        "UTC instant maps to its own UTC date",
        local_date(datetime(2026, 12, 1, 10, 0), UTC) == date(2026, 12, 1)
    )

    # 2026-12-01 04:00 UTC == 2026-11-30 23:00 EST -> previous local day
    checks.check(
        "04:00 UTC is the PREVIOUS local day in America/New_York",
        local_date(datetime(2026, 12, 1, 4, 0), NY) == date(2026, 11, 30)
    )

    # Same instant read through UTC stays on the UTC day
    checks.check(
        "the same instant read through UTC is 2026-12-01",
        local_date(datetime(2026, 12, 1, 4, 0), UTC) == date(2026, 12, 1)
    )


def test_local_date_rollovers():
    print("\nlocal_date - rollovers and leap years")

    # 2026-12-31 20:00 UTC == 2027-01-01 01:30 IST -> new year locally
    checks.check(
        "31 Dec 20:00 UTC rolls into 2027-01-01 in IST",
        local_date(datetime(2026, 12, 31, 20, 0), IST) == date(2027, 1, 1)
    )

    # 2028 is a leap year: 2028-02-28 20:00 UTC == 2028-02-29 01:30 IST
    checks.check(
        "28 Feb 20:00 UTC rolls into leap day 2028-02-29 in IST",
        local_date(datetime(2028, 2, 28, 20, 0), IST) == date(2028, 2, 29)
    )

    # Non-leap 2027: 2027-02-28 20:00 UTC == 2027-03-01 01:30 IST
    checks.check(
        "28 Feb 20:00 UTC rolls into 2027-03-01 in IST (non-leap)",
        local_date(datetime(2027, 2, 28, 20, 0), IST) == date(2027, 3, 1)
    )


def test_local_date_naive_and_aware():
    print("\nlocal_date - naive vs aware input")

    checks.check(
        "a naive UTC datetime is interpreted as UTC",
        local_date(datetime(2026, 12, 1, 18, 30), IST) == date(2026, 12, 2)
    )
    checks.check(
        "an aware UTC datetime gives the same answer",
        local_date(datetime(2026, 12, 1, 18, 30, tzinfo=timezone.utc), IST)
        == date(2026, 12, 2)
    )


# ---------------------------------------------------------------------------
# local_day_start_utc — the financial day boundary still works
# ---------------------------------------------------------------------------
def test_local_day_start_utc():
    print("\nlocal_day_start_utc")

    # IST midnight 2026-12-01 00:00 == 2026-11-30 18:30 UTC (naive)
    checks.check(
        "IST midnight converts to the previous UTC evening",
        local_day_start_utc(datetime(2026, 12, 1, 3, 4), IST)
        == datetime(2026, 11, 30, 18, 30)
    )
    checks.check(
        "UTC midnight is unchanged",
        local_day_start_utc(datetime(2026, 12, 1, 3, 4), UTC)
        == datetime(2026, 12, 1, 0, 0)
    )


# ---------------------------------------------------------------------------
# timezone resolution — India resolves to Asia/Kolkata, missing is safe
# ---------------------------------------------------------------------------
def test_timezone_resolution():
    print("\ntimezone resolution and fallbacks")

    checks.check(
        "stored Asia/Kolkata is used as-is",
        timezone_name({"timezone": "Asia/Kolkata"}) == "Asia/Kolkata"
    )
    checks.check(
        "a stored valid zone wins over the country default",
        timezone_name({"timezone": "America/New_York", "countryCode": "IN"})
        == "America/New_York"
    )
    checks.check(
        "missing timezone + India country falls back to Asia/Kolkata",
        timezone_name({"countryCode": "IN"}) == "Asia/Kolkata"
    )
    checks.check(
        "missing timezone and country is handled safely (defaults to UTC, "
        "never the server zone)",
        timezone_name({}) == DEFAULT_TIMEZONE
    )
    checks.check(
        "an invalid stored timezone falls back to the country default",
        timezone_name({"timezone": "Not/AZone", "countryCode": "IN"})
        == "Asia/Kolkata"
    )
    checks.check(
        "an invalid stored timezone with no country defaults to UTC",
        timezone_name({"timezone": "Not/AZone"}) == DEFAULT_TIMEZONE
    )
    checks.check(
        "a missing user resolves safely",
        timezone_name(None) == DEFAULT_TIMEZONE
    )

    # The business timezone is authoritative: it must beat both a stale
    # per-user value and the country default, so every member of a business
    # resolves to the same zone regardless of the device they log in from.
    checks.check(
        "the business timezone wins over a conflicting per-user value",
        timezone_name({
            "businessTimezone": "Asia/Kolkata",
            "timezone": "America/New_York",
            "countryCode": "US",
        }) == "Asia/Kolkata"
    )
    checks.check(
        "an unset business timezone falls back to the per-user value",
        timezone_name({
            "businessTimezone": None,
            "timezone": "Europe/London",
        }) == "Europe/London"
    )

    checks.check(
        "resolve_timezone returns the India ZoneInfo",
        resolve_timezone({"timezone": "Asia/Kolkata"}) == IST
    )
    checks.check(
        "resolve_timezone returns India for an Indian country code",
        resolve_timezone({"countryCode": "IN"}) == IST
    )
    checks.check(
        "resolve_timezone falls back to UTC (never the server zone)",
        # ``ZoneInfo("UTC")`` and ``timezone.utc`` are different classes, so
        # compare the effective offset/name rather than object identity.
        resolve_timezone({}).utcoffset(None).total_seconds() == 0
        and str(resolve_timezone({})) == "UTC"
    )
    checks.check(
        "normalize_timezone rejects an invalid zone",
        normalize_timezone("Not/AZone") is None
    )


def test_multi_tenant_isolation():
    print("\nmulti-tenant timezone isolation")

    india = {"timezone": "Asia/Kolkata"}
    new_york = {"timezone": "America/New_York"}

    # The same UTC instant lands on different local days for different
    # businesses, and one tenant's zone never leaks into another's.
    moment = datetime(2026, 12, 1, 4, 0)

    checks.check(
        "India business sees 2026-12-01 for 04:00 UTC",
        local_date(moment, resolve_timezone(india)) == date(2026, 12, 1)
    )
    checks.check(
        "New York business sees 2026-11-30 for the same instant",
        local_date(moment, resolve_timezone(new_york)) == date(2026, 11, 30)
    )


# ---------------------------------------------------------------------------
# Analytics regression — the preserved financial boundary fix
# ---------------------------------------------------------------------------
def test_analytics_regression():
    print("\nanalytics regression (preserved fix)")

    now = datetime(2026, 12, 1, 3, 4)  # 03:04 IST, still 2026-11-30 UTC

    sales = [
        sale("2026-11-30 21:34", 500.0),   # 03:04 IST on 2026-12-01
        sale("2026-12-01 10:00", 200.0),   # daytime 2026-12-01 IST (15:30 local)
    ]

    summary = build_sales_summary(sales, [], [], now=now, tz=IST)

    checks.check(
        "the 21:34 UTC sale is counted in the IST monthly total",
        summary["periods"]["monthly"]["grossSales"] == 700.0
    )
    checks.check(
        "the daily trend places the sale on 2026-12-01",
        summary["daily"][-1]["date"] == "2026-12-01"
        and summary["daily"][-1]["grossSales"] == 700.0
    )
    checks.check(
        # The UTC user must NOT see the 21:34 UTC sale in December — it is a
        # November sale on the UTC calendar. This is exactly the difference the
        # fix exists to produce, so the two timezones deliberately disagree.
        "a UTC user keeps the 21:34 UTC sale out of December (200 only)",
        build_sales_summary(sales, [], [], now=now, tz=UTC)
        ["periods"]["monthly"]["grossSales"] == 200.0
    )


def _local_stamp_today(now_utc, tz, hour, minute):
    """Return ``(naive-UTC stamp, local date)`` for ``hour:minute`` local today.

    For Asia/Kolkata 03:04 local today is 21:34 UTC the *previous* calendar
    day, which is exactly the case that used to be bucketed on the wrong day.
    """
    local_today = local_date(now_utc, tz)

    local_wall = datetime.combine(local_today, time(hour, minute))
    utc_wall = (
        local_wall.replace(tzinfo=tz)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )

    return utc_wall.strftime("%Y-%m-%d %H:%M"), local_today


# ---------------------------------------------------------------------------
# AI Forecasting — historical demand grouping uses the business calendar
# ---------------------------------------------------------------------------
def test_forecast_grouping_timezone():
    print("\nAI forecasting - daily demand grouping")

    now_utc = datetime.utcnow()
    stamp, ist_today = _local_stamp_today(now_utc, IST, 3, 4)

    sale = {
        "date": stamp,
        "total": 100.0,
        "items": [{"productId": "P1", "quantity": 5}],
    }

    ist_series = build_daily_unit_series([sale], tz=IST)
    checks.check(
        "gross demand is bucketed on the IST local day",
        ist_series["P1"].get(ist_today) == 5.0
    )

    utc_series = build_daily_unit_series([sale], tz=UTC)
    checks.check(
        "the same sale sits on the previous UTC day for a UTC business",
        utc_series["P1"].get(ist_today - timedelta(days=1)) == 5.0
        and utc_series["P1"].get(ist_today) is None
    )

    product = {"id": "P1", "name": "P1", "currentStock": 100, "minStockLevel": 5}

    forecast = build_forecasts([product], [sale], [], [], now=now_utc, tz=IST)
    history = forecast["productsForecast"]["P1"]["historicalVsPredicted"]

    # The last historical point is the local "today" bucket.
    checks.check(
        "the forecast's latest historical actual is today's local demand (5)",
        history[13]["actual"] == 5.0
    )


# ---------------------------------------------------------------------------
# AI Forecasting — stockout days use the business calendar
# ---------------------------------------------------------------------------
def test_stockout_grouping_timezone():
    print("\nAI forecasting - stockout day grouping")

    now_utc = datetime.utcnow()
    stamp, ist_today = _local_stamp_today(now_utc, IST, 3, 4)

    transactions = [{"productId": "P1", "date": stamp, "updatedStock": 0}]

    ist_stockouts = build_stockout_days(transactions, tz=IST)
    checks.check(
        "a local-midnight stockout starts on the IST day",
        min(ist_stockouts["P1"]) == ist_today
    )

    utc_stockouts = build_stockout_days(transactions, tz=UTC)
    checks.check(
        "the same stockout starts on the previous UTC day for a UTC business",
        min(utc_stockouts["P1"]) == ist_today - timedelta(days=1)
    )


# ---------------------------------------------------------------------------
# AI Forecasting — anomaly dates use the business calendar
# ---------------------------------------------------------------------------
def test_anomaly_grouping_timezone():
    print("\nAI forecasting - anomaly date grouping")

    now_utc = datetime.utcnow()
    stamp, ist_today = _local_stamp_today(now_utc, IST, 3, 4)

    baseline = []

    for offset in range(1, 11):
        day = ist_today - timedelta(days=offset)
        noon_local = datetime.combine(day, time(12, 0)).replace(tzinfo=IST)
        noon_utc = (
            noon_local.astimezone(timezone.utc).replace(tzinfo=None)
        )

        baseline.append({
            "date": noon_utc.strftime("%Y-%m-%d %H:%M"),
            "total": 10.0,
            "items": [{"productId": "P1", "quantity": 1}],
        })

    spike = {
        "date": stamp,
        "total": 500.0,
        "items": [{"productId": "P1", "quantity": 50}],
    }

    product = {"id": "P1", "name": "P1", "currentStock": 100, "minStockLevel": 5}

    anomalies = build_anomalies(
        [product], baseline + [spike], [], [], now=now_utc, tz=IST
    )

    spike_day = ist_today.strftime("%d %b %Y")

    checks.check(
        "the demand spike is dated on the IST local day",
        any(
            entry["detectedType"] == "Demand Spike"
            and entry["date"] == spike_day
            for entry in anomalies
        )
    )


def run_suite():
    test_local_date_india()
    test_local_date_other_zones()
    test_local_date_rollovers()
    test_local_date_naive_and_aware()
    test_local_day_start_utc()
    test_timezone_resolution()
    test_multi_tenant_isolation()
    test_analytics_regression()
    test_forecast_grouping_timezone()
    test_stockout_grouping_timezone()
    test_anomaly_grouping_timezone()


def main():
    print("Running Stockify AI application-wide timezone audit tests")

    try:
        run_suite()
    except Exception:
        traceback.print_exc()
        return 1

    print(f"\n{checks.passed} passed, {checks.failed} failed")

    return 0 if checks.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
