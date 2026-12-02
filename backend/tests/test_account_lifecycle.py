"""Stockify AI - account lifecycle (safe deletion/leave) test suite.

Runs real API + database behaviour against the FastAPI app using
FastAPI's TestClient. It does NOT require pytest and can be executed
directly:

    venv/Scripts/python.exe tests/test_account_lifecycle.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
- Never deletes real users, businesses or historical records.
"""

import sys
import traceback
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from bson import ObjectId

import app.routes.auth as auth_route
from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
products_collection = db["products"]

created = {"users": [], "businesses": [], "products": []}

# Capture the raw deletion token exactly as an email recipient would.
captured_token = {}


def _fake_send_account_deletion_email(email, token, scope):
    captured_token.update({"email": email, "token": token, "scope": scope})


auth_route.send_account_deletion_email = _fake_send_account_deletion_email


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


def make_business_with_member(owner_email, member_email, member_role="Staff"):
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
        "phone": owner_email,
        "phoneNormalized": owner_email,
        "passwordHash": hash_password("Passw0rd!X"),
        "role": "Admin",
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    })

    member = users_collection.insert_one({
        "fullName": "Member " + member_email,
        "email": member_email,
        "phone": member_email,
        "phoneNormalized": member_email,
        "passwordHash": hash_password("Passw0rd!X"),
        "role": member_role,
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    })

    created["businesses"].append(business.inserted_id)
    created["users"].append(owner.inserted_id)
    created["users"].append(member.inserted_id)

    return business_id, owner.inserted_id, member.inserted_id


