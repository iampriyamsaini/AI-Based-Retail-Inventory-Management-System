"""Stockify AI - Role-based Settings access + profile picture test suite.

Runs the real API + database and verifies:
- Issue 1: the avatar is persisted/returned by the profile API (the UI reads it).
- Issue 5: Staff/Manager Settings access and backend permission enforcement
  (what each role may read and change).

    venv/Scripts/python.exe tests/test_role_access.py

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

from fastapi.testclient import TestClient

from app.database import db, verify_effective_database
from app.main import app
from app.routes import invitations as invitation_routes
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
store_settings_collection = db["store_settings"]
monthly_targets_collection = db["monthly_targets"]
invitations_collection = db["invitations"]

created = {"users": [], "businesses": []}

TEST_EMAIL_SUFFIX = "@role-access-test.local"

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


def make_business(label):
    business = businesses_collection.insert_one({
        "businessName": f"Role Test Business {label}",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    created["businesses"].append(business.inserted_id)
    return str(business.inserted_id)


def make_user(business_id, local_email, role):
    email = f"{local_email}{TEST_EMAIL_SUFFIX}"
    user = users_collection.insert_one({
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
    })
    created["users"].append(user.inserted_id)
    return {"id": str(user.inserted_id), "email": email, "role": role}


def cleanup():
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    business_ids = [str(value) for value in created["businesses"]]
    store_settings_collection.delete_many({"_id": {"$in": business_ids}})
    monthly_targets_collection.delete_many({"businessId": {"$in": business_ids}})
    invitations_collection.delete_many({"businessId": {"$in": business_ids}})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})
    users_collection.delete_many(
        {"email": {"$regex": "@role-access-test\\.local$"}}
    )


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:
        invitation_routes.send_invitation_email = lambda *args, **kwargs: None

        def login(email):
            return client.post(
                "/auth/login",
                json={"email": email, "password": PASSWORD}
            )

        def auth_headers(email):
            response = login(email)
            token = response.json().get("access_token")
            return {"Authorization": f"Bearer {token}"}

        business_a = make_business("A")
        business_b = make_business("B")

        admin_a = make_user(business_a, "admin_a", "Admin")
        mgr_a = make_user(business_a, "mgr_a", "Manager")
        staff_a = make_user(business_a, "staff_a", "Staff")
        target_a = make_user(business_a, "target_a", "Staff")
        admin_b = make_user(business_b, "admin_b", "Admin")

        admin_a_h = auth_headers(admin_a["email"])
        mgr_a_h = auth_headers(mgr_a["email"])
        staff_a_h = auth_headers(staff_a["email"])
        admin_b_h = auth_headers(admin_b["email"])

        # ------------------------------------------------------------
        # Issue 5 - GET /users/ (Team Members listing)
        # ------------------------------------------------------------
        admin_list = client.get("/users/", headers=admin_a_h)
        checks.check(
            "Admin can list team members (200)",
            admin_list.status_code == 200
            and any(u["email"] == mgr_a["email"] for u in admin_list.json())
        )

        mgr_list = client.get("/users/", headers=mgr_a_h)
        checks.check(
            "Manager can list team members (200)",
            mgr_list.status_code == 200
            and any(u["email"] == staff_a["email"] for u in mgr_list.json())
        )

        staff_list = client.get("/users/", headers=staff_a_h)
        checks.check(
            "Staff cannot list team members (403)",
            staff_list.status_code == 403
        )

        b_list = client.get("/users/", headers=admin_b_h)
        checks.check(
            "business B's user list is isolated from business A",
            b_list.status_code == 200
            and all(
                u["email"] != mgr_a["email"] and u["email"] != staff_a["email"]
                for u in b_list.json()
            )
        )

        # ------------------------------------------------------------
        # Issue 5 - privileged user mutations stay Admin-only
        # ------------------------------------------------------------
        mgr_role_change = client.patch(
            f"/users/{target_a['id']}/role",
            json={"role": "Manager"},
            headers=mgr_a_h
        )
        checks.check(
            "Manager cannot change a user's role (403 - RBAC preserved)",
            mgr_role_change.status_code == 403
        )

        mgr_status_change = client.patch(
            f"/users/{target_a['id']}/status",
            json={"isActive": False},
            headers=mgr_a_h
        )
        checks.check(
            "Manager cannot deactivate a user (403 - RBAC preserved)",
            mgr_status_change.status_code == 403
        )

        admin_role_change = client.patch(
            f"/users/{target_a['id']}/role",
            json={"role": "Manager"},
            headers=admin_a_h
        )
        checks.check(
            "Admin can still change a user's role (200)",
            admin_role_change.status_code == 200
        )

        # ------------------------------------------------------------
        # Issue 5 - Settings API permissions
        # ------------------------------------------------------------
        checks.check(
            "Manager can read store settings (200)",
            client.get("/settings/store", headers=mgr_a_h).status_code == 200
        )
        checks.check(
            "Manager cannot change store settings (403)",
            client.put(
                "/settings/store",
                json={"taxRate": 12},
                headers=mgr_a_h
            ).status_code == 403
        )
        checks.check(
            "Staff cannot change store settings (403)",
            client.put(
                "/settings/store",
                json={"taxRate": 12},
                headers=staff_a_h
            ).status_code == 403
        )
        brand_update = client.put(
            "/settings/store",
            json={
                "name": "Role Test Business A",
                "logoUrl": "/uploads/role-access-business-a.png",
                "address": "Business A address"
            },
            headers=admin_a_h
        )
        checks.check(
            "Admin can save the business logo and invoice profile",
            brand_update.status_code == 200
            and brand_update.json().get("logoUrl")
            == "/uploads/role-access-business-a.png"
            and brand_update.json().get("address") == "Business A address"
        )
        manager_store = client.get("/settings/store", headers=mgr_a_h)
        other_business_store = client.get("/settings/store", headers=admin_b_h)
        checks.check(
            "business profile and logo are isolated by authenticated business",
            manager_store.status_code == 200
            and manager_store.json().get("logoUrl")
            == "/uploads/role-access-business-a.png"
            and other_business_store.status_code == 200
            and other_business_store.json().get("logoUrl") !=
            "/uploads/role-access-business-a.png"
        )

        checks.check(
            "Manager can read monthly targets (200)",
            client.get(
                "/settings/monthly-targets", headers=mgr_a_h
            ).status_code == 200
        )
        checks.check(
            "Manager cannot set the monthly revenue target (403)",
            client.put(
                "/settings/monthly-targets/2026-03",
                json={"target": 50000},
                headers=mgr_a_h
            ).status_code == 403
        )
        checks.check(
            "Staff cannot read monthly targets (403)",
            client.get(
                "/settings/monthly-targets", headers=staff_a_h
            ).status_code == 403
        )
        checks.check(
            "Admin can set the monthly revenue target (200)",
            client.put(
                "/settings/monthly-targets/2026-03",
                json={"target": 75000},
                headers=admin_a_h
            ).status_code == 200
        )

        # ------------------------------------------------------------
        # Managers can manage invitations within their own business.
        # ------------------------------------------------------------
        checks.check(
            "Manager can list invitations (200)",
            client.get("/invitations/", headers=mgr_a_h).status_code == 200
        )
        checks.check(
            "Admin can list invitations (200)",
            client.get("/invitations/", headers=admin_a_h).status_code == 200
        )
        manager_invite = client.post(
            "/invitations/",
            json={
                "email": f"manager-invite-{datetime.utcnow().timestamp()}@role-access-test.local",
                "role": "Staff"
            },
            headers=mgr_a_h
        )
        checks.check(
            "Manager can invite a member (201)",
            manager_invite.status_code == 201
        )
        if manager_invite.status_code == 201:
            manager_invitation_id = manager_invite.json()["invitation"]["id"]
            checks.check(
                "Manager can resend an invitation",
                client.post(
                    f"/invitations/{manager_invitation_id}/resend",
                    headers=mgr_a_h
                ).status_code == 200
            )
            checks.check(
                "Manager can revoke an invitation",
                client.delete(
                    f"/invitations/{manager_invitation_id}",
                    headers=mgr_a_h
                ).status_code == 200
            )
        checks.check(
            "Staff cannot create invitations (403)",
            client.post(
                "/invitations/",
                json={
                    "email": f"staff-invite-{datetime.utcnow().timestamp()}@role-access-test.local",
                    "role": "Staff"
                },
                headers=staff_a_h
            ).status_code == 403
        )
        checks.check(
            "Business B cannot see Business A invitations",
            client.get("/invitations/", headers=admin_b_h).status_code == 200
            and client.get("/invitations/", headers=admin_b_h).json() == []
        )

        # ------------------------------------------------------------
        # Issue 1 - Avatar persists through the profile API
        # ------------------------------------------------------------
        avatar_url = "/uploads/avatars/role-test.png"
        avatar_update = client.put(
            "/auth/me",
            json={"avatarUrl": avatar_url},
            headers=admin_a_h
        )
        checks.check(
            "profile update accepts and returns the avatar URL",
            avatar_update.status_code == 200
            and avatar_update.json().get("avatarUrl") == avatar_url
        )

        me_after = client.get("/auth/me", headers=admin_a_h)
        checks.check(
            "avatar URL is persisted and returned by /auth/me",
            me_after.status_code == 200
            and me_after.json().get("avatarUrl") == avatar_url
        )

        cleared = client.put(
            "/auth/me",
            json={"avatarUrl": ""},
            headers=admin_a_h
        )
        checks.check(
            "an empty avatar URL is accepted (graceful fallback path)",
            cleared.status_code == 200
            and cleared.json().get("avatarUrl") == ""
        )

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")
    print("RESULT: " + ("ALL CHECKS PASSED" if checks.failed == 0 else "FAILURES DETECTED"))
    return checks.failed == 0


if __name__ == "__main__":
    try:
        success = run_suite()
    finally:
        cleanup()
    sys.exit(0 if success else 1)
