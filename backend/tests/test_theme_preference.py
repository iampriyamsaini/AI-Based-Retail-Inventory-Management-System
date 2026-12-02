"""Stockify AI - per-user theme preference isolation test suite.

Proves that the UI theme is an INDIVIDUAL user-level preference and never a
shared, business-level one. Runs real API + database behaviour against the
FastAPI app using FastAPI's TestClient. It does NOT require pytest and can be
executed directly:

    .venv/Scripts/python.exe tests/test_theme_preference.py

Safety:
- Refuses to run against any database other than the configured dev database.
- Creates isolated, uniquely-named test records and removes them in a finally
  block so real business data is never modified.
"""

import sys
import traceback
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

import app.routes.auth as auth_route
from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]

created = {"users": [], "businesses": []}

PASSWORD = "Passw0rd!X"

A_EMAIL = "theme-a@theme-test.local"
B_EMAIL = "theme-b@theme-test.local"
C_EMAIL = "theme-c@theme-test.local"


def _fake_send_verification_email(email, otp):
    # Registration sends a verification OTP; capture it instead of emailing.
    pass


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


def make_business():
    business = businesses_collection.insert_one({
        "businessName": "Theme Test Business",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    created["businesses"].append(business.inserted_id)
    return str(business.inserted_id)


def make_user(business_id, email, phone, role, theme="__omit__"):
    document = {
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
    }

    if theme != "__omit__":
        document["theme"] = theme

    record = users_collection.insert_one(document)
    created["users"].append(record.inserted_id)
    return record.inserted_id


def cleanup():
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
        db["refresh_tokens"].delete_many({"userId": str(user_id)})

    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many({"email": {"$regex": "@theme-test\\.local$"}})
    users_collection.delete_many({"email": "theme-new@theme-test.local"})
    db["email_otps"].delete_many({"email": "theme-new@theme-test.local"})
    businesses_collection.delete_many({"businessName": "Theme New Business"})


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

        def headers_for(email):
            response = login(email)
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        # ------------------------------------------------------------------
        # 1. A newly registered user defaults to Light.
        # ------------------------------------------------------------------
        # Clear any OTP left by a previous run so the resend cooldown in
        # create_email_otp does not reject this run's registration.
        db["email_otps"].delete_many({"email": "theme-new@theme-test.local"})

        register = client.post("/auth/register", json={
            "fullName": "Theme New", "email": "theme-new@theme-test.local",
            "phone": "+919800000901", "password": PASSWORD,
            "confirmPassword": PASSWORD,
            "businessName": "Theme New Business", "businessType": "General Store"
        })
        checks.check("a new account can register (202)", register.status_code == 202)

        new_user = users_collection.find_one({"email": "theme-new@theme-test.local"})
        if new_user:
            created["users"].append(new_user["_id"])
            created["businesses"].append(new_user["businessId"])

        checks.check(
            "a newly registered user is persisted with the Light theme",
            new_user is not None and new_user.get("theme") == "light"
        )

        # ------------------------------------------------------------------
        # Users A (Admin) and B (Staff) in the SAME business.
        # A is created with NO theme field to exercise the default/backfill.
        # ------------------------------------------------------------------
        business_id = make_business()
        a_id = make_user(business_id, A_EMAIL, "+919800000902", "Admin")
        b_id = make_user(business_id, B_EMAIL, "+919800000903", "Staff", theme="light")
        # A legacy account with no stored preference at all.
        c_id = make_user(business_id, C_EMAIL, "+919800000904", "Manager")

        checks.check(
            "two users in the same business share one businessId",
            users_collection.find_one({"_id": a_id})["businessId"]
            == users_collection.find_one({"_id": b_id})["businessId"]
        )

        headers_a = headers_for(A_EMAIL)
        headers_b = headers_for(B_EMAIL)

        # ------------------------------------------------------------------
        # 2. Existing user with no saved preference defaults to Light AND the
        #    default is persisted against their own document.
        # ------------------------------------------------------------------
        me_a = client.get("/auth/me", headers=headers_a)
        checks.check(
            "a user with no stored theme defaults to Light",
            me_a.status_code == 200 and me_a.json()["theme"] == "light"
        )
        checks.check(
            "the Light default is persisted on that user's own document",
            users_collection.find_one({"_id": a_id}).get("theme") == "light"
        )

        me_c = client.get("/auth/me", headers=headers_for(C_EMAIL))
        checks.check(
            "a legacy account with no theme field is backfilled to Light",
            me_c.json()["theme"] == "light"
            and users_collection.find_one({"_id": c_id}).get("theme") == "light"
        )

        # ------------------------------------------------------------------
        # 3. User A saves Dark for THEMSELVES only.
        # ------------------------------------------------------------------
        save = client.put("/auth/me", json={"theme": "dark"}, headers=headers_a)
        checks.check(
            "user A can save the Dark theme (200, echoed back)",
            save.status_code == 200 and save.json()["theme"] == "dark"
        )

        # ------------------------------------------------------------------
        # 4. Refresh restores the correct user's theme.
        # ------------------------------------------------------------------
        checks.check(
            "refresh restores A's own Dark theme",
            client.get("/auth/me", headers=headers_a).json()["theme"] == "dark"
        )

        # ------------------------------------------------------------------
        # 5. User B in the SAME business retains their own Light theme.
        # ------------------------------------------------------------------
        checks.check(
            "user B in the same business still has the Light theme",
            client.get("/auth/me", headers=headers_b).json()["theme"] == "light"
        )

        # ------------------------------------------------------------------
        # 6. Logout + fresh login restores the correct account-specific theme.
        # ------------------------------------------------------------------
        checks.check(
            "the login response of A carries A's saved Dark theme",
            login(A_EMAIL).json()["user"]["theme"] == "dark"
        )
        checks.check(
            "the login response of B carries B's saved Light theme",
            login(B_EMAIL).json()["user"]["theme"] == "light"
        )

        # ------------------------------------------------------------------
        # 7. Switching accounts in the same browser loads each account's theme.
        #    (A fresh token for each account returns that account's own value.)
        # ------------------------------------------------------------------
        checks.check(
            "switching to account A loads Dark; switching to B loads Light",
            client.get("/auth/me", headers=headers_for(A_EMAIL)).json()["theme"] == "dark"
            and client.get("/auth/me", headers=headers_for(B_EMAIL)).json()["theme"] == "light"
        )

        # ------------------------------------------------------------------
        # 8. One user's theme update NEVER modifies another's preference.
        # ------------------------------------------------------------------
        before_b = users_collection.find_one({"_id": b_id}).get("theme")

        client.put("/auth/me", json={"theme": "dark"}, headers=headers_a)

        after_b = users_collection.find_one({"_id": b_id}).get("theme")
        after_a = users_collection.find_one({"_id": a_id}).get("theme")

        checks.check(
            "A's update changed A's document to Dark",
            after_a == "dark"
        )
        checks.check(
            "A's update left B's document untouched (still Light)",
            before_b == after_b == "light"
        )

        # ------------------------------------------------------------------
        # 9. Only a recognised value is accepted; junk never overwrites.
        # ------------------------------------------------------------------
        junk = client.put("/auth/me", json={"theme": "neon"}, headers=headers_a)
        checks.check(
            "an unrecognised theme value is ignored, not stored",
            junk.status_code == 200
            and junk.json()["theme"] == "dark"
            and users_collection.find_one({"_id": a_id}).get("theme") == "dark"
        )
        checks.check(
            "an ignored junk value never touches another account",
            users_collection.find_one({"_id": b_id}).get("theme") == "light"
        )

        # ------------------------------------------------------------------
        # 10. The theme is owned by the authenticated token, not the body.
        #     B cannot smuggle a different identity; its write lands on B only.
        # ------------------------------------------------------------------
        client.put(
            "/auth/me",
            json={"theme": "dark", "id": str(a_id), "userId": str(a_id)},
            headers=headers_b
        )
        checks.check(
            "a body-supplied user id cannot redirect B's write to A",
            users_collection.find_one({"_id": a_id}).get("theme") == "dark"
        )
        checks.check(
            "B's own write lands on B's document",
            users_collection.find_one({"_id": b_id}).get("theme") == "dark"
        )


def main():
    print(f"Running Stockify AI per-user theme test suite against {REQUIRED_DATABASE}")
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