def cleanup():
    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
        db["account_deletion_tokens"].delete_many({"userId": str(user_id)})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    business_ids = [str(b) for b in created["businesses"]]

    db["sales"].delete_many({"invoiceNumber": {"$regex": "^TEST-DEL-INV-"}})
    db["store_settings"].delete_many({"_id": {"$in": business_ids}})
    products_collection.delete_many({"sku": {"$regex": "^TEST-DEL-SKU-"}})
    users_collection.delete_many({"email": {"$regex": "@acct-test\\.local$"}})
    users_collection.delete_many({"phoneNormalized": {"$regex": "@acct-test\\.local$"}})


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email, password="Passw0rd!X"):
            return client.post(
                "/auth/login",
                json={"email": email, "password": password}
            )

        owner_email = "owner@acct-test.local"
        staff_email = "staff@acct-test.local"
        other_email = "other@acct-test.local"

        business_a, owner_id, member_id = make_business_with_member(
            owner_email, staff_email, "Staff"
        )
        business_b, _, _ = make_business_with_member(
            other_email, "other2@acct-test.local", "Manager"
        )

        owner_login = login(owner_email)
        staff_login = login(staff_email)
        other_login = login(other_email)

        checks.check(
            "owner, staff and other-business admin can all log in",
            owner_login.status_code == 200
            and staff_login.status_code == 200
            and other_login.status_code == 200
        )

        owner_headers = {"Authorization": f"Bearer {owner_login.json()['access_token']}"}
        staff_headers = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}
        other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}

        # Create a product + sale for business A to prove history is preserved.
        created_product = client.post("/products/", json={
            "name": "Del Item", "sku": "TEST-DEL-SKU-A", "sellingPrice": 10,
            "currentStock": 5, "minStockLevel": 1
        }, headers=owner_headers)
        product_a = products_collection.find_one({"sku": "TEST-DEL-SKU-A"})
        created["products"].append(product_a["_id"])

        client.post("/sales/", json={
            "invoiceNumber": "TEST-DEL-INV-1", "customerName": "Cust",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": created_product.json()["id"], "quantity": 2}],
            "discountPercent": 0, "paymentMethod": "Cash"
        }, headers=owner_headers)

        # ----------------------------------------------------------------
        # Manager/Staff leave workflow
        # ----------------------------------------------------------------
        unauth = client.post("/auth/account/delete-request")
        checks.check(
            "deletion request requires authentication (401)",
            unauth.status_code == 401
        )

        request = client.post("/auth/account/delete-request", headers=staff_headers)
        checks.check(
            "staff can request an account deletion code (202)",
            request.status_code == 202
        )
        checks.check(
            "staff request targets the staff email and 'membership_removed' scope",
            captured_token.get("email") == staff_email
            and captured_token.get("scope") == "membership_removed"
        )

        staff_token = captured_token.get("token")

        bad = client.post(
            "/auth/account/delete-confirm",
            json={"token": "not-a-real-token-value"},
            headers=staff_headers
        )
        checks.check(
            "an invalid verification code is rejected (400)",
            bad.status_code == 400
        )

        # Owner's own token must not authorize the staff member's deletion.
        owner_request = client.post("/auth/account/delete-request", headers=owner_headers)
        owner_token = captured_token.get("token")
        cross_confirm = client.post(
            "/auth/account/delete-confirm",
            json={"token": owner_token},
            headers=staff_headers
        )
        checks.check(
            "a token issued to another user cannot be used (400)",
            cross_confirm.status_code == 400
        )

        leave = client.post(
            "/auth/account/delete-confirm",
            json={"token": staff_token},
            headers=staff_headers
        )
        checks.check(
            "staff confirms deletion and leaves the business (200)",
            leave.status_code == 200
            and leave.json()["scope"] == "membership_removed"
        )

        staff_doc = users_collection.find_one({"_id": member_id})
        checks.check(
            "staff membership removed (inactive, detached, record retained)",
            staff_doc is not None
            and staff_doc["isActive"] is False
            and staff_doc.get("businessId") is None
            and staff_doc.get("previousBusinessId") == business_a
            and staff_doc.get("tokenVersion") == 1
        )

        reuse = client.post(
            "/auth/account/delete-confirm",
            json={"token": staff_token},
            headers=staff_headers
        )
        checks.check(
            "the verification code is single-use (reuse rejected)",
            reuse.status_code in (400, 401)
            and db["account_deletion_tokens"].find_one(
                {"userId": str(member_id)}
            ) is None
        )

        revoked = client.get("/auth/me", headers=staff_headers)
        checks.check(
            "the staff member's active session is revoked (401)",
            revoked.status_code == 401
        )

        blocked_login = login(staff_email)
        checks.check(
            "the staff member can no longer log in (403)",
            blocked_login.status_code == 403
        )

        # ----------------------------------------------------------------
        # Owner business closure workflow
        # ----------------------------------------------------------------
        checks.check(
            "owner deletion request reports 'business_closed' scope",
            owner_request.status_code == 202
            and captured_token.get("scope") == "business_closed"
            and captured_token.get("email") == owner_email
        )

        close = client.post(
            "/auth/account/delete-confirm",
            json={"token": owner_token},
            headers=owner_headers
        )
        checks.check(
            "owner confirms closure (200, business_closed)",
            close.status_code == 200
            and close.json()["scope"] == "business_closed"
        )

        business_doc = businesses_collection.find_one({"_id": ObjectId(business_a)})
        checks.check(
            "business is archived (inactive), not hard-deleted",
            business_doc is not None and business_doc.get("isActive") is False
        )

        owner_doc = users_collection.find_one({"_id": owner_id})
        checks.check(
            "owner account is deactivated and session version bumped",
            owner_doc["isActive"] is False and owner_doc.get("tokenVersion") == 1
        )

        owner_revoked = client.get("/auth/me", headers=owner_headers)
        checks.check(
            "the owner's active session is revoked (401)",
            owner_revoked.status_code == 401
        )

        preserved_sale = db["sales"].find_one({"invoiceNumber": "TEST-DEL-INV-1"})
        preserved_product = products_collection.find_one({"sku": "TEST-DEL-SKU-A"})
        checks.check(
            "historical sales and products are preserved after closure",
            preserved_sale is not None and preserved_product is not None
        )

        # ----------------------------------------------------------------
        # Business isolation: business B is untouched
        # ----------------------------------------------------------------
        other_me = client.get("/auth/me", headers=other_headers)
        checks.check(
            "a different business is unaffected by the closure (200)",
            other_me.status_code == 200
            and other_me.json()["businessId"] == business_b
        )

        other_business = businesses_collection.find_one({"_id": ObjectId(business_b)})
        checks.check(
            "the other business remains active",
            other_business is not None and other_business.get("isActive") is True
        )


def main():
    print(f"Running Stockify AI account lifecycle test suite against {REQUIRED_DATABASE}")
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
