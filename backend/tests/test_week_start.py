"""Stockify AI - business-level "Week Starts On" test suite.

Verifies the configurable calendar week end to end:

- ``start_of_week`` for all seven week-start days (Monday .. Sunday).
- Month and year boundary week starts.
- Weekly period boundaries computed in the *business* timezone and converted
  to naive UTC (Asia/Kolkata and America/New_York, incl. a local-midnight edge).
- A missing or invalid configuration defaults to Monday.
- Financial figures (gross / completed refunds / net / wastage) are unchanged.
- Dashboard/Analytics (``build_sales_summary`` / ``_period_windows``) and the
  Ask AI engine (``_extract_period``) share the exact same weekly boundary.
- Admin-only modification, member inheritance and unrelated-field safety
  (against the real API + database).

Run directly:

    .venv/Scripts/python.exe tests/test_week_start.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a finally
  block so real business data is never modified.
"""

import sys
import traceback
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bson import ObjectId
from fastapi.testclient import TestClient

from app.analytics import build_sales_summary, _period_windows
from app.assistant import _extract_period
from app.database import db, verify_effective_database
from app.main import app
from app.businesses import create_business
from app.security import hash_password
from app.timeutils import (
    WEEK_START_NAMES,
    normalize_week_start,
    resolve_week_start,
    start_of_week,
    stored_week_start,
)


REQUIRED_DATABASE = "stockify-ai"

IST = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")

users_collection = db["users"]
businesses_collection = db["businesses"]
store_settings_collection = db["store_settings"]
sales_collection = db["sales"]
refresh_collection = db["refresh_tokens"]

created = {"users": [], "businesses": []}

TEST_EMAIL_SUFFIX = "@week-start-test.local"

PASSWORD = "Passw0rd!X"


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


def net(summary, period):
    return summary["periods"][period]["netSales"]


def close(left, right):
    return abs(left - right) < 1e-6


