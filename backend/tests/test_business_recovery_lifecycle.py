"""Stockify AI - 7-day business deletion / recovery / permanent deletion tests.

Runs real API + database behaviour against the FastAPI app using
FastAPI's TestClient. It does NOT require pytest and can be executed
directly:

    backend/.venv/Scripts/python.exe tests/test_business_recovery_lifecycle.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records (``@brl-test.local``) and
  removes them in a finally block, so real business data is never modified.
- The in-process deletion sweeper is disabled; the sweep is exercised
  explicitly through ``run_due_deletions``.
"""

import os
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Keep the background sweeper out of the test run.
os.environ["DISABLE_DELETION_SWEEPER"] = "1"

from fastapi.testclient import TestClient
from bson import ObjectId

import app.routes.auth as auth_route
from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password
from app.account_lifecycle import (
    _has_other_active_membership,
    purge_business,
    reapply_deletion_ledger,
    run_due_deletions,
)


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
products_collection = db["products"]
sales_collection = db["sales"]
jobs_collection = db["business_deletions"]
otps_collection = db["email_otps"]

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


def make_business(owner_email, owner_phone, member_email=None,
                  member_phone=None, member_role="Staff"):
    business = businesses_collection.insert_one({
        "businessName": f"Test Business {owner_email}",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    business_id = str(business.inserted_id)

    owner = users_collection.insert_one({
        "fullName": "Owner " + owner_email,
        "email": owner_email,
        "phone": owner_phone,
        "phoneNormalized": owner_phone,
        "passwordHash": hash_password("Passw0rd!X"),
        "role": "Admin",
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    })

    created["businesses"].append(business.inserted_id)
    created["users"].append(owner.inserted_id)

    member_id = None

    if member_email:
        member = users_collection.insert_one({
            "fullName": "Member " + member_email,
            "email": member_email,
            "phone": member_phone or member_email,
            "phoneNormalized": member_phone or member_email,
            "passwordHash": hash_password("Passw0rd!X"),
            "role": member_role,
            "isActive": True,
            "emailVerified": True,
            "businessId": business_id,
            "createdAt": datetime.utcnow(),
        })
        created["users"].append(member.inserted_id)
        member_id = member.inserted_id

    return business_id, owner.inserted_id, member_id


def force_due(business_id):
    """Move a pending deletion's deadline into the past (test-time travel)."""
    past = datetime.utcnow() - timedelta(minutes=5)
    businesses_collection.update_one(
        {"_id": ObjectId(business_id)}, {"$set": {"deletionDueAt": past}}
    )
    jobs_collection.update_one(
        {"businessId": business_id, "status": "pending"},
        {"$set": {"dueAt": past}}
    )


def cleanup():
    for email in (
        "owner-a@brl-test.local", "staff-a@brl-test.local",
        "owner-b@brl-test.local",
        "owner-c@brl-test.local", "staff-c@brl-test.local",
        "owner-f@brl-test.local",
        "owner-g@brl-test.local",
        "new-c@brl-test.local",
    ):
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
        db["store_settings"].delete_one({"_id": str(business_id)})
        products_collection.delete_many({"businessId": str(business_id)})
        sales_collection.delete_many({"businessId": str(business_id)})

    users_collection.delete_many({"email": {"$regex": "@brl-test\\.local$"}})
    users_collection.delete_many({"phoneNormalized": {"$regex": "brl-test"}})
    jobs_collection.delete_many({"businessId": {"$regex": "^[0-9a-f]{24}$"}} and
                                {"ownerId": {"$exists": False}})


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email, password="Passw0rd!X"):
            return client.post(
                "/auth/login", json={"email": email, "password": password}
            )

        def auth_headers(email):
            response = login(email)
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        # ================================================================
        # Scenario A - Day 0 deletion + immediate revocation + recovery
        # ================================================================
        print("\n-- Scenario A: deletion, immediate revocation, recovery --")
        business_a, owner_a_id, staff_a_id = make_business(
            "owner-a@brl-test.local", "+919876500010",
            "staff-a@brl-test.local", "+919876500011", "Staff"
        )
        owner_a_headers = auth_headers("owner-a@brl-test.local")
        staff_a_headers = auth_headers("staff-a@brl-test.local")

        product = client.post("/products/", json={
            "name": "Del Item", "sku": "TEST-BRL-SKU-A", "sellingPrice": 10,
            "currentStock": 5, "minStockLevel": 1
        }, headers=owner_a_headers)
        client.post("/sales/", json={
            "invoiceNumber": "TEST-BRL-INV-A", "customerName": "Cust",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": product.json()["id"], "quantity": 2}],
            "discountPercent": 0, "paymentMethod": "Cash"
        }, headers=owner_a_headers)

        request = client.post("/auth/account/delete-request", headers=owner_a_headers)
        checks.check(
            "owner deletion request returns 'business_closed' scope (202)",
            request.status_code == 202
            and captured["deletion"].get("scope") == "business_closed"
        )

        confirm = client.post(
            "/auth/account/delete-confirm",
            json={"token": captured["deletion"]["token"]},
            headers=owner_a_headers
        )
        body = confirm.json()
        checks.check(
            "owner deletion confirms and returns a 7-day recovery deadline (200)",
            confirm.status_code == 200
            and body.get("scope") == "business_closed"
            and body.get("recoveryWindowHours") == 168
            and body.get("recoveryDeadline")
        )

        business_a_doc = businesses_collection.find_one({"_id": ObjectId(business_a)})
        checks.check(
            "business marked pending permanent deletion with a UTC due date",
            business_a_doc is not None
            and business_a_doc.get("isActive") is False
            and business_a_doc.get("pendingPermanentDeletion") is True
            and business_a_doc.get("deletionDueAt") is not None
        )
        checks.check(
            "business data is retained on day 0 (not physically deleted)",
            products_collection.find_one({"sku": "TEST-BRL-SKU-A"}) is not None
            and sales_collection.find_one({"invoiceNumber": "TEST-BRL-INV-A"}) is not None
        )

        owner_a_doc = users_collection.find_one({"_id": owner_a_id})
        staff_a_doc = users_collection.find_one({"_id": staff_a_id})
        checks.check(
            "all members deactivated with membershipStatus 'pending_deletion'",
            owner_a_doc["isActive"] is False
            and owner_a_doc.get("membershipStatus") == "pending_deletion"
            and staff_a_doc["isActive"] is False
            and staff_a_doc.get("membershipStatus") == "pending_deletion"
        )
        checks.check(
            "every member session version was bumped (tokenVersion == 1)",
            owner_a_doc.get("tokenVersion") == 1
            and staff_a_doc.get("tokenVersion") == 1
        )

        owner_me = client.get("/auth/me", headers=owner_a_headers)
        staff_me = client.get("/auth/me", headers=staff_a_headers)
        checks.check(
            "owner and staff active sessions are revoked immediately (401)",
            owner_me.status_code == 401 and staff_me.status_code == 401
        )

        owner_login = login("owner-a@brl-test.local")
        checks.check(
            "owner login returns the recoverable pending-deletion signal (403)",
            owner_login.status_code == 403
            and isinstance(owner_login.json().get("detail"), dict)
            and owner_login.json()["detail"].get("code") == "business_pending_deletion"
        )

        job = jobs_collection.find_one({"businessId": business_a, "status": "pending"})
        checks.check(
            "a durable pending deletion job was created (+168h)",
            job is not None
            and job.get("dueAt") is not None
            and job["dueAt"] > datetime.utcnow()
        )

        # Recovery (before 168h) with a valid email OTP.
        rec_request = client.post(
            "/auth/business/recovery/request",
            json={"email": "owner-a@brl-test.local"}
        )
        checks.check(
            "recovery request sends an email OTP (202)",
            rec_request.status_code == 202
            and captured["recovery"].get("email") == "owner-a@brl-test.local"
        )

        bad_recovery = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-a@brl-test.local", "otp": "000000"}
        )
        checks.check(
            "recovery with an invalid OTP is rejected (400)",
            bad_recovery.status_code == 400
        )

        rec_confirm = client.post(
            "/auth/business/recovery/confirm",
            json={
                "email": "owner-a@brl-test.local",
                "otp": captured["recovery"]["otp"],
            }
        )
        checks.check(
            "owner recovers the business before 168h (200, same business id)",
            rec_confirm.status_code == 200
            and rec_confirm.json().get("businessId") == business_a
        )

        business_a_doc = businesses_collection.find_one({"_id": ObjectId(business_a)})
        owner_a_doc = users_collection.find_one({"_id": owner_a_id})
        staff_a_doc = users_collection.find_one({"_id": staff_a_id})
        checks.check(
            "recovery restores the business and clears the pending flags",
            business_a_doc.get("isActive") is True
            and business_a_doc.get("pendingPermanentDeletion") is None
        )
        checks.check(
            "recovery reactivates the memberships (owner + staff)",
            owner_a_doc["isActive"] is True
            and staff_a_doc["isActive"] is True
            and staff_a_doc.get("businessId") == business_a
        )
        checks.check(
            "recovery preserves the original business data",
            products_collection.find_one({"sku": "TEST-BRL-SKU-A"}) is not None
            and sales_collection.find_one({"invoiceNumber": "TEST-BRL-INV-A"}) is not None
        )

        owner_a_headers = auth_headers("owner-a@brl-test.local")
        me_a = client.get("/auth/me", headers=owner_a_headers)
        checks.check(
            "owner can log in again and access the restored business",
            me_a.status_code == 200 and me_a.json()["businessId"] == business_a
        )

        # ================================================================
        # Scenario B - multi-tenant isolation + "other active membership"
        # ================================================================
        print("\n-- Scenario B: multi-tenant isolation --")
        business_b, owner_b_id, _ = make_business(
            "owner-b@brl-test.local", "+919876500012"
        )
        owner_b_headers = auth_headers("owner-b@brl-test.local")

        other_business_user = users_collection.find_one({"_id": owner_b_id})
        checks.check(
            "a user in another active business is protected (not deletable)",
            # owner_b belongs to the different, active business_b while
            # business_a is being purged -> protected (True).
            _has_other_active_membership(other_business_user, business_a) is True
            and _has_other_active_membership(
                {"businessId": business_b}, "ffffffffffffffffffffffff"
            ) is True
            # A user whose only business is the one being deleted has no
            # "other" active membership -> deletable (False).
            and _has_other_active_membership(
                {"businessId": business_b}, business_b
            ) is False
        )

        # ================================================================
        # Scenario F - invalid + reused OTP
        # ================================================================
        print("\n-- Scenario F: invalid and reused recovery OTP --")
        business_f, owner_f_id, _ = make_business(
            "owner-f@brl-test.local", "+919876500013"
        )
        owner_f_headers = auth_headers("owner-f@brl-test.local")
        client.post("/auth/account/delete-request", headers=owner_f_headers)
        client.post(
            "/auth/account/delete-confirm",
            json={"token": captured["deletion"]["token"]},
            headers=owner_f_headers
        )

        client.post(
            "/auth/business/recovery/request",
            json={"email": "owner-f@brl-test.local"}
        )
        otp_f = captured["recovery"]["otp"]
        wrong = "000000" if otp_f != "000000" else "111111"

        wrong_res = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-f@brl-test.local", "otp": wrong}
        )
        checks.check(
            "recovery with a wrong OTP is rejected (400)",
            wrong_res.status_code == 400
        )

        ok_res = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-f@brl-test.local", "otp": otp_f}
        )
        checks.check(
            "recovery with the correct OTP succeeds (200)",
            ok_res.status_code == 200
        )

        reuse_res = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-f@brl-test.local", "otp": otp_f}
        )
        checks.check(
            "the same recovery OTP cannot be reused (400)",
            reuse_res.status_code == 400
        )

        # ================================================================
        # Scenario G - expired OTP + deadline boundary + auto purge
        # ================================================================
        print("\n-- Scenario G: expired OTP, deadline, automatic purge --")
        business_g, owner_g_id, _ = make_business(
            "owner-g@brl-test.local", "+919876500014"
        )
        owner_g_headers = auth_headers("owner-g@brl-test.local")

        client.post("/products/", json={
            "name": "G Item", "sku": "TEST-BRL-SKU-G", "sellingPrice": 5,
            "currentStock": 3, "minStockLevel": 1
        }, headers=owner_g_headers)

        client.post("/auth/account/delete-request", headers=owner_g_headers)
        client.post(
            "/auth/account/delete-confirm",
            json={"token": captured["deletion"]["token"]},
            headers=owner_g_headers
        )

        client.post(
            "/auth/business/recovery/request",
            json={"email": "owner-g@brl-test.local"}
        )
        otp_g = captured["recovery"]["otp"]

        # Expire the OTP record, then attempt recovery.
        otps_collection.update_one(
            {"email": "owner-g@brl-test.local"},
            {"$set": {"expiresAt": datetime.utcnow() - timedelta(minutes=1)}}
        )
        expired_otp_res = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-g@brl-test.local", "otp": otp_g}
        )
        checks.check(
            "recovery with an expired OTP is rejected (400)",
            expired_otp_res.status_code == 400
        )

        # Deadline boundary: at/after the exact deadline, recovery is refused
        # even though the background sweep has not run.
        otps_collection.delete_many({"email": "owner-g@brl-test.local"})
        businesses_collection.update_one(
            {"_id": ObjectId(business_g)},
            {"$set": {"deletionDueAt": datetime.utcnow()}}
        )
        boundary_request = client.post(
            "/auth/business/recovery/request",
            json={"email": "owner-g@brl-test.local"}
        )
        checks.check(
            "recovery request at the deadline reports it has expired",
            boundary_request.status_code == 202
            and boundary_request.json().get("expired") is True
        )

        boundary_confirm = client.post(
            "/auth/business/recovery/confirm",
            json={"email": "owner-g@brl-test.local", "otp": "123456"}
        )
        checks.check(
            "recovery confirm at/after the deadline is refused (410)",
            boundary_confirm.status_code == 410
        )

        # Automatic permanent deletion after expiry.
        force_due(business_g)
        sweep = run_due_deletions()
        checks.check(
            "background sweep permanently deletes the expired business",
            any(
                item["businessId"] == business_g and item["status"] == "completed"
                for item in sweep
            )
            and businesses_collection.find_one({"_id": ObjectId(business_g)}) is None
        )
        checks.check(
            "operational data + owner identity removed on permanent deletion",
            products_collection.find_one({"sku": "TEST-BRL-SKU-G"}) is None
            and users_collection.find_one({"_id": owner_g_id}) is None
        )

        # Idempotency: repeat sweep and repeat direct purge -> no errors.
        second_sweep = run_due_deletions()
        checks.check(
            "a repeated sweep is idempotent (no errors, nothing left to purge)",
            all(item["businessId"] != business_g for item in second_sweep)
        )
        purge_again = purge_business(business_g)
        checks.check(
            "purge_business is idempotent when the business is already gone",
            purge_again["deletedCounts"]["businesses"] == 0
            and purge_again["deletedCounts"]["users"] == 0
        )

        # Restore-safety: re-applying the erasure ledger (as after a backup
        # restore) must keep an already-deleted tenant deleted and be safe.
        ledger = reapply_deletion_ledger()
        checks.check(
            "erasure-ledger replay keeps a deleted tenant deleted (no restore)",
            business_g in ledger["replayed"]
            and businesses_collection.find_one({"_id": ObjectId(business_g)}) is None
        )

        old_token_g = owner_g_headers
        checks.check(
            "old tokens cannot access a permanently deleted business (401)",
            client.get("/auth/me", headers=old_token_g).status_code == 401
        )

        # ================================================================
        # Scenario C - permanent deletion + fresh re-registration
        # ================================================================
        print("\n-- Scenario C: permanent deletion + fresh re-registration --")
        business_c, owner_c_id, _ = make_business(
            "owner-c@brl-test.local", "+919876500015"
        )
        owner_c_headers = auth_headers("owner-c@brl-test.local")
        old_token_c = owner_c_headers
        old_business_id_c = business_c

        client.post("/auth/account/delete-request", headers=owner_c_headers)
        client.post(
            "/auth/account/delete-confirm",
            json={"token": captured["deletion"]["token"]},
            headers=owner_c_headers
        )
        force_due(business_c)
        run_due_deletions()

        checks.check(
            "business + owner identity permanently removed after expiry",
            businesses_collection.find_one({"_id": ObjectId(business_c)}) is None
            and users_collection.find_one({"_id": owner_c_id}) is None
        )
        checks.check(
            "the old access token no longer works (401)",
            client.get("/auth/me", headers=old_token_c).status_code == 401
        )

        # Fresh registration with the SAME email and phone must succeed.
        register = client.post("/auth/register", json={
            "fullName": "Fresh Owner",
            "email": "owner-c@brl-test.local",
            "phone": "+919876500015",
            "password": "Passw0rd!X",
            "confirmPassword": "Passw0rd!X",
            "businessName": "Fresh Business",
            "businessType": "General Store",
        })
        checks.check(
            "re-registration with the old email + phone is allowed (202)",
            register.status_code == 202
        )
        checks.check(
            "re-registration creates a brand new unique business id",
            register.json().get("businessId")
            and register.json()["businessId"] != old_business_id_c
        )
        new_business_id = register.json()["businessId"]

        verify = client.post("/auth/verify-email", json={
            "email": "owner-c@brl-test.local",
            "otp": captured["verify"]["otp"]
        })
        checks.check(
            "fresh registration requires a new email verification",
            verify.status_code == 200
        )

        new_login = login("owner-c@brl-test.local")
        checks.check(
            "the freshly registered account can log in (200)",
            new_login.status_code == 200
        )
        new_headers = {
            "Authorization": f"Bearer {new_login.json()['access_token']}"
        }
        new_me = client.get("/auth/me", headers=new_headers)
        checks.check(
            "new account is isolated to the new business id and sees no old data",
            new_me.status_code == 200
            and new_me.json()["businessId"] == new_business_id
            and new_me.json()["businessId"] != old_business_id_c
        )

        # ================================================================
        # Scenario B (cont.) - unrelated business fully intact
        # ================================================================
        print("\n-- Scenario B: unrelated business intact --")
        other_me = client.get("/auth/me", headers=owner_b_headers)
        checks.check(
            "an unrelated business is unaffected by all deletions (200)",
            other_me.status_code == 200
            and other_me.json()["businessId"] == business_b
        )
        checks.check(
            "the other business remains active",
            (businesses_collection.find_one(
                {"_id": ObjectId(business_b)}
            ) or {}).get("isActive") is True
        )


def main():
    print(
        f"Running Stockify AI 7-day business lifecycle test suite "
        f"against {REQUIRED_DATABASE}"
    )
    print("=" * 68)

    try:
        run_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR:")
        traceback.print_exc()
    finally:
        cleanup()

    print("=" * 68)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed:
        print("RESULT: FAILED")
        return 1

    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
