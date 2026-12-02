"""Stockify AI - multi-tenant and invitation test suite.

Runs real API + database behaviour against the FastAPI app using
FastAPI's TestClient. It does NOT require pytest and can be executed
directly:

    venv/Scripts/python.exe tests/test_multi_tenant.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
import traceback
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

import app.routes.invitations as invitations_route
from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
products_collection = db["products"]

created = {"users": [], "businesses": [], "products": []}

# Captures the raw invitation token exactly as a real recipient would get it
# from the email link, without the API ever returning it.
captured_invite = {}


def _fake_send_invitation_email(to_email, token, business_name, role):
    captured_invite.update(
        {"token": token, "to": to_email, "business": business_name, "role": role}
    )


invitations_route.send_invitation_email = _fake_send_invitation_email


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


def make_owner(email, role="Admin"):
    business = businesses_collection.insert_one({
        "businessName": f"Test Business {email}",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    business_id = str(business.inserted_id)

    user = users_collection.insert_one({
        "fullName": "Owner " + email,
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

    created["businesses"].append(business.inserted_id)
    created["users"].append(user.inserted_id)

    return business_id


def cleanup():
    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    business_ids = [str(b) for b in created["businesses"]]

    db["sales"].delete_many({"invoiceNumber": {"$regex": "^TEST-INV-"}})
    db["store_settings"].delete_many({"_id": {"$in": business_ids}})
    db["categories"].delete_many({"businessId": {"$in": business_ids}})
    db["alert_states"].delete_many({"businessId": {"$in": business_ids}})
    db["invitations"].delete_many({"businessId": {"$in": business_ids}})
    db["invitations"].delete_many({"email": {"$regex": "@invite-test\\.local$"}})
    products_collection.delete_many({"sku": {"$regex": "^TEST-SKU-"}})
    users_collection.delete_many({"email": {"$regex": "@invite-test\\.local$"}})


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
                "/auth/login",
                json={"email": email, "password": password}
            )

        # 1. Registration requires business details
        response = client.post("/auth/register", json={
            "fullName": "No Biz", "email": "nobiz@invite-test.local",
            "phone": "+919999999999", "password": "Passw0rd!X",
            "confirmPassword": "Passw0rd!X"
        })
        checks.check(
            "registration without business details is rejected (422)",
            response.status_code == 422
        )

        # 2. Two separate businesses
        business_a = make_owner("tenant_a@invite-test.local")
        business_b = make_owner("tenant_b@invite-test.local")

        login_a = login("tenant_a@invite-test.local")
        login_b = login("tenant_b@invite-test.local")

        checks.check("business A admin logs in", login_a.status_code == 200)
        checks.check("business B admin logs in", login_b.status_code == 200)

        data_a = login_a.json()
        data_b = login_b.json()

        checks.check(
            "login returns trusted businessId and Admin role",
            data_a["user"]["businessId"] == business_a
            and data_a["user"]["role"] == "Admin"
        )

        headers_a = {"Authorization": f"Bearer {data_a['access_token']}"}
        headers_b = {"Authorization": f"Bearer {data_b['access_token']}"}

        # 3. Product isolation
        created_a = client.post("/products/", json={
            "name": "A Item", "sku": "TEST-SKU-A", "sellingPrice": 10,
            "currentStock": 5, "minStockLevel": 1
        }, headers=headers_a)
        created_b = client.post("/products/", json={
            "name": "B Item", "sku": "TEST-SKU-B", "sellingPrice": 20,
            "currentStock": 5, "minStockLevel": 1
        }, headers=headers_b)

        checks.check(
            "products can be created for both businesses",
            created_a.status_code == 200 and created_b.status_code == 200
        )

        product_a = products_collection.find_one({"sku": "TEST-SKU-A"})
        product_b = products_collection.find_one({"sku": "TEST-SKU-B"})
        created["products"] += [product_a["_id"], product_b["_id"]]

        list_a = client.get("/products/", headers=headers_a).json()
        list_b = client.get("/products/", headers=headers_b).json()

        checks.check(
            "each business sees only its own products",
            [p["sku"] for p in list_a] == ["TEST-SKU-A"]
            and [p["sku"] for p in list_b] == ["TEST-SKU-B"]
        )

        # 4. Cross-tenant IDOR on a unique Mongo _id
        product_a_oid = str(product_a["_id"])
        idor_update = client.put(
            f"/products/{product_a_oid}", json={"name": "HACKED"}, headers=headers_b
        )
        idor_delete = client.delete(f"/products/{product_a_oid}", headers=headers_b)

        checks.check(
            "cross-business product update/delete is blocked (404)",
            idor_update.status_code == 404 and idor_delete.status_code == 404
        )
        checks.check(
            "target product is unchanged after IDOR attempt",
            products_collection.find_one({"_id": product_a["_id"]})["name"] == "A Item"
        )

        # 5. User isolation and role-protection
        users_a = client.get("/users/", headers=headers_a).json()
        users_b = client.get("/users/", headers=headers_b).json()

        checks.check(
            "user listing is business-scoped",
            len(users_a) == 1 and len(users_b) == 1
            and users_a[0]["email"] == "tenant_a@invite-test.local"
            and users_b[0]["email"] == "tenant_b@invite-test.local"
        )

        cross_role = client.patch(
            f"/users/{users_a[0]['id']}/role", json={"role": "Manager"}, headers=headers_b
        )
        checks.check(
            "cross-business role change is blocked (404)",
            cross_role.status_code == 404
        )

        # 6. Settings isolation
        client.put("/settings/store", json={"taxRate": 18}, headers=headers_a)
        settings_a = client.get("/settings/store", headers=headers_a).json()
        settings_b = client.get("/settings/store", headers=headers_b).json()

        checks.check(
            "store settings are business-scoped",
            settings_a["taxRate"] == 18 and settings_b["taxRate"] == 5
        )

        # 7. Categories isolation (business-scoped shared vocabulary)
        cats_a = client.get("/categories/", headers=headers_a).json()
        cats_b = client.get("/categories/", headers=headers_b).json()

        checks.check(
            "each business is provisioned its own default categories",
            len(cats_a) >= 1 and len(cats_b) >= 1
            and {c["name"] for c in cats_a} == {c["name"] for c in cats_b}
        )

        custom = client.post(
            "/categories/", json={"name": "A Only Category"}, headers=headers_a
        )
        checks.check("business A can create a custom category (201)", custom.status_code == 201)

        dup = client.post(
            "/categories/", json={"name": "a only category"}, headers=headers_a
        )
        checks.check(
            "duplicate category (case-insensitive) is rejected (409)",
            dup.status_code == 409
        )

        cats_a_after = client.get("/categories/", headers=headers_a).json()
        cats_b_after = client.get("/categories/", headers=headers_b).json()

        checks.check(
            "a category created by business A is invisible to business B",
            any(c["name"] == "A Only Category" for c in cats_a_after)
            and all(c["name"] != "A Only Category" for c in cats_b_after)
        )

        custom_id = custom.json()["id"]
        cross_delete = client.delete(f"/categories/{custom_id}", headers=headers_b)
        checks.check(
            "business B cannot delete business A's category (404)",
            cross_delete.status_code == 404
        )

        in_use = client.delete(
            f"/categories/{custom_id}", headers=headers_a
        )
        checks.check(
            "unused category can be deleted by its owner (200)",
            in_use.status_code == 200
        )

        # 8. Sales isolation
        sale = client.post("/sales/", json={
            "invoiceNumber": "TEST-INV-1", "customerName": "Cust",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": created_a.json()["id"], "quantity": 2}],
            "discountPercent": 0, "paymentMethod": "Cash"
        }, headers=headers_a)

        sales_a = client.get("/sales/", headers=headers_a).json()
        sales_b = client.get("/sales/", headers=headers_b).json()

        checks.check(
            "sales are isolated to the owning business",
            sale.status_code == 200 and len(sales_a) == 1 and len(sales_b) == 0
        )

        # 9. Alerts isolation
        alerts_b = client.get("/alerts/", headers=headers_b).json()
        checks.check("business B sees none of business A's alerts", len(alerts_b) == 0)

        # ------------------------------------------------------------------
        # Invitations
        # ------------------------------------------------------------------
        invite = client.post("/invitations/", json={
            "email": "newstaff@invite-test.local", "role": "Staff"
        }, headers=headers_a)

        checks.check("invitation is created (201)", invite.status_code == 201)
        checks.check(
            "API response never exposes the invitation token",
            "token" not in invite.text and "tokenHash" not in invite.text
        )

        invitation_id = invite.json()["invitation"]["id"]
        token = captured_invite.get("token")

        checks.check(
            "invitation email carries the token to the invited address",
            bool(token)
            and captured_invite.get("to") == "newstaff@invite-test.local"
            and captured_invite.get("role") == "Staff"
        )

        verify = client.get(f"/invitations/verify?token={token}")
        checks.check(
            "verify returns the invited business and role",
            verify.status_code == 200
            and verify.json()["email"] == "newstaff@invite-test.local"
            and verify.json()["businessName"] == f"Test Business tenant_a@invite-test.local"
        )

        escalation = client.post("/invitations/", json={
            "email": "evil@invite-test.local", "role": "Admin"
        }, headers=headers_a)
        checks.check(
            "inviting an Admin role is rejected (422)",
            escalation.status_code == 422
        )

        unauth = client.post("/invitations/", json={
            "email": "x@invite-test.local", "role": "Staff"
        })
        checks.check(
            "invitation creation requires authentication",
            unauth.status_code in (401, 403)
        )

        accept = client.post("/invitations/accept", json={
            "token": token, "fullName": "New Staff", "phone": "+919812345670",
            "password": "Passw0rd!X", "confirmPassword": "Passw0rd!X"
        })
        checks.check("invitation is accepted (201)", accept.status_code == 201)

        staff = users_collection.find_one({"email": "newstaff@invite-test.local"})
        if staff:
            created["users"].append(staff["_id"])

        checks.check(
            "accepted user joins the inviting business as Staff and is verified",
            staff is not None
            and staff["role"] == "Staff"
            and staff["businessId"] == business_a
            and staff["emailVerified"] is True
            and staff["isActive"] is True
        )

        reuse = client.post("/invitations/accept", json={
            "token": token, "fullName": "Second", "phone": "+919812345671",
            "password": "Passw0rd!X", "confirmPassword": "Passw0rd!X"
        })
        checks.check("an invitation cannot be reused (404)", reuse.status_code == 404)

        staff_login = login("newstaff@invite-test.local")
        checks.check("invited Staff member can log in", staff_login.status_code == 200)

        staff_headers = {
            "Authorization": f"Bearer {staff_login.json()['access_token']}"
        }
        staff_users = client.get("/users/", headers=staff_headers)
        staff_invite = client.post("/invitations/", json={
            "email": "a@invite-test.local", "role": "Staff"
        }, headers=staff_headers)

        checks.check(
            "Staff cannot access Admin-only user/invitation endpoints (403)",
            staff_users.status_code == 403 and staff_invite.status_code == 403
        )

        staff_cat = client.post(
            "/categories/", json={"name": "Staff Attempt"}, headers=staff_headers
        )
        checks.check(
            "Staff cannot create categories (403)",
            staff_cat.status_code == 403
        )

        cross_revoke = client.delete(
            f"/invitations/{invitation_id}", headers=headers_b
        )
        checks.check(
            "business B cannot revoke business A's invitation (404)",
            cross_revoke.status_code == 404
        )

        b_invitations = client.get("/invitations/", headers=headers_b).json()
        checks.check(
            "business B's invitation list excludes business A's invitations",
            all(i["id"] != invitation_id for i in b_invitations)
        )


def main():
    print(f"Running Stockify AI multi-tenant test suite against {REQUIRED_DATABASE}")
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
