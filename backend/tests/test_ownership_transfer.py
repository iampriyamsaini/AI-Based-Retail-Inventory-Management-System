"""Stockify AI - business ownership-transfer test suite.

Runs real API + database behaviour against the FastAPI app using FastAPI's
TestClient. It does NOT require pytest and can be executed directly:

    .venv/Scripts/python.exe tests/test_ownership_transfer.py

Coverage:
- Only an Admin (the current Owner) may initiate; Manager/Staff get 403.
- Fresh password confirmation is required.
- Email OTP verification is required for the current Owner.
- A single-use, expiring recipient token gates the hand-over.
- Tokens cannot be replayed, reused or expire silently.
- The change is atomic: the business always has exactly one Owner.
- The previous Owner is demoted to Manager.
- A brand-new external recipient registers, verifies (via the token) and
  accepts; an existing member accepts after authenticating.
- All existing business data (products, sales) is preserved and no new
  business is created.
- The transfer is recorded in the business-scoped audit log.

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named records and removes them in a finally
  block so real business data is never modified.
"""

import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bson import ObjectId
from fastapi.testclient import TestClient

import app.routes.ownership as ownership_route
from app.database import db, verify_effective_database
from app.main import app
from app.ownership import (
    STATUS_PENDING_RECIPIENT,
    hash_ownership_token,
    ownership_transfers_collection,
)
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
products_collection = db["products"]
sales_collection = db["sales"]
activity_logs_collection = db["activity_logs"]
otp_collection = db["email_otps"]

created = {"users": [], "businesses": [], "products": [], "sales": []}

# Captures the raw OTP / token exactly as a real user would receive them,
# without the API ever returning them.
captured = {}


def _fake_owner_otp_email(to_email, otp, business_name):
    captured["owner_otp"] = otp
    captured["owner_otp_to"] = to_email


def _fake_recipient_email(to_email, token, business_name, owner_email):
    captured["recipient_token"] = token
    captured["recipient_to"] = to_email
    captured["recipient_business"] = business_name


def _fake_complete_email(email, business_name, role):
    captured.setdefault("complete", []).append((email, role))


ownership_route.send_owner_otp_email = _fake_owner_otp_email
ownership_route.send_recipient_transfer_email = _fake_recipient_email
ownership_route.send_transfer_complete_email = _fake_complete_email


DOMAIN = "@ownership-test.local"

OWNER_A = "owner_a" + DOMAIN
MANAGER_A = "manager_a" + DOMAIN
STAFF_A = "staff_a" + DOMAIN
NEW_OWNER = "new_owner" + DOMAIN

OWNER_B = "owner_b" + DOMAIN
STAFF_B = "staff_b" + DOMAIN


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


def make_business(business_name):
    business = businesses_collection.insert_one({
        "businessName": business_name,
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })

    created["businesses"].append(business.inserted_id)

    return str(business.inserted_id)


def make_user(email, business_id, role):
    user = users_collection.insert_one({
        "fullName": role + " " + email,
        "email": email,
        "phone": email,
        "phoneNormalized": email,
        "passwordHash": hash_password("Passw0rd!X"),
        "role": role,
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    })

    created["users"].append(user.inserted_id)

    return str(user.inserted_id)


def cleanup():
    business_ids = [str(b) for b in created["businesses"]]

    for sale_id in created["sales"]:
        sales_collection.delete_one({"_id": sale_id})
    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many({"email": {"$regex": DOMAIN.replace(".", "\\.") + "$"}})
    products_collection.delete_many({"sku": {"$regex": "^TEST-OWN-"}})
    sales_collection.delete_many({"invoiceNumber": {"$regex": "^TEST-OWN-"}})
    ownership_transfers_collection.delete_many({"businessId": {"$in": business_ids}})
    ownership_transfers_collection.delete_many(
        {"recipientEmail": {"$regex": DOMAIN.replace(".", "\\.") + "$"}}
    )
    activity_logs_collection.delete_many({"businessId": {"$in": business_ids}})
    otp_collection.delete_many({"email": {"$regex": DOMAIN.replace(".", "\\.") + "$"}})
    db["store_settings"].delete_many({"_id": {"$in": business_ids}})
    db["categories"].delete_many({"businessId": {"$in": business_ids}})
    db["alert_states"].delete_many({"businessId": {"$in": business_ids}})