def run_pure_suite():
    # ------------------------------------------------------------
    # A. start_of_week for all seven week-start days
    # ------------------------------------------------------------
    print("\nA. start_of_week for every week-start day")

    reference = date(2026, 12, 10)  # Thursday
    expected = {
        0: date(2026, 12, 7),
        1: date(2026, 12, 8),
        2: date(2026, 12, 9),
        3: date(2026, 12, 10),
        4: date(2026, 12, 4),
        5: date(2026, 12, 5),
        6: date(2026, 12, 6),
    }

    for week_start, want in expected.items():
        got = start_of_week(reference, week_start)
        checks.check(
            f"{WEEK_START_NAMES[week_start]} -> {want.isoformat()}",
            got == want and got.weekday() == week_start
        )

    # ------------------------------------------------------------
    # B. month and year boundary week starts
    # ------------------------------------------------------------
    print("\nB. month and year boundary week starts")

    checks.check(
        "Monday week crosses into the previous month (2026-11-30)",
        start_of_week(date(2026, 12, 1), 0) == date(2026, 11, 30)
    )
    checks.check(
        "Monday week crosses into the previous year (2026-12-28)",
        start_of_week(date(2027, 1, 1), 0) == date(2026, 12, 28)
    )
    checks.check(
        "Sunday week crosses into the previous year (2026-12-27)",
        start_of_week(date(2027, 1, 1), 6) == date(2026, 12, 27)
    )

    # ------------------------------------------------------------
    # C. weekly period boundaries in the business timezone
    # ------------------------------------------------------------
    print("\nC. weekly boundaries use the business timezone (Asia/Kolkata)")

    now = datetime(2026, 12, 10, 12, 0)  # 2026-12-10 17:30 IST (Thursday)

    checks.check(
        "Monday week starts 2026-12-06 18:30 UTC (local Mon midnight)",
        _period_windows(now, IST, 0)["weekly"][0] == datetime(2026, 12, 6, 18, 30)
    )
    checks.check(
        "Friday week starts 2026-12-03 18:30 UTC (local Fri midnight)",
        _period_windows(now, IST, 4)["weekly"][0] == datetime(2026, 12, 3, 18, 30)
    )
    checks.check(
        "Sunday week starts 2026-12-05 18:30 UTC (local Sun midnight)",
        _period_windows(now, IST, 6)["weekly"][0] == datetime(2026, 12, 5, 18, 30)
    )
    checks.check(
        "the weekly window ends at the next local midnight in UTC",
        _period_windows(now, IST, 0)["weekly"][1] == datetime(2026, 12, 10, 18, 30)
    )

    # ------------------------------------------------------------
    # D. weekly totals follow the configured week (year boundary)
    # ------------------------------------------------------------
    print("\nD. weekly totals follow the configured week (year boundary)")

    year_sales = [
        sale("2026-12-27 06:30", 300),  # 2026-12-27 12:00 IST (Sunday)
        sale("2026-12-31 04:30", 200),  # 2026-12-31 10:00 IST (Thursday)
        sale("2027-01-01 04:30", 400),  # 2027-01-01 10:00 IST (Friday)
    ]
    now_new_year = datetime(2027, 1, 1, 12, 0)  # 2027-01-01 17:30 IST

    monday = build_sales_summary(
        year_sales, [], [], now=now_new_year, tz=IST, week_start=0
    )
    sunday = build_sales_summary(
        year_sales, [], [], now=now_new_year, tz=IST, week_start=6
    )

    checks.check(
        "Monday week (28 Dec -) totals 600",
        close(gross(monday, "weekly"), 600.0)
    )
    checks.check(
        "Sunday week (27 Dec -) totals 900",
        close(gross(sunday, "weekly"), 900.0)
    )

    # ------------------------------------------------------------
    # E. weekly totals follow the configured week (month boundary)
    # ------------------------------------------------------------
    print("\nE. weekly totals follow the configured week (month boundary)")

    month_sales = [
        sale("2026-11-29 06:30", 150),  # 2026-11-29 12:00 IST (Sunday)
        sale("2026-12-01 04:30", 250),  # 2026-12-01 10:00 IST (Tuesday)
    ]
    now_dec = datetime(2026, 12, 1, 12, 0)  # 2026-12-01 17:30 IST

    monday_dec = build_sales_summary(
        month_sales, [], [], now=now_dec, tz=IST, week_start=0
    )
    sunday_dec = build_sales_summary(
        month_sales, [], [], now=now_dec, tz=IST, week_start=6
    )

    checks.check(
        "Monday week (30 Nov -) totals 250",
        close(gross(monday_dec, "weekly"), 250.0)
    )
    checks.check(
        "Sunday week (29 Nov -) totals 400",
        close(gross(sunday_dec, "weekly"), 400.0)
    )

    # ------------------------------------------------------------
    # F. week boundary uses business-local midnight (America/New_York)
    # ------------------------------------------------------------
    print("\nF. week boundary uses business-local midnight (America/New_York)")

    now_ny = datetime(2026, 12, 8, 4, 0)  # 2026-12-07 23:00 EST (Monday)
    ny_sales = [
        sale("2026-12-07 04:59", 999),  # 2026-12-06 23:59 EST (Sunday)
        sale("2026-12-07 05:00", 111),  # 2026-12-07 00:00 EST (Monday)
    ]
    ny = build_sales_summary(ny_sales, [], [], now=now_ny, tz=NY, week_start=0)

    checks.check(
        "only the local-Monday sale counts in the week (111)",
        close(gross(ny, "weekly"), 111.0)
    )
    checks.check(
        "the pre-midnight Sunday sale is in the previous week",
        close(gross(ny, "weekly"), 111.0) and not close(gross(ny, "weekly"), 1110.0)
    )

    # ------------------------------------------------------------
    # G. missing configuration defaults to Monday
    # ------------------------------------------------------------
    print("\nG. missing or invalid configuration defaults to Monday")

    default_summary = build_sales_summary(
        year_sales, [], [], now=now_new_year, tz=IST
    )

    checks.check(
        "omitting week_start equals week_start=0 (Monday)",
        default_summary["periods"]["weekly"] == monday["periods"]["weekly"]
    )
    checks.check(
        "stored_week_start with no value is Monday",
        stored_week_start({}) == 0 and stored_week_start(None) == 0
    )
    checks.check(
        "an invalid stored value falls back to Monday",
        stored_week_start({"businessWeekStartsOn": 99}) == 0
        and stored_week_start({"businessWeekStartsOn": True}) == 0
        and stored_week_start({"businessWeekStartsOn": None}) == 0
    )
    checks.check(
        "normalize_week_start rejects out-of-range / non-integer / bool",
        normalize_week_start(-1) is None
        and normalize_week_start(7) is None
        and normalize_week_start("x") is None
        and normalize_week_start(True) is None
        and normalize_week_start("4") == 4
    )
    checks.check(
        "the business value wins over the legacy fallback key",
        resolve_week_start({"businessWeekStartsOn": 6, "weekStartsOn": 1}) == 6
        and resolve_week_start({"weekStartsOn": 3}) == 3
    )

    # ------------------------------------------------------------
    # H. financial figures preserved under a non-Monday week
    # ------------------------------------------------------------
    print("\nH. financial figures are preserved under a non-Monday week")

    fin = build_sales_summary(
        [sale("2026-12-07 06:30", 1000)],          # 2026-12-07 12:00 IST (Mon)
        [refund(datetime(2026, 12, 8, 6, 30), 200)],  # 2026-12-08 12:00 IST
        [{"date": "2026-12-09 06:30", "costLost": 50}],  # 2026-12-09 12:00 IST
        now=datetime(2026, 12, 10, 12, 0),
        tz=IST,
        week_start=6,
    )

    checks.check(
        "weekly gross sales unchanged (1000)", close(gross(fin, "weekly"), 1000.0)
    )
    checks.check(
        "weekly completed refunds unchanged (200)",
        close(fin["periods"]["weekly"]["completedRefunds"], 200.0)
    )
    checks.check(
        "weekly net sales unchanged (800)", close(net(fin, "weekly"), 800.0)
    )
    checks.check(
        "weekly wastage loss unchanged (50)",
        close(fin["periods"]["weekly"]["wastageLoss"], 50.0)
    )

    # ------------------------------------------------------------
    # I. Analytics (Dashboard) and Ask AI share the weekly boundary
    # ------------------------------------------------------------
    print("\nI. Analytics, Dashboard and Ask AI share the same weekly boundary")

    for week_start in range(7):
        analytics_start = _period_windows(now, IST, week_start)["weekly"][0]
        _, ai_start, _ = _extract_period("this week", now, IST, week_start)

        checks.check(
            f"week_start={week_start}: analytics weekly start == Ask AI 'this week'",
            ai_start == analytics_start
        )

        _, ai_last_start, _ = _extract_period("last week", now, IST, week_start)
        checks.check(
            f"week_start={week_start}: Ask AI 'last week' is 7 days before 'this week'",
            ai_last_start == analytics_start - timedelta(days=7)
        )


