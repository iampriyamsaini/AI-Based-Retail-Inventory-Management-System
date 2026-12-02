"""Stockify AI - owner-only business recovery across ALL roles.

Verifies that, for the SAME business pending permanent deletion:

- the Owner (Admin) sees the recovery option and can recover with a valid OTP;
- a Manager sees the pending-deletion notice but NOT the recovery option and is
  refused by the API even when the frontend is bypassed;
- a Staff member is treated exactly like a Manager.

Runs the real FastAPI app through ``TestClient`` (no pytest required):

    backend/.venv/Scripts/python.exe tests/test_business_recovery_roles.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated ``@brr-test.local`` records and removes them in a finally
  block, so real business data is never modified.
- The in-process deletion sweeper is disabled so nothing is purged.
"""

import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Keep the background sweeper (and the startup ledger replay) out of the run.
os.environ["DISABLE_DELETION_SWEEPER"] = "1"

from fastapi.testclient import TestClient
from bson import ObjectId

import app.routes.auth as auth_route
from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
jobs_collection = db["business_deletions"]
otps_collection = db["email_otps"]

OWNER_EMAIL = "owner-r@brr-test.local"
MANAGER_EMAIL = "manager-r@brr-test.local"
STAFF_EMAIL = "staff-r@brr-test.local"
PASSWORD = "Passw0rd!X"

created = {"users": [], "businesses": []}
captured = {"deletion": {}, "recovery": {}, "verify": {}}


def _fake_send_account_deletion_email(email, token, scope):
    captured["deletion"].update({"email": email, "token": token, "scope": scope})


def _fake_send_business_recovery_email(email, otp, business_name, deadline_text):
    captured["recovery"].update({"email": email, "otp": otp})


def _fake_send_verification_email(email, otp):
    captured["verify"].update({"email": email, "otp": otp})


auth_route.send_account_deletion_email = _fake_send_account_deletion_email
auth_route.send_business_recovery_email = _fake_send_business_recovery_email
auth_route.send_verification_email = _fake_send_verification_email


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


