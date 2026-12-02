"""Stockify AI - analytics financial timezone boundary tests.

Focused, database-free tests for the refund-adjusted sales summary's
UTC/local date boundaries. ``build_sales_summary`` is exercised directly
with an explicit ``now`` and IANA timezone, so every assertion is
deterministic and does not depend on the machine clock.

Run directly:

    .venv/Scripts/python.exe tests/test_analytics_timezone.py

Covers:
- Asia/Kolkata local midnight -> UTC conversion
- a 2026-11-30 21:34 UTC sale counted in December 2026 for an IST user
- a sale just before local midnight staying in the previous local day/month
- Today / Yesterday / Weekly / Monthly / Yearly totals on the local calendar
- monthly and yearly chart totals matching the reporting periods
- UTC behaviour unchanged
- December -> January and leap-year boundaries
- refund completion dates following the same rules as sales dates
"""

import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.analytics import build_sales_summary, _period_windows


IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")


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


def refund(completed_at, amount, status="Refunded"):
    return {
        "refundStatus": status,
        "refundCompletedAt": completed_at,
        "refundAmount": amount,
    }


def gross(summary, period):
    return summary["periods"][period]["grossSales"]


def refunds(summary, period):
    return summary["periods"][period]["completedRefunds"]


def net(summary, period):
    return summary["periods"][period]["netSales"]


def close(left, right):
    return abs(left - right) < 1e-6