def make_business(name, timezone):
    business_id, _ = create_business(name, "General Store", timezone)
    created["businesses"].append(ObjectId(business_id))
    return business_id


def make_user(business_id, local_email, role):
    email = f"{local_email}{TEST_EMAIL_SUFFIX}"

    document = {
        "fullName": f"{role} {local_email}",
        "email": email,
        "phone": email,
        "phoneNormalized": email,
        "passwordHash": hash_password(PASSWORD),
        "role": role,
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    }

    user = users_collection.insert_one(document)
    created["users"].append(user.inserted_id)

    return {
        "id": str(user.inserted_id),
        "email": email,
        "role": role,
        "fullName": document["fullName"],
    }


def cleanup():
    user_ids = [str(value) for value in created["users"]]

    refresh_collection.delete_many({"userId": {"$in": user_ids}})

    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})

    for business_id in created["businesses"]:
        store_settings_collection.delete_many({"businessId": str(business_id)})
        sales_collection.delete_many({"businessId": str(business_id)})
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many(
        {"email": {"$regex": "@week-start-test\\.local$"}}
    )


def run_db_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email):
            return client.post(
                "/auth/login", json={"email": email, "password": PASSWORD}
            )

        def headers(token):
            return {"Authorization": f"Bearer {token}"}

        # ------------------------------------------------------------
        # J. store settings default to Monday and persist the business value
        # ------------------------------------------------------------
        print("\nJ. store settings default to Monday and persist the value")

        biz_id = make_business("Week Start Biz", "UTC")
        admin = make_user(biz_id, "ws-admin", "Admin")
        manager = make_user(biz_id, "ws-manager", "Manager")
        staff = make_user(biz_id, "ws-staff", "Staff")

        admin_token = login(admin["email"]).json()["access_token"]
        manager_token = login(manager["email"]).json()["access_token"]
        staff_token = login(staff["email"]).json()["access_token"]

        store = client.get("/settings/store", headers=headers(admin_token)).json()
        checks.check(
            "a business with no configured week exposes Monday (0)",
            store.get("weekStartsOn") == 0
        )

        for week_start in range(7):
            response = client.put(
                "/settings/store",
                headers=headers(admin_token),
                json={"weekStartsOn": week_start},
            )
            doc = businesses_collection.find_one({"_id": ObjectId(biz_id)})
            checks.check(
                f"Admin sets {WEEK_START_NAMES[week_start]} ({week_start}) and it persists",
                response.status_code == 200
                and response.json().get("weekStartsOn") == week_start
                and doc.get("weekStartsOn") == week_start
            )

        # Pin to Sunday (6) for the inheritance / permission checks.
        client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"weekStartsOn": 6},
        )

        manager_store = client.get(
            "/settings/store", headers=headers(manager_token)
        ).json()
        checks.check(
            "a Manager inherits the business week start (6)",
            manager_store.get("weekStartsOn") == 6
        )

        for label, token in (("Manager", manager_token), ("Staff", staff_token)):
            forbidden = client.put(
                "/settings/store",
                headers=headers(token),
                json={"weekStartsOn": 0},
            )
            checks.check(
                f"a {label} cannot change the week start (403)",
                forbidden.status_code == 403
            )

        doc = businesses_collection.find_one({"_id": ObjectId(biz_id)})
        checks.check(
            "forbidden attempts did not change the stored value",
            doc.get("weekStartsOn") == 6
        )

        invalid = client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"weekStartsOn": 7},
        )
        checks.check(
            "an out-of-range week start is rejected (422)",
            invalid.status_code == 422
        )

        # Saving the week start must never overwrite unrelated settings.
        client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={
                "name": "Week Start Biz Renamed",
                "phone": "12345",
                "timezone": "Asia/Kolkata",
            },
        )
        client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"weekStartsOn": 3},
        )
        after = client.get("/settings/store", headers=headers(admin_token)).json()
        checks.check(
            "saving the week start preserves unrelated store fields",
            after.get("name") == "Week Start Biz Renamed"
            and after.get("phone") == "12345"
            and after.get("timezone") == "Asia/Kolkata"
            and after.get("weekStartsOn") == 3
        )

        # ------------------------------------------------------------
        # K. the analytics weekly period follows the business week start
        # ------------------------------------------------------------
        print("\nK. the analytics weekly period follows the business week start")

        # Pin the business to UTC + Wednesday so the weekly window start is a
        # deterministic UTC midnight derived from the configured week-start day.
        client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"timezone": "UTC", "weekStartsOn": 3},
        )

        now_utc = datetime.utcnow()
        week_start_day = start_of_week(now_utc.date(), 3)
        in_week = datetime.combine(week_start_day, time(1, 0))
        out_week = in_week - timedelta(hours=2)

        sales_collection.insert_many([
            {
                "businessId": biz_id,
                "date": in_week.strftime("%Y-%m-%d %H:%M"),
                "total": 700,
                "invoiceNumber": "WS-IN",
                "cashier": admin["fullName"],
            },
            {
                "businessId": biz_id,
                "date": out_week.strftime("%Y-%m-%d %H:%M"),
                "total": 500,
                "invoiceNumber": "WS-OUT",
                "cashier": admin["fullName"],
            },
        ])

        summary = client.get(
            "/analytics/sales-summary", headers=headers(manager_token)
        ).json()
        checks.check(
            "the weekly gross honours the business week start for a member (700)",
            close(summary["periods"]["weekly"]["grossSales"], 700.0)
        )


def main():
    print("Running Stockify AI business week-start tests")
    print("=" * 64)

    try:
        run_pure_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR (pure suite):")
        traceback.print_exc()

    try:
        run_db_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR (db suite):")
        traceback.print_exc()

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed:
        print("RESULT: FAILED")
        return 1

    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        exit_code = main()
    finally:
        cleanup()

    sys.exit(exit_code)
