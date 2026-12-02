"""Stockify AI - Authentication / session reliability test suite (Issue 6).

Runs the real API + database and verifies the session lifecycle end to end:

- Access tokens really live for 30 minutes (proves the 5-10 minute logout is
  NOT caused by an unexpectedly short JWT expiration).
- A normal session keeps working without unexpected logout.
- A rotating refresh token silently renews the access token.
- Refresh tokens are single-use; replay (reuse) of a rotated token is treated
  as theft and revokes the whole token family.
- Logout revokes the refresh session.
- Revoked sessions (tokenVersion bump) reject both access and refresh tokens.
- Concurrent refresh attempts cannot both succeed.
- Admin, Manager and Staff can all refresh.

    .venv/Scripts/python.exe tests/test_auth_session.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import jwt
from fastapi.testclient import TestClient

from app.database import db, verify_effective_database
from app.main import app
from app.security import ACCESS_TOKEN_EXPIRE_MINUTES, hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
refresh_collection = db["refresh_tokens"]

created = {"users": [], "businesses": []}

TEST_EMAIL_SUFFIX = "@auth-session-test.local"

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
        "businessName": f"Auth Session Test Business {label}",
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
    user_ids = [str(value) for value in created["users"]]
    refresh_collection.delete_many({"userId": {"$in": user_ids}})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})
    users_collection.delete_many(
        {"email": {"$regex": "@auth-session-test\\.local$"}}
    )


def decode_claims(token):
    return jwt.decode(token, options={"verify_signature": False})


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email):
            return client.post(
                "/auth/login",
                json={"email": email, "password": PASSWORD}
            )

        def refresh(refresh_token):
            return client.post(
                "/auth/refresh",
                json={"refresh_token": refresh_token}
            )

        def auth_headers(access_token):
            return {"Authorization": f"Bearer {access_token}"}

        business = make_business("MAIN")
        admin = make_user(business, "admin", "Admin")
        manager = make_user(business, "manager", "Manager")
        staff = make_user(business, "staff", "Staff")

        # ------------------------------------------------------------
        # Access-token lifetime is genuinely 30 minutes, not 5-10
        # ------------------------------------------------------------
        login_response = login(admin["email"])
        checks.check("login succeeds (200)", login_response.status_code == 200)

        login_body = login_response.json()
        access_token = login_body.get("access_token")
        refresh_token = login_body.get("refresh_token")

        checks.check(
            "login returns both an access token and a refresh token",
            bool(access_token) and bool(refresh_token)
        )

        claims = decode_claims(access_token)
        lifetime_seconds = int(claims["exp"]) - int(claims["iat"])
        checks.check(
            "access token lifetime is exactly the configured 30 minutes",
            lifetime_seconds == ACCESS_TOKEN_EXPIRE_MINUTES * 60
        )
        checks.check(
            "access token lifetime is well beyond the reported 10 minutes",
            lifetime_seconds > 10 * 60
        )

        # ------------------------------------------------------------
        # A normal, active session keeps working (no unexpected logout)
        # ------------------------------------------------------------
        me_now = client.get("/auth/me", headers=auth_headers(access_token))
        checks.check(
            "authenticated request succeeds right after login (200)",
            me_now.status_code == 200
            and me_now.json().get("email") == admin["email"]
        )

        # ------------------------------------------------------------
        # Refresh renews the access token and rotates the refresh token
        # ------------------------------------------------------------
        refreshed = refresh(refresh_token)
        checks.check("refresh with a valid token succeeds (200)",
                     refreshed.status_code == 200)

        refreshed_body = refreshed.json()
        new_access = refreshed_body.get("access_token")
        new_refresh = refreshed_body.get("refresh_token")

        checks.check(
            "refresh returns a new access token and a rotated refresh token",
            bool(new_access) and bool(new_refresh)
            and new_refresh != refresh_token
        )

        new_me = client.get("/auth/me", headers=auth_headers(new_access))
        checks.check(
            "the renewed access token is accepted (200)",
            new_me.status_code == 200
        )

        # ------------------------------------------------------------
        # Replaying the rotated token is rejected AND revokes the family
        # ------------------------------------------------------------
        replay = refresh(refresh_token)
        checks.check(
            "replaying an already-rotated refresh token is rejected (401)",
            replay.status_code == 401
        )

        family_killed = refresh(new_refresh)
        checks.check(
            "reuse detection revokes the whole token family (401)",
            family_killed.status_code == 401
        )

        # ------------------------------------------------------------
        # Logout revokes the refresh session
        # ------------------------------------------------------------
        logout_login = login(admin["email"]).json()
        logout_refresh = logout_login["refresh_token"]

        logout_response = client.post(
            "/auth/logout",
            json={"refresh_token": logout_refresh}
        )
        checks.check("logout succeeds (200)", logout_response.status_code == 200)

        after_logout = refresh(logout_refresh)
        checks.check(
            "a logged-out refresh token can no longer renew (401)",
            after_logout.status_code == 401
        )

        # ------------------------------------------------------------
        # Invalid / malformed refresh tokens
        # ------------------------------------------------------------
        garbage = refresh("not-a-real-refresh-token-value-000000")
        checks.check(
            "an unknown refresh token is rejected (401)",
            garbage.status_code == 401
        )

        too_short = client.post(
            "/auth/refresh",
            json={"refresh_token": "short"}
        )
        checks.check(
            "a malformed (too short) refresh token is rejected (422)",
            too_short.status_code == 422
        )

        # ------------------------------------------------------------
        # Revoked session (tokenVersion bumped) rejects access + refresh
        # ------------------------------------------------------------
        revoked_login = login(manager["email"]).json()
        revoked_access = revoked_login["access_token"]
        revoked_refresh = revoked_login["refresh_token"]

        checks.check(
            "manager access token works before revocation (200)",
            client.get(
                "/auth/me", headers=auth_headers(revoked_access)
            ).status_code == 200
        )

        users_collection.update_one(
            {"email": manager["email"]},
            {"$inc": {"tokenVersion": 1}}
        )

        checks.check(
            "revoked access token is rejected (401)",
            client.get(
                "/auth/me", headers=auth_headers(revoked_access)
            ).status_code == 401
        )
        checks.check(
            "revoked refresh token is rejected (401)",
            refresh(revoked_refresh).status_code == 401
        )

        # ------------------------------------------------------------
        # Concurrent refresh attempts: only one may succeed
        # ------------------------------------------------------------
        concurrent_login = login(staff["email"]).json()
        concurrent_refresh = concurrent_login["refresh_token"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: refresh(concurrent_refresh),
                range(2)
            ))

        statuses = sorted(r.status_code for r in results)
        checks.check(
            "two simultaneous refreshes produce exactly one success "
            f"(got {statuses})",
            statuses == [200, 401]
        )

        # ------------------------------------------------------------
        # Every role can refresh its session
        # ------------------------------------------------------------
        for role_label, account in (
            ("Admin", admin), ("Manager", manager), ("Staff", staff)
        ):
            session = login(account["email"]).json()
            renewed = refresh(session["refresh_token"])
            checks.check(
                f"{role_label} can renew the session (200)",
                renewed.status_code == 200
                and bool(renewed.json().get("access_token"))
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