def run_suite():
    # ------------------------------------------------------------
    # Asia/Kolkata local midnight conversion
    # ------------------------------------------------------------
    now = datetime(2026, 12, 1, 12, 0)  # naive UTC
    windows = _period_windows(now, IST)

    checks.check(
        "IST local midnight (Dec 1) is 2026-11-30 18:30 UTC",
        windows["today"][0] == datetime(2026, 11, 30, 18, 30)
        and windows["today"][1] == datetime(2026, 12, 1, 18, 30)
    )
    checks.check(
        "IST monthly window starts at the local Dec 1 midnight in UTC",
        windows["monthly"][0] == datetime(2026, 11, 30, 18, 30)
    )
    checks.check(
        "IST yearly window starts at the local Jan 1 midnight in UTC",
        windows["yearly"][0] == datetime(2025, 12, 31, 18, 30)
    )
    checks.check(
        "IST yesterday window is the previous local day in UTC",
        windows["yesterday"] == (
            datetime(2026, 11, 29, 18, 30),
            datetime(2026, 11, 30, 18, 30),
        )
    )
    checks.check(
        "IST weekly window starts at the local Monday (calendar week) in UTC",
        windows["weekly"][0] == datetime(2026, 11, 29, 18, 30)
    )

    # ------------------------------------------------------------
    # A UTC-stored sale just after local midnight lands in the local month
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [sale("2026-11-30 21:34", 100)],  # 2026-12-01 03:04 IST
        [],
        [],
        now=datetime(2026, 12, 15, 12, 0),
        tz=IST,
    )

    checks.check(
        "2026-11-30 21:34 UTC (2026-12-01 IST) is counted in December",
        close(gross(summary, "monthly"), 100.0)
        and close(gross(summary, "yearly"), 100.0)
    )
    checks.check(
        "the same sale is not counted in today or yesterday",
        close(gross(summary, "today"), 0.0)
        and close(gross(summary, "yesterday"), 0.0)
        and close(gross(summary, "weekly"), 0.0)
    )
    december_bucket = next(
        entry for entry in summary["monthly"] if entry["month"] == "2026-12"
    )
    checks.check(
        "the December chart bucket labels and counts that sale",
        close(december_bucket["grossSales"], 100.0)
    )

    # ------------------------------------------------------------
    # A sale just before local midnight stays in the previous local day
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [sale("2026-11-30 18:29", 50)],  # 2026-11-30 23:59 IST
        [],
        [],
        now=datetime(2026, 12, 15, 12, 0),
        tz=IST,
    )

    checks.check(
        "a sale just before local midnight stays in the previous month",
        close(gross(summary, "monthly"), 0.0)
        and close(gross(summary, "yearly"), 50.0)
    )

    summary = build_sales_summary(
        [sale("2026-11-30 18:29", 50), sale("2026-11-30 18:30", 70)],
        [],
        [],
        now=datetime(2026, 12, 1, 3, 0),  # 2026-12-01 08:30 IST
        tz=IST,
    )
    daily = {entry["date"]: entry for entry in summary["daily"]}

    checks.check(
        "the pre-midnight sale belongs to the 2026-11-30 local day",
        close(daily["2026-11-30"]["grossSales"], 50.0)
    )
    checks.check(
        "the local-midnight sale belongs to the 2026-12-01 local day "
        "(half-open start)",
        close(daily["2026-12-01"]["grossSales"], 70.0)
        and daily["2026-11-30"]["date"] == "2026-11-30"
        and daily["2026-12-01"]["date"] == "2026-12-01"
    )

    # ------------------------------------------------------------
    # Today / Yesterday / Weekly / Monthly / Yearly on the local calendar
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [
            sale("2026-12-09 18:29", 300),  # 2026-12-09 23:59 IST -> yesterday
            sale("2026-12-09 18:30", 400),  # 2026-12-10 00:00 IST -> today
            sale("2026-12-10 05:00", 200),  # 2026-12-10 10:30 IST -> today
        ],
        [],
        [],
        now=datetime(2026, 12, 10, 12, 0),
        tz=IST,
    )

    checks.check(
        "yesterday total uses the previous local day (300)",
        close(gross(summary, "yesterday"), 300.0)
    )
    checks.check(
        "today total includes the local-midnight boundary (600)",
        close(gross(summary, "today"), 600.0)
    )
    checks.check(
        "weekly total covers the business's calendar week (900)",
        close(gross(summary, "weekly"), 900.0)
    )
    checks.check(
        "monthly total covers the local month to date (900)",
        close(gross(summary, "monthly"), 900.0)
    )
    checks.check(
        "yearly total covers the local year to date (900)",
        close(gross(summary, "yearly"), 900.0)
    )
    checks.check(
        "no sale is double-counted across the day boundary",
        close(
            gross(summary, "today") + gross(summary, "yesterday"),
            900.0
        )
    )

    # ------------------------------------------------------------
    # Monthly / yearly chart totals match the reporting periods
    # ------------------------------------------------------------
    checks.check(
        "the last monthly bucket matches the monthly period",
        summary["monthly"][-1]["month"] == "2026-12"
        and close(
            summary["monthly"][-1]["grossSales"], gross(summary, "monthly")
        )
        and close(
            summary["monthly"][-1]["netSales"], net(summary, "monthly")
        )
    )
    checks.check(
        "the last yearly bucket matches the yearly period",
        summary["yearly"][-1]["year"] == 2026
        and close(
            summary["yearly"][-1]["grossSales"], gross(summary, "yearly")
        )
        and close(
            summary["yearly"][-1]["netSales"], net(summary, "yearly")
        )
    )

    # ------------------------------------------------------------
    # UTC behaviour is unchanged
    # ------------------------------------------------------------
    utc_sales = [
        sale("2026-11-30 23:59", 100),  # last minute of November UTC
        sale("2026-12-01 00:00", 200),  # first minute of December UTC
    ]

    for label, tz in (("ZoneInfo('UTC')", UTC), ("timezone.utc", timezone.utc)):
        summary = build_sales_summary(
            utc_sales, [], [], now=datetime(2026, 12, 1, 12, 0), tz=tz
        )

        checks.check(
            f"UTC ({label}): only the December sale is in the month",
            close(gross(summary, "monthly"), 200.0)
        )
        checks.check(
            f"UTC ({label}): both sales are in the year",
            close(gross(summary, "yearly"), 300.0)
        )
        checks.check(
            f"UTC ({label}): today is the December sale",
            close(gross(summary, "today"), 200.0)
        )
        checks.check(
            f"UTC ({label}): daily bucket uses the UTC date",
            summary["daily"][-1]["date"] == "2026-12-01"
            and close(summary["daily"][-1]["grossSales"], 200.0)
        )

    utc_tz_summary = build_sales_summary(
        utc_sales, [], [], now=datetime(2026, 12, 1, 12, 0), tz=UTC
    )
    no_tz_summary = build_sales_summary(
        utc_sales, [], [], now=datetime(2026, 12, 1, 12, 0), tz=None
    )

    checks.check(
        "UTC timezone and no timezone produce identical periods",
        utc_tz_summary["periods"] == no_tz_summary["periods"]
    )

    # ------------------------------------------------------------
    # December -> January rollover
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [
            sale("2026-12-31 18:29", 111),  # 2026-12-31 23:59 IST
            sale("2026-12-31 18:30", 222),  # 2027-01-01 00:00 IST
        ],
        [],
        [],
        now=datetime(2027, 1, 15, 12, 0),
        tz=IST,
    )

    checks.check(
        "monthly window rolls over into January local time (222)",
        close(gross(summary, "monthly"), 222.0)
    )
    checks.check(
        "yearly window rolls over into local 2027 (222)",
        close(gross(summary, "yearly"), 222.0)
    )
    checks.check(
        "the last yearly bucket is local 2027 and excludes the Dec 2026 sale",
        summary["yearly"][-1]["year"] == 2027
        and close(summary["yearly"][-1]["grossSales"], 222.0)
        and summary["monthly"][-1]["month"] == "2027-01"
    )

    # ------------------------------------------------------------
    # Leap-year (2024-02-29) boundary
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [
            sale("2024-02-01 00:00", 5),  # 2024-02-01 05:30 IST
            sale("2024-02-29 18:29", 10),  # 2024-02-29 23:59 IST
            sale("2024-02-29 18:30", 20),  # 2024-03-01 00:00 IST
        ],
        [],
        [],
        now=datetime(2024, 2, 29, 12, 0),
        tz=IST,
    )

    checks.check(
        "leap day stays inside the February local month (15)",
        close(gross(summary, "monthly"), 15.0)
        and summary["monthly"][-1]["month"] == "2024-02"
    )
    checks.check(
        "the yearly period to date ends at the current local day (15)",
        close(gross(summary, "yearly"), 15.0)
    )
    checks.check(
        "the full 2024 yearly trend bucket spans the leap year (35)",
        summary["yearly"][-1]["year"] == 2024
        and close(summary["yearly"][-1]["grossSales"], 35.0)
    )
    checks.check(
        "the leap-day total is correct for today (10)",
        close(gross(summary, "today"), 10.0)
    )

    # ------------------------------------------------------------
    # Refund completion dates follow the same timezone rules as sales
    # ------------------------------------------------------------
    summary = build_sales_summary(
        [sale("2026-12-15 05:00", 1000)],  # 2026-12-15 10:30 IST -> today
        [
            refund(
                datetime(2026, 11, 30, 21, 34), 150
            ),  # 2026-12-01 03:04 IST -> December, not today
            refund(
                "2026-12-15 06:00", 50
            ),  # string stamp -> 2026-12-15 11:30 IST -> today
            refund(
                datetime(2026, 11, 30, 18, 29), 999
            ),  # 2026-11-30 23:59 IST -> November, not December
            refund(
                datetime(2026, 12, 15, 6, 30), 500, status="Pending"
            ),  # never counts
        ],
        [],
        now=datetime(2026, 12, 15, 12, 0),
        tz=IST,
    )

    checks.check(
        "a refund completed today is counted in today (50)",
        close(refunds(summary, "today"), 50.0)
    )
    checks.check(
        "a refund completed 2026-12-01 IST is counted in December (200)",
        close(refunds(summary, "monthly"), 200.0)
    )
    checks.check(
        "a refund completed 2026-11-30 IST is excluded from December",
        close(refunds(summary, "monthly"), 200.0)
        and not close(refunds(summary, "monthly"), 1199.0)
    )
    checks.check(
        "a Pending refund never reduces revenue",
        close(refunds(summary, "today"), 50.0)
    )
    checks.check(
        "all completed 2026 refunds count in the year (1199)",
        close(refunds(summary, "yearly"), 1199.0)
    )
    checks.check(
        "monthly net sales = gross - completed refunds (800)",
        close(net(summary, "monthly"), 800.0)
    )
    checks.check(
        "today net sales = gross - completed refunds (950)",
        close(net(summary, "today"), 950.0)
    )


def main():
    print("Running Stockify AI analytics timezone boundary tests")
    print("=" * 64)

    try:
        run_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR:")
        traceback.print_exc()

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed:
        print("RESULT: FAILED")
        return 1

    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
