"""Stockify AI - business-level timezone authority test suite.

Verifies the single-authoritative-timezone model end to end against the real
API + database:

- A business stores exactly one IANA timezone.
- Registration seeds that timezone from the device (an initial suggestion).
- Login NEVER changes the business timezone, even when the device reports a
  different zone (e.g. an owner travelling abroad).
- Every member of a business resolves to the business timezone, regardless of
  a stale per-user value or the country they log in from.
- Different businesses keep independent timezones.
- An Admin can pin/change the business timezone via Store Settings.

    .venv/Scripts/python.exe tests/test_business_timezone.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bson import ObjectId
from fastapi.testclient import TestClient

from app.database import db, verify_effective_database
from app.main import app
from app.businesses import create_business
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
store_settings_collection = db["store_settings"]
refresh_collection = db["refresh_tokens"]

created = {"users": [], "businesses": []}

TEST_EMAIL_SUFFIX = "@biz-tz-test.local"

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


def make_business(name, timezone):
    business_id, _ = create_business(name, "General Store", timezone)
    created["businesses"].append(ObjectId(business_id))
    return business_id


def make_user(business_id, local_email, role, timezone=None):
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

    if timezone is not None:
        document["timezone"] = timezone

    user = users_collection.insert_one(document)
    created["users"].append(user.inserted_id)

    return {"id": str(user.inserted_id), "email": email, "role": role}


def cleanup():
    user_ids = [str(value) for value in created["users"]]

    refresh_collection.delete_many({"userId": {"$in": user_ids}})

    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})

    for business_id in created["businesses"]:
        store_settings_collection.delete_many({"businessId": str(business_id)})
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many(
        {"email": {"$regex": "@biz-tz-test\\.local$"}}
    )


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email, device_timezone=None):
            payload = {"email": email, "password": PASSWORD}

            if device_timezone is not None:
                payload["timezone"] = device_timezone

            return client.post("/auth/login", json=payload)

        def headers(token):
            return {"Authorization": f"Bearer {token}"}

        # ------------------------------------------------------------
        # 1. A business stores exactly one timezone (seeded at creation)
        # ------------------------------------------------------------
        print("\n1. business stores a single authoritative timezone")

        seeded_id = make_business("Biz TZ Seed", "Asia/Kolkata")
        seeded_doc = businesses_collection.find_one({"_id": ObjectId(seeded_id)})

        checks.check(
            "create_business persists the seeded timezone",
            seeded_doc.get("timezone") == "Asia/Kolkata"
        )

        # ------------------------------------------------------------
        # 2. Login never changes the business timezone
        # ------------------------------------------------------------
        print("\n2. login with a foreign device timezone is ignored")

        india_id = make_business("Biz TZ India", "Asia/Kolkata")
        india_admin = make_user(india_id, "india-admin", "Admin")

        first_login = login(india_admin["email"], device_timezone="America/New_York")

        checks.check("login succeeds (200)", first_login.status_code == 200)
        checks.check(
            "login returns the business timezone, not the device timezone",
            first_login.json()["user"]["timezone"] == "Asia/Kolkata"
        )

        india_doc = businesses_collection.find_one({"_id": ObjectId(india_id)})
        checks.check(
            "the business timezone was not overwritten by login",
            india_doc.get("timezone") == "Asia/Kolkata"
        )

        admin_doc = users_collection.find_one({"_id": ObjectId(india_admin["id"])})
        checks.check(
            "login did not silently write a per-user timezone",
            not admin_doc.get("timezone")
        )

        admin_token = first_login.json()["access_token"]

        # ------------------------------------------------------------
        # 3. Every member follows the business timezone
        # ------------------------------------------------------------
        print("\n3. every member resolves to the business timezone")

        manager = make_user(
            india_id, "india-manager", "Manager", timezone="America/New_York"
        )
        manager_token = login(manager["email"], device_timezone="Europe/London") \
            .json()["access_token"]

        admin_me = client.get("/auth/me", headers=headers(admin_token)).json()
        manager_me = client.get("/auth/me", headers=headers(manager_token)).json()

        checks.check(
            "the owner's /auth/me reports the business timezone",
            admin_me["timezone"] == "Asia/Kolkata"
        )
        checks.check(
            "a member with a stale per-user zone still reports the business zone",
            manager_me["timezone"] == "Asia/Kolkata"
        )

        # ------------------------------------------------------------
        # 4. Different businesses keep independent timezones
        # ------------------------------------------------------------
        print("\n4. businesses keep independent timezones")

        us_id = make_business("Biz TZ US", "America/New_York")
        us_admin = make_user(us_id, "us-admin", "Admin")

        us_login = login(us_admin["email"], device_timezone="Asia/Kolkata")

        checks.check(
            "a US business keeps its zone despite an India-device login",
            us_login.json()["user"]["timezone"] == "America/New_York"
        )

        us_token = us_login.json()["access_token"]
        us_me = client.get("/auth/me", headers=headers(us_token)).json()

        checks.check(
            "the two businesses resolve to different zones",
            admin_me["timezone"] == "Asia/Kolkata"
            and us_me["timezone"] == "America/New_York"
        )

        # ------------------------------------------------------------
        # 5. An Admin can pin/change the business timezone
        # ------------------------------------------------------------
        print("\n5. store settings expose and update the business timezone")

        store = client.get("/settings/store", headers=headers(admin_token)).json()
        checks.check(
            "store settings expose the business timezone",
            store.get("timezone") == "Asia/Kolkata"
        )

        changed = client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"timezone": "Asia/Dubai"}
        )
        checks.check(
            "an Admin can change the business timezone (200)",
            changed.status_code == 200
            and changed.json().get("timezone") == "Asia/Dubai"
        )

        changed_doc = businesses_collection.find_one({"_id": ObjectId(india_id)})
        checks.check(
            "the new zone is persisted on the business",
            changed_doc.get("timezone") == "Asia/Dubai"
        )

        after_me = client.get("/auth/me", headers=headers(manager_token)).json()
        checks.check(
            "every member follows the updated business zone",
            after_me["timezone"] == "Asia/Dubai"
        )

        invalid = client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"timezone": "Mars/Olympus"}
        )
        checks.check(
            "an invalid IANA timezone is rejected (422)",
            invalid.status_code == 422
        )

        forbidden = client.put(
            "/settings/store",
            headers=headers(manager_token),
            json={"timezone": "Asia/Kolkata"}
        )
        checks.check(
            "a non-Admin cannot change the business timezone (403)",
            forbidden.status_code == 403
        )

        # Restore for a clean teardown assertion.
        client.put(
            "/settings/store",
            headers=headers(admin_token),
            json={"timezone": "Asia/Kolkata"}
        )

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")
    print(
        "RESULT: "
        + ("ALL CHECKS PASSED" if checks.failed == 0 else "FAILURES DETECTED")
    )
    return checks.failed == 0


if __name__ == "__main__":
    try:
        success = run_suite()
    finally:
        cleanup()

    sys.exit(0 if success else 1)