def make_team():
    """Create one business with an Admin owner, a Manager and a Staff member."""
    business = businesses_collection.insert_one({
        "businessName": "Role Recovery Test Business",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    business_id = str(business.inserted_id)
    created["businesses"].append(business.inserted_id)

    def add(email, phone, role):
        record = users_collection.insert_one({
            "fullName": f"{role} {email}",
            "email": email,
            "phone": phone,
            "phoneNormalized": phone,
            "passwordHash": hash_password(PASSWORD),
            "role": role,
            "isActive": True,
            "emailVerified": True,
            "businessId": business_id,
            "createdAt": datetime.utcnow(),
        })
        created["users"].append(record.inserted_id)
        return record.inserted_id

    owner_id = add(OWNER_EMAIL, "+919800000101", "Admin")
    manager_id = add(MANAGER_EMAIL, "+919800000102", "Manager")
    staff_id = add(STAFF_EMAIL, "+919800000103", "Staff")

    return business_id, owner_id, manager_id, staff_id


def cleanup():
    for email in (OWNER_EMAIL, MANAGER_EMAIL, STAFF_EMAIL):
        otps_collection.delete_many({"email": email})
        db["login_attempts"].delete_many({"identifier": email})

    for business_id in created["businesses"]:
        jobs_collection.delete_many({"businessId": str(business_id)})

    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
        db["refresh_tokens"].delete_many({"userId": str(user_id)})
        db["account_deletion_tokens"].delete_many({"userId": str(user_id)})

    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many({"email": {"$regex": "@brr-test\\.local$"}})


def run_suite():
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

        def detail_of(response):
            if response.status_code != 403:
                return None
            value = response.json().get("detail")
            return value if isinstance(value, dict) else None

        business_id, owner_id, _manager_id, _staff_id = make_team()

        # ---- Active accounts log in normally (no pending-deletion signal) ----
        # This is the "normal active-account login" path the frontend relies on
        # to navigate straight into the app (no recovery hand-off).
        print("\n-- Active-account login (before any closure) --")
        for label, email in (
            ("owner", OWNER_EMAIL),
            ("manager", MANAGER_EMAIL),
            ("staff", STAFF_EMAIL),
        ):
            active_login = login(email)
            checks.check(
                f"active {label} logs in normally (200, token, no recovery detail)",
                active_login.status_code == 200
                and bool(active_login.json().get("access_token"))
                and detail_of(active_login) is None
            )

        # ---- Day 0: owner closes the business -------------------------------
        owner_headers = {
            "Authorization": f"Bearer {login(OWNER_EMAIL).json()['access_token']}"
        }
        request = client.post(
            "/auth/account/delete-request", headers=owner_headers
        )
        checks.check(
            "owner initiates the business closure (202, business_closed)",
            request.status_code == 202
            and captured["deletion"].get("scope") == "business_closed"
        )

        client.post(
            "/auth/account/delete-confirm",
            json={"token": captured["deletion"]["token"]},
            headers=owner_headers
        )

        biz = businesses_collection.find_one({"_id": ObjectId(business_id)})
        checks.check(
            "business is pending permanent deletion (owner recorded as deletedBy)",
            biz is not None
            and biz.get("isActive") is False
            and biz.get("pendingPermanentDeletion") is True
            and biz.get("deletedBy") == str(owner_id)
        )

        # ---- Login visibility per role (same pending business) --------------
        print("\n-- Login pending-deletion signal per role --")
        owner_login = login(OWNER_EMAIL)
        manager_login = login(MANAGER_EMAIL)
        staff_login = login(STAFF_EMAIL)

        owner_detail = detail_of(owner_login)
        manager_detail = detail_of(manager_login)
        staff_detail = detail_of(staff_login)

        checks.check(
            "owner login surfaces the pending-deletion notice (403)",
            owner_login.status_code == 403
            and owner_detail is not None
            and owner_detail.get("code") == "business_pending_deletion"
        )
        checks.check(
            "owner is offered recovery (canRecover true + deadline)",
            owner_detail is not None
            and owner_detail.get("canRecover") is True
            and bool(owner_detail.get("recoveryDeadline"))
        )
        checks.check(
            "owner sees the scheduled-deletion notice",
            owner_detail is not None
            and "scheduled for deletion" in (owner_detail.get("message") or "")
        )

        checks.check(
            "manager login surfaces the pending-deletion notice (403)",
            manager_login.status_code == 403
            and manager_detail is not None
            and manager_detail.get("code") == "business_pending_deletion"
        )
        checks.check(
            "manager is NOT offered recovery (canRecover false)",
            manager_detail is not None
            and manager_detail.get("canRecover") is False
        )
        checks.check(
            "manager sees the inactive-business notice",
            manager_detail is not None
            and "temporarily inactive" in (manager_detail.get("message") or "")
            and "contact your business owner" in (manager_detail.get("message") or "")
        )

        checks.check(
            "staff login surfaces the pending-deletion notice (403)",
            staff_login.status_code == 403
            and staff_detail is not None
            and staff_detail.get("code") == "business_pending_deletion"
        )
        checks.check(
            "staff is NOT offered recovery (canRecover false)",
            staff_detail is not None
            and staff_detail.get("canRecover") is False
        )
        checks.check(
            "staff sees the inactive-business notice",
            staff_detail is not None
            and "temporarily inactive" in (staff_detail.get("message") or "")
            and "contact your business owner" in (staff_detail.get("message") or "")
        )

        # ---- API enforcement with the frontend bypassed ---------------------
        print("\n-- API enforcement (frontend bypassed) --")

        captured["recovery"].clear()
        manager_request = client.post(
            "/auth/business/recovery/request", json={"email": MANAGER_EMAIL}
        )
        checks.check(
            "manager recovery request is denied (generic 202, no code sent)",
            manager_request.status_code == 202
            and captured["recovery"].get("email") != MANAGER_EMAIL
        )
        checks.check(
            "no recovery code was created for the manager",
            otps_collection.count_documents({"email": MANAGER_EMAIL}) == 0
        )
        manager_confirm = client.post(
            "/auth/business/recovery/confirm",
            json={"email": MANAGER_EMAIL, "otp": "123456"}
        )
        checks.check(
            "manager recovery confirm is denied (400)",
            manager_confirm.status_code == 400
        )

        captured["recovery"].clear()
        staff_request = client.post(
            "/auth/business/recovery/request", json={"email": STAFF_EMAIL}
        )
        checks.check(
            "staff recovery request is denied (generic 202, no code sent)",
            staff_request.status_code == 202
            and captured["recovery"].get("email") != STAFF_EMAIL
        )
        checks.check(
            "no recovery code was created for the staff member",
            otps_collection.count_documents({"email": STAFF_EMAIL}) == 0
        )
        staff_confirm = client.post(
            "/auth/business/recovery/confirm",
            json={"email": STAFF_EMAIL, "otp": "123456"}
        )
        checks.check(
            "staff recovery confirm is denied (400)",
            staff_confirm.status_code == 400
        )

        biz_after = businesses_collection.find_one({"_id": ObjectId(business_id)})
        checks.check(
            "business is still pending after the manager/staff attempts",
            biz_after.get("pendingPermanentDeletion") is True
            and biz_after.get("isActive") is False
        )

        # ---- Owner recovers successfully ------------------------------------
        print("\n-- Owner recovery succeeds with a valid OTP --")
        captured["recovery"].clear()
        owner_request = client.post(
            "/auth/business/recovery/request", json={"email": OWNER_EMAIL}
        )
        checks.check(
            "owner recovery request sends a code (202)",
            owner_request.status_code == 202
            and captured["recovery"].get("email") == OWNER_EMAIL
        )

        owner_bad = client.post(
            "/auth/business/recovery/confirm",
            json={"email": OWNER_EMAIL, "otp": "000000"}
        )
        checks.check(
            "owner recovery with a wrong OTP is rejected (400)",
            owner_bad.status_code == 400
        )

        owner_confirm = client.post(
            "/auth/business/recovery/confirm",
            json={"email": OWNER_EMAIL, "otp": captured["recovery"]["otp"]}
        )
        checks.check(
            "owner recovers the business (200, same business id)",
            owner_confirm.status_code == 200
            and owner_confirm.json().get("businessId") == business_id
        )

        restored = businesses_collection.find_one({"_id": ObjectId(business_id)})
        checks.check(
            "business restored and pending flags cleared",
            restored.get("isActive") is True
            and restored.get("pendingPermanentDeletion") is None
        )

        checks.check("owner can log in again", login(OWNER_EMAIL).status_code == 200)
        checks.check("manager can log in again", login(MANAGER_EMAIL).status_code == 200)
        checks.check("staff can log in again", login(STAFF_EMAIL).status_code == 200)


def main():
    try:
        run_suite()
    except Exception:
        traceback.print_exc()

    print("\n" + "=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed == 0 and checks.passed > 0:
        print("RESULT: ALL CHECKS PASSED")
        exit_code = 0
    else:
        print("RESULT: FAILURES DETECTED")
        exit_code = 1

    cleanup()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