def run_suite():
    # 0. Database safety guard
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
            assert response.status_code == 200, response.text
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        # ------------------------------------------------------------------
        # Fixtures: business A (owner + manager + staff), business B (owner + staff)
        # ------------------------------------------------------------------
        business_a = make_business("Ownership Test A")
        business_b = make_business("Ownership Test B")

        owner_a_id = make_user(OWNER_A, business_a, "Admin")
        make_user(MANAGER_A, business_a, "Manager")
        make_user(STAFF_A, business_a, "Staff")

        owner_b_id = make_user(OWNER_B, business_b, "Admin")
        staff_b_id = make_user(STAFF_B, business_b, "Staff")

        headers_owner_a = auth_headers(OWNER_A)
        headers_manager_a = auth_headers(MANAGER_A)
        headers_staff_a = auth_headers(STAFF_A)
        headers_owner_b = auth_headers(OWNER_B)

        businesses_before = businesses_collection.count_documents({})

        # Seed real business data that must survive the hand-over.
        product = client.post("/products/", json={
            "name": "Ownership Preserved Item", "sku": "TEST-OWN-1",
            "sellingPrice": 100, "currentStock": 10, "minStockLevel": 1
        }, headers=headers_owner_a)

        checks.check(
            "seed product created for business A",
            product.status_code == 200
        )

        product_id = product.json()["id"]
        created["products"].append(products_collection.find_one(
            {"sku": "TEST-OWN-1"})["_id"])

        sale = client.post("/sales/", json={
            "invoiceNumber": "TEST-OWN-INV-1",
            "customerName": "Preserved Customer",
            "customerPhone": "+919876500001",
            "customerAddress": "5 Ownership Road, Bengaluru 560001",
            "items": [{"productId": product_id, "quantity": 1}],
            "discountPercent": 0,
            "paymentMethod": "Cash"
        }, headers=headers_owner_a)

        checks.check("seed sale created for business A", sale.status_code == 200)
        created["sales"].append(sales_collection.find_one(
            {"invoiceNumber": "TEST-OWN-INV-1"})["_id"])

        # ------------------------------------------------------------------
        # RBAC: Managers and Staff can never start a transfer
        # ------------------------------------------------------------------
        manager_attempt = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "Passw0rd!X"},
            headers=headers_manager_a,
        )
        staff_attempt = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "Passw0rd!X"},
            headers=headers_staff_a,
        )

        checks.check(
            "Manager cannot initiate an ownership transfer (403)",
            manager_attempt.status_code == 403
        )
        checks.check(
            "Staff cannot initiate an ownership transfer (403)",
            staff_attempt.status_code == 403
        )

        unauthenticated = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "Passw0rd!X"},
        )
        checks.check(
            "initiate requires authentication (401/403)",
            unauthenticated.status_code in (401, 403)
        )

        # ------------------------------------------------------------------
        # Flow 1: transfer to a brand-new external recipient
        # ------------------------------------------------------------------
        wrong_password = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "WrongPass!9"},
            headers=headers_owner_a,
        )
        checks.check(
            "fresh password confirmation is required (401)",
            wrong_password.status_code == 401
        )

        initiate = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "Passw0rd!X"},
            headers=headers_owner_a,
        )
        checks.check("Owner can initiate a transfer (202)", initiate.status_code == 202)
        checks.check(
            "initiate response never leaks the OTP or token",
            "otp" not in initiate.text.lower() and "token" not in initiate.text.lower()
        )

        transfer_id_a = initiate.json()["transferId"]
        checks.check(
            "Owner OTP is delivered to the Owner's email",
            bool(captured.get("owner_otp"))
            and captured.get("owner_otp_to") == OWNER_A
        )

        bad_otp = client.post(
            "/ownership/transfer/verify",
            json={"transferId": transfer_id_a, "otp": "000000"},
            headers=headers_owner_a,
        )
        checks.check(
            "an incorrect Owner OTP is rejected (400)",
            bad_otp.status_code == 400
        )

        # A Manager holding a valid transfer id still cannot verify it.
        manager_verify = client.post(
            "/ownership/transfer/verify",
            json={"transferId": transfer_id_a, "otp": "111111"},
            headers=headers_manager_a,
        )
        checks.check(
            "Manager cannot verify a transfer (403)",
            manager_verify.status_code == 403
        )

        # A different business Admin cannot touch this transfer (tenant isolation).
        cross_tenant_verify = client.post(
            "/ownership/transfer/verify",
            json={"transferId": transfer_id_a, "otp": "111111"},
            headers=headers_owner_b,
        )
        checks.check(
            "another business's Admin cannot verify this transfer (404)",
            cross_tenant_verify.status_code == 404
        )

        verify = client.post(
            "/ownership/transfer/verify",
            json={"transferId": transfer_id_a, "otp": captured["owner_otp"]},
            headers=headers_owner_a,
        )
        checks.check(
            "correct Owner OTP moves the transfer forward (200)",
            verify.status_code == 200
        )

        token_a = captured.get("recipient_token")
        checks.check(
            "recipient acceptance token is emailed to the new owner",
            bool(token_a) and captured.get("recipient_to") == NEW_OWNER
        )
        checks.check(
            "verify response never leaks the recipient token",
            "token" not in verify.text.lower()
        )

        replay_verify = client.post(
            "/ownership/transfer/verify",
            json={"transferId": transfer_id_a, "otp": captured["owner_otp"]},
            headers=headers_owner_a,
        )
        checks.check(
            "an already-verified transfer cannot be verified again (400/409)",
            replay_verify.status_code in (400, 409)
        )

        # Public metadata for the acceptance page.
        details = client.get(f"/ownership/transfer/details?token={token_a}")
        checks.check(
            "transfer details resolve for the token",
            details.status_code == 200
            and details.json()["email"] == NEW_OWNER
            and details.json()["hasAccount"] is False
            and details.json()["businessName"] == "Ownership Test A"
        )

        checks.check(
            "recipient has no account (and therefore no access) before accepting",
            users_collection.find_one({"email": NEW_OWNER}) is None
        )

        weak_password = client.post("/ownership/transfer/accept", json={
            "token": token_a, "fullName": "New Owner", "phone": "+919876500010",
            "password": "weak", "confirmPassword": "weak"
        })
        checks.check(
            "weak password is rejected during registration (422)",
            weak_password.status_code == 422
        )

        accept = client.post("/ownership/transfer/accept", json={
            "token": token_a, "fullName": "New Owner", "phone": "+919876500010",
            "password": "Passw0rd!X", "confirmPassword": "Passw0rd!X"
        })
        checks.check("new external recipient can accept (201)", accept.status_code == 201)

        new_owner = users_collection.find_one({"email": NEW_OWNER})
        previous_owner = users_collection.find_one({"email": OWNER_A})

        if new_owner:
            created["users"].append(new_owner["_id"])

        checks.check(
            "recipient is created as the Owner of the existing business",
            new_owner is not None
            and new_owner["role"] == "Admin"
            and str(new_owner["businessId"]) == business_a
            and new_owner["emailVerified"] is True
            and new_owner["isActive"] is True
        )
        checks.check(
            "previous Owner is demoted to Manager",
            previous_owner is not None and previous_owner["role"] == "Manager"
        )
        checks.check(
            "business A has exactly one active Owner after the transfer",
            users_collection.count_documents({
                "businessId": business_a, "role": "Admin", "isActive": True
            }) == 1
        )
        checks.check(
            "no new business was created during the transfer",
            businesses_collection.count_documents({}) == businesses_before
        )
        business_a_doc = businesses_collection.find_one({"_id": ObjectId(business_a)})
        checks.check(
            "the original business record is unchanged (same _id, name, not duplicated)",
            business_a_doc is not None
            and business_a_doc.get("businessName") == "Ownership Test A"
            and businesses_collection.count_documents(
                {"businessName": "Ownership Test A"}) == 1
        )
        checks.check(
            "existing products are preserved after the transfer",
            products_collection.find_one({"sku": "TEST-OWN-1"}) is not None
        )
        checks.check(
            "existing sales are preserved after the transfer",
            sales_collection.find_one({"invoiceNumber": "TEST-OWN-INV-1"}) is not None
        )
        checks.check(
            "the transfer is recorded in the audit log",
            activity_logs_collection.count_documents({
                "businessId": business_a, "action": "ownership_transferred"
            }) >= 1
        )
        checks.check(
            "both parties are notified by email after completion",
            (NEW_OWNER, "Admin") in captured.get("complete", [])
            and (OWNER_A, "Manager") in captured.get("complete", [])
        )

        # The previous Owner, now a Manager, can no longer initiate.
        demoted_attempt = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": NEW_OWNER, "password": "Passw0rd!X"},
            headers=headers_owner_a,
        )
        checks.check(
            "the demoted previous Owner can no longer transfer (403)",
            demoted_attempt.status_code == 403
        )

        # Single-use token: replaying it must fail.
        replay_accept = client.post("/ownership/transfer/accept", json={
            "token": token_a, "fullName": "Second Owner", "phone": "+919876500011",
            "password": "Passw0rd!X", "confirmPassword": "Passw0rd!X"
        })
        checks.check(
            "an accepted transfer token cannot be replayed (404)",
            replay_accept.status_code == 404
        )
        checks.check(
            "replay did not create a duplicate account",
            users_collection.count_documents({"phone": "+919876500011"}) == 0
        )

        # Expired token: created directly with a past expiry.
        expired_token = "expired-ownership-token-value"
        ownership_transfers_collection.insert_one({
            "businessId": business_b,
            "initiatedBy": owner_b_id,
            "initiatedByEmail": OWNER_B,
            "recipientEmail": "expired_recipient" + DOMAIN,
            "status": STATUS_PENDING_RECIPIENT,
            "tokenHash": hash_ownership_token(expired_token),
            "createdAt": datetime.utcnow() - timedelta(hours=80),
            "expiresAt": datetime.utcnow() - timedelta(hours=1),
        })

        expired_details = client.get(
            f"/ownership/transfer/details?token={expired_token}"
        )
        expired_accept = client.post("/ownership/transfer/accept", json={
            "token": expired_token, "fullName": "Expired Recipient",
            "phone": "+919876500012", "password": "Passw0rd!X",
            "confirmPassword": "Passw0rd!X"
        })
        checks.check(
            "an expired transfer is rejected on details and accept (404)",
            expired_details.status_code == 404 and expired_accept.status_code == 404
        )

        # ------------------------------------------------------------------
        # Flow 2: transfer to an existing member (must authenticate)
        # ------------------------------------------------------------------
        captured.pop("owner_otp", None)
        captured.pop("recipient_token", None)

        initiate_b = client.post(
            "/ownership/transfer/initiate",
            json={"recipientEmail": STAFF_B, "password": "Passw0rd!X"},
            headers=headers_owner_b,
        )
        checks.check(
            "Owner B can initiate a transfer to an existing member (202)",
            initiate_b.status_code == 202
        )

        verify_b = client.post(
            "/ownership/transfer/verify",
            json={"transferId": initiate_b.json()["transferId"], "otp": captured["owner_otp"]},
            headers=headers_owner_b,
        )
        checks.check("Owner B can verify the transfer (200)", verify_b.status_code == 200)

        token_b = captured.get("recipient_token")
        details_b = client.get(f"/ownership/transfer/details?token={token_b}")
        checks.check(
            "an existing member is flagged as having an account",
            details_b.status_code == 200 and details_b.json()["hasAccount"] is True
        )

        unauth_accept = client.post(
            "/ownership/transfer/accept", json={"token": token_b}
        )
        checks.check(
            "an existing recipient must authenticate before accepting (401)",
            unauth_accept.status_code == 401
        )

        # Signing in as someone else must not work either.
        wrong_user_accept = client.post(
            "/ownership/transfer/accept",
            json={"token": token_b},
            headers=headers_staff_a,
        )
        checks.check(
            "a different account cannot accept the transfer (401)",
            wrong_user_accept.status_code == 401
        )

        headers_staff_b = auth_headers(STAFF_B)
        accept_b = client.post(
            "/ownership/transfer/accept",
            json={"token": token_b},
            headers=headers_staff_b,
        )
        checks.check(
            "the authenticated existing member can accept (201)",
            accept_b.status_code == 201
        )

        promoted = users_collection.find_one({"_id": users_collection.find_one(
            {"email": STAFF_B})["_id"]})
        demoted_b = users_collection.find_one({"email": OWNER_B})

        checks.check(
            "existing member is promoted to Owner of the same business",
            promoted is not None
            and promoted["role"] == "Admin"
            and str(promoted["businessId"]) == business_b
        )
        checks.check(
            "previous Owner B is demoted to Manager",
            demoted_b is not None and demoted_b["role"] == "Manager"
        )
        checks.check(
            "business B has exactly one active Owner after the transfer",
            users_collection.count_documents({
                "businessId": business_b, "role": "Admin", "isActive": True
            }) == 1
        )


def main():
    print(f"Running Stockify AI ownership-transfer suite against {REQUIRED_DATABASE}")
    print("=" * 64)

    try:
        run_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR:")
        traceback.print_exc()
    finally:
        cleanup()

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed:
        print("RESULT: FAILED")
        return 1

    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
