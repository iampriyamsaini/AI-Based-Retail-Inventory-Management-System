"""Stockify AI - Forgot Password / Reset Password + Change Password test suite.

Runs the real API + MongoDB (never a mock) and verifies the two new auth
features end to end:

Forgot password / reset
- The initial submission returns ONE generic response for registered and
  unregistered emails (no enumeration).
- An OTP is sent only to a registered, eligible account (Brevo delivery is
  replaced by an in-process capture so no real email leaves the machine).
- OTP expiry, single-use and the 5-attempt limit.
- The shared rolling-24h OTP delivery limit (max 3 per email, initial requests
  and resends share ONE counter) with atomic, concurrency-safe enforcement,
  accurate remaining time, consistent behaviour for registered and unregistered
  addresses and no slot consumed by a failed delivery.
- Resending invalidates the previous OTP and does not reset the attempt limit.
- The recovery proof is single-use, expiring and bound to one account.
- A successful reset invalidates the old password and every existing session.
- The 15-day restriction starts only after a successful reset, is reported
  only after OTP verification, and is enforced atomically at the final write
  (concurrent resets cannot both succeed).

Change password
- Current-password check, match check, "must differ" check, policy.
- On success every session (including the current one) is invalidated and only
  the new password works.

    .venv/Scripts/python.exe tests/test_password_reset.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named records and removes them in a finally block
  so real business data is never modified.
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from app.database import db, verify_effective_database
from app.main import app
from app.routes import auth as auth_route
from app.password_reset import (
    MAX_OTP_DELIVERIES,
    OTP_DELIVERY_WINDOW_HOURS,
    apply_password_reset,
    consume_recovery_proof,
    format_remaining,
    issue_recovery_proof,
    release_otp_delivery,
    reserve_otp_delivery,
    restriction_state,
)
from app.password_change import (
    MAX_PASSWORD_CHANGES,
    PASSWORD_CHANGE_WINDOW_DAYS,
    apply_password_change,
    format_change_remaining,
    password_change_limit_message,
    password_change_state,
)
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
refresh_collection = db["refresh_tokens"]
reset_requests_collection = db["password_reset_requests"]
reset_proofs_collection = db["password_reset_proofs"]
reset_deliveries_collection = db["password_reset_deliveries"]

TEST_EMAIL_SUFFIX = "@pwreset-test.local"

OLD_PASSWORD = "OldPassw0rd!"
NEW_PASSWORD = "NewPassw0rd!"
WEAK_PASSWORD = "weakpassword"

# The two security-footer paragraphs that EVERY password-change / reset
# notification must carry, in this order, in BOTH the HTML and plain-text
# bodies. Kept verbatim so the regression tests pin the exact wording.
SECURITY_PARA_ONE = "If you made this change, no further action is needed."
SECURITY_PARA_TWO = (
    "If you did NOT make this change, someone may have access to your account. "
    "Please secure your account immediately by resetting your password, and "
    "contact support."
)


def flat(body):
    """Collapse an email body's whitespace so wrapped lines compare as one."""
    return " ".join((body or "").split())


def has_security_footer(body):
    """True when both footer paragraphs appear, in order, in one email body."""
    text = flat(body)
    first = text.find(SECURITY_PARA_ONE)
    second = text.find(SECURITY_PARA_TWO)
    return first != -1 and second != -1 and first < second


created = {"users": [], "businesses": []}
sent_emails = []
security_emails = []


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


def make_business(label, business_timezone=None):
    business = businesses_collection.insert_one({
        "businessName": f"Password Reset Test Business {label}",
        "businessType": "General Store",
        "timezone": business_timezone,
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    created["businesses"].append(business.inserted_id)
    return str(business.inserted_id)


def make_user(business_id, local_email, role="Admin"):
    email = f"{local_email}{TEST_EMAIL_SUFFIX}"
    user = users_collection.insert_one({
        "fullName": f"{role} {local_email}",
        "email": email,
        "phone": email,
        "phoneNormalized": email,
        "passwordHash": hash_password(OLD_PASSWORD),
        "role": role,
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "tokenVersion": 0,
        "createdAt": datetime.utcnow(),
    })
    created["users"].append(user.inserted_id)
    return {"id": user.inserted_id, "email": email, "role": role}


def user_doc(user):
    return users_collection.find_one({"_id": user["id"]})


def reset_record(user):
    return reset_requests_collection.find_one({"userId": str(user["id"])})


def cleanup():
    user_ids = [str(value) for value in created["users"]]

    refresh_collection.delete_many({"userId": {"$in": user_ids}})
    reset_requests_collection.delete_many({"userId": {"$in": user_ids}})
    reset_proofs_collection.delete_many({"userId": {"$in": user_ids}})
    # Every test address uses this suffix (registered fixtures and the
    # intentionally-unregistered ones alike), so this covers them all.
    reset_deliveries_collection.delete_many(
        {"identifier": {"$regex": "@pwreset-test\\.local$"}}
    )

    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many({"email": {"$regex": "@pwreset-test\\.local$"}})


def fake_send_password_reset_email(email, otp):
    """Capture the reset OTP in-process instead of calling Brevo."""
    sent_emails.append({"email": email, "otp": otp})


def fake_send_email(to_email, subject, html_content, text_content):
    """Capture any email sent through the real Brevo transport wrapper.

    The security-notification helper is left UN-patched so its real template is
    exercised end to end; only the network call is captured here.
    """
    security_emails.append({
        "to": to_email,
        "subject": subject,
        "html": html_content,
        "text": text_content,
    })


def security_notices_for(email):
    return [message for message in security_emails if message["to"] == email]


def last_otp_for(email):
    for record in reversed(sent_emails):
        if record["email"] == email:
            return record["otp"]
    return None


def emails_sent_to(email):
    return [record for record in sent_emails if record["email"] == email]


def delivery_count(email):
    record = reset_deliveries_collection.find_one({"identifier": email})
    return len(record.get("deliveries", [])) if record else 0


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    # Never send a real email during the suite.
    auth_route.send_password_reset_email = fake_send_password_reset_email
    # Capture (but still execute) the security notification template.
    auth_route.send_email = fake_send_email

    with TestClient(app) as client:

        def login(email, password=OLD_PASSWORD):
            return client.post(
                "/auth/login", json={"email": email, "password": password}
            )

        def auth_headers(token):
            return {"Authorization": f"Bearer {token}"}

        def forgot(email):
            return client.post("/auth/forgot-password", json={"email": email})

        def verify(email, otp):
            return client.post(
                "/auth/reset/verify-otp", json={"email": email, "otp": otp}
            )

        def resend(email):
            return client.post("/auth/reset/resend-otp", json={"email": email})

        def reset_password(email, proof, new_password):
            return client.post("/auth/reset-password", json={
                "email": email,
                "recoveryToken": proof,
                "newPassword": new_password,
                "confirmPassword": new_password,
            })

        business = make_business("MAIN")
        main = make_user(business, "main")
        change_user = make_user(business, "change")
        restrict_user = make_user(business, "restrict")
        concurrent_user = make_user(business, "concurrent")
        iso_a = make_user(business, "iso-a", role="Manager")
        iso_b = make_user(business, "iso-b")
        misc = make_user(business, "misc")
        expiry_user = make_user(business, "expiry")
        single_user = make_user(business, "single")
        attempts_user = make_user(business, "attempts")
        resend_user = make_user(business, "resend")
        limit_user = make_user(business, "limit")
        fail_user = make_user(business, "fail")

        # ------------------------------------------------------------
        # 1. No enumeration: identical generic response + status
        # ------------------------------------------------------------
        registered_before = len(sent_emails)
        registered_response = forgot(main["email"])
        unregistered_response = forgot("nobody-at-all@pwreset-test.local")

        checks.check(
            "registered submission returns 202",
            registered_response.status_code == 202
        )
        checks.check(
            "unregistered submission returns the SAME 202",
            unregistered_response.status_code == 202
        )
        checks.check(
            "registered and unregistered bodies are byte-identical",
            registered_response.json() == unregistered_response.json()
        )
        checks.check(
            "the generic message is exactly the required wording",
            registered_response.json().get("message")
            == auth_route.GENERIC_FORGOT_MESSAGE
        )
        checks.check(
            "an OTP IS sent to the registered account",
            len(sent_emails) == registered_before + 1
        )
        checks.check(
            "NO OTP is sent to the unregistered address",
            last_otp_for("nobody-at-all@pwreset-test.local") is None
        )

        # ------------------------------------------------------------
        # 2. Happy path: verify -> proof -> reset
        # ------------------------------------------------------------
        otp = last_otp_for(main["email"])
        checks.check("the captured OTP is 6 digits", bool(otp) and otp.isdigit())

        # A session created before the reset must be invalidated by it.
        pre_session = login(main["email"]).json()

        wrong = verify(main["email"], "000000")
        checks.check("a wrong OTP is rejected (400)", wrong.status_code == 400)

        verified = verify(main["email"], otp)
        checks.check("the correct OTP verifies (200)", verified.status_code == 200)
        proof = verified.json().get("recoveryToken")
        checks.check("verification issues a recovery token", bool(proof))
        checks.check(
            "the account is not reported as restricted",
            verified.json().get("restricted") is False
        )

        reset_response = reset_password(main["email"], proof, NEW_PASSWORD)
        checks.check("reset succeeds (200)", reset_response.status_code == 200)

        checks.check(
            "the new password works for login",
            login(main["email"], NEW_PASSWORD).status_code == 200
        )
        checks.check(
            "the OLD password is rejected after reset",
            login(main["email"], OLD_PASSWORD).status_code == 401
        )
        checks.check(
            "every pre-reset access token is invalidated (401)",
            client.get(
                "/auth/me",
                headers=auth_headers(pre_session["access_token"])
            ).status_code == 401
        )
        checks.check(
            "every pre-reset refresh token is invalidated (401)",
            client.post(
                "/auth/refresh",
                json={"refresh_token": pre_session["refresh_token"]}
            ).status_code == 401
        )
        checks.check(
            "the reset did not auto-login the user",
            "access_token" not in reset_response.json()
        )
        checks.check(
            "the reset stamped lastPasswordResetAt",
            user_doc(main) is not None
            and user_doc(main).get("lastPasswordResetAt") is not None
        )
        checks.check(
            "the reset did not change the business, role or ownership",
            user_doc(main).get("businessId") == business
            and user_doc(main).get("role") == "Admin"
        )

        # ------------------------------------------------------------
        # 3. Restriction: starts only after a successful reset
        # ------------------------------------------------------------
        restricted_forgot = forgot(main["email"])
        checks.check(
            "a restricted account still gets the generic response",
            restricted_forgot.status_code == 202
            and restricted_forgot.json().get("message")
            == auth_route.GENERIC_FORGOT_MESSAGE
        )
        restricted_otp = last_otp_for(main["email"])
        checks.check(
            "the restricted account still receives an ownership OTP",
            bool(restricted_otp)
        )

        restricted_verify = verify(main["email"], restricted_otp)
        checks.check(
            "OTP verification succeeds (ownership proven) (200)",
            restricted_verify.status_code == 200
        )
        checks.check(
            "the account is now reported as restricted",
            restricted_verify.json().get("restricted") is True
        )
        checks.check(
            "no recovery token is issued to a restricted account",
            not restricted_verify.json().get("recoveryToken")
        )
        remaining = restricted_verify.json().get("remainingSeconds", 0)
        checks.check(
            "the remaining time is close to a full 15 days",
            0 < remaining <= 15 * 86400
            and remaining > 15 * 86400 - 120
        )
        checks.check(
            "the restriction message names the 15-day rule",
            "15 days" in restricted_verify.json().get("message", "")
        )

        # A stale/forged proof cannot bypass the newer restriction.
        forged_reset = reset_password(main["email"], "forged-proof-value-0000000000", NEW_PASSWORD)
        checks.check(
            "a forged recovery proof is refused (400)",
            forged_reset.status_code == 400
        )
        checks.check(
            "the restricted account's new password is unchanged by the forged attempt",
            login(main["email"], NEW_PASSWORD).status_code == 200
        )

        # ------------------------------------------------------------
        # 4. OTP expiry (5 minutes) enforced in application logic
        # ------------------------------------------------------------
        forgot(expiry_user["email"])
        otp_expiry = last_otp_for(expiry_user["email"])
        reset_requests_collection.update_one(
            {"userId": str(expiry_user["id"])},
            {"$set": {"otpExpiresAt": datetime.utcnow() - timedelta(seconds=1)}},
        )
        expired = verify(expiry_user["email"], otp_expiry)
        checks.check(
            "an expired OTP is rejected (400)",
            expired.status_code == 400
        )

        # ------------------------------------------------------------
        # 5. OTP is single-use
        # ------------------------------------------------------------
        forgot(single_user["email"])
        otp_single = last_otp_for(single_user["email"])
        first_use = verify(single_user["email"], otp_single)
        second_use = verify(single_user["email"], otp_single)
        checks.check("first use of the OTP succeeds (200)", first_use.status_code == 200)
        checks.check(
            "reusing the same OTP is rejected (400)",
            second_use.status_code == 400
        )

        # ------------------------------------------------------------
        # 6. Max 5 incorrect attempts
        # ------------------------------------------------------------
        forgot(attempts_user["email"])
        for index in range(5):
            attempt = verify(attempts_user["email"], "111111")
            checks.check(
                f"incorrect attempt {index + 1} is rejected (400)",
                attempt.status_code == 400
            )
        checks.check(
            "the request is locked after 5 attempts",
            reset_record(attempts_user) is None
        )
        checks.check(
            "even the correct OTP is refused once locked (400)",
            verify(attempts_user["email"], last_otp_for(attempts_user["email"])).status_code == 400
        )

        # ------------------------------------------------------------
        # 7. Resends: invalidate the previous OTP, keep attempts, share the
        #    rolling-24h delivery counter with the initial request
        # ------------------------------------------------------------
        forgot(resend_user["email"])  # delivery 1
        otp_a = last_otp_for(resend_user["email"])

        verify(resend_user["email"], "222222")  # attempts -> 1

        resend(resend_user["email"])  # delivery 2
        otp_b = last_otp_for(resend_user["email"])
        checks.check(
            "resend issues a different OTP",
            otp_b and otp_b != otp_a
        )
        checks.check(
            "resending does not reset the failed-attempt limit",
            reset_record(resend_user).get("attempts") == 1
        )
        checks.check(
            "the previous OTP is invalidated by the resend",
            verify(resend_user["email"], otp_a).status_code == 400
        )

        resend(resend_user["email"])  # delivery 3
        otp_c = last_otp_for(resend_user["email"])
        checks.check(
            f"initial + 2 resends fill the shared counter ({MAX_OTP_DELIVERIES})",
            delivery_count(resend_user["email"]) == MAX_OTP_DELIVERIES
        )

        emails_before = len(sent_emails)
        capped = resend(resend_user["email"])  # 4th delivery -> blocked
        checks.check(
            "the 3rd resend is refused (202, shared limit reached)",
            capped.status_code == 202
            and capped.json().get("otpLimitReached") is True
        )
        checks.check(
            "a refused resend still returns the generic message",
            capped.json().get("message") == auth_route.GENERIC_RESEND_MESSAGE
        )
        capped_remaining = capped.json().get("remainingSeconds", 0)
        checks.check(
            "the refused resend reports the true remaining time",
            0 < capped_remaining <= OTP_DELIVERY_WINDOW_HOURS * 3600
        )
        checks.check(
            "the refusal message names the 3-code / 24-hour rule",
            "3 password reset codes" in capped.json().get("restrictionMessage", "")
            and "24 hours" in capped.json().get("restrictionMessage", "")
        )
        checks.check(
            "a refused resend sends no email",
            len(sent_emails) == emails_before
        )
        checks.check(
            "the newest OTP still verifies (200)",
            verify(resend_user["email"], otp_c).status_code == 200
        )

        # ------------------------------------------------------------
        # 7b. Case A / Case C: the INITIAL request shares the same counter
        # ------------------------------------------------------------
        forgot(limit_user["email"])  # delivery 1
        forgot(limit_user["email"])  # delivery 2
        forgot(limit_user["email"])  # delivery 3
        checks.check(
            "3 initial requests fill the shared counter",
            delivery_count(limit_user["email"]) == MAX_OTP_DELIVERIES
        )

        emails_before = len(sent_emails)
        blocked_initial = forgot(limit_user["email"])  # 4th -> blocked
        checks.check(
            "a 4th initial request is accepted (202) but sends nothing",
            blocked_initial.status_code == 202
            and len(sent_emails) == emails_before
        )
        checks.check(
            "the blocked initial request flags the shared limit",
            blocked_initial.json().get("otpLimitReached") is True
        )
        blocked_remaining = blocked_initial.json().get("remainingSeconds", 0)
        checks.check(
            "the blocked initial request reports the remaining time",
            0 < blocked_remaining <= OTP_DELIVERY_WINDOW_HOURS * 3600
        )

        # ------------------------------------------------------------
        # 7c. A failed delivery does NOT consume one of the 3 slots
        # ------------------------------------------------------------
        def failing_send(email, otp):
            raise RuntimeError("simulated Brevo outage")

        auth_route.send_password_reset_email = failing_send
        forgot(fail_user["email"])
        auth_route.send_password_reset_email = fake_send_password_reset_email

        checks.check(
            "a failed delivery releases its reserved slot",
            delivery_count(fail_user["email"]) == 0
        )
        checks.check(
            "a failed delivery sends no email",
            emails_sent_to(fail_user["email"]) == []
        )

        forgot(fail_user["email"])  # retry succeeds and consumes one slot
        checks.check(
            "after a failure the address can still deliver a code",
            delivery_count(fail_user["email"]) == 1
            and last_otp_for(fail_user["email"]) is not None
        )

        # ------------------------------------------------------------
        # 7d. Concurrency: simultaneous reserves can never exceed the cap
        # ------------------------------------------------------------
        conc_email = f"conc{TEST_EMAIL_SUFFIX}"
        with ThreadPoolExecutor(max_workers=8) as pool:
            reservations = list(pool.map(
                lambda _: reserve_otp_delivery(conc_email),
                range(8)
            ))

        granted = [item for item in reservations if item[0]]
        checks.check(
            f"exactly {MAX_OTP_DELIVERIES} of 8 concurrent reserves succeed "
            f"(got {len(granted)})",
            len(granted) == MAX_OTP_DELIVERIES
        )
        checks.check(
            "the concurrent reserves never exceed the stored cap",
            delivery_count(conc_email) == MAX_OTP_DELIVERIES
        )

        # A reserved slot handed back is freed again (used on delivery failure).
        release_otp_delivery(conc_email, granted[0][2])
        checks.check(
            "releasing a reservation frees the slot",
            delivery_count(conc_email) == MAX_OTP_DELIVERIES - 1
        )

        # ------------------------------------------------------------
        # 7e. Privacy: the limit behaves identically for unregistered emails
        # ------------------------------------------------------------
        ghost_email = f"ghost-limit{TEST_EMAIL_SUFFIX}"
        for _ in range(MAX_OTP_DELIVERIES):
            forgot(ghost_email)

        ghost_blocked = forgot(ghost_email)
        checks.check(
            "an unregistered address is rate-limited with the same status",
            ghost_blocked.status_code == 202
        )
        checks.check(
            "an unregistered address exposes the same limit shape",
            ghost_blocked.json().get("otpLimitReached") is True
            and ghost_blocked.json().get("message")
            == auth_route.GENERIC_FORGOT_MESSAGE
        )
        checks.check(
            "an unregistered address never receives an OTP",
            emails_sent_to(ghost_email) == []
        )
        checks.check(
            "the unregistered address's limit matches the registered one",
            "3 password reset codes" in ghost_blocked.json().get(
                "restrictionMessage", ""
            )
        )

        # ------------------------------------------------------------
        # 8. Recovery proof: single-use, expiry, account binding
        # ------------------------------------------------------------
        raw_proof = issue_recovery_proof(misc["id"])
        checks.check(
            "a proof issued for one account is refused for another",
            consume_recovery_proof(raw_proof, iso_b["id"]) is None
        )
        consumed = consume_recovery_proof(raw_proof, misc["id"])
        checks.check("the proof is accepted for its own account", bool(consumed))
        checks.check(
            "the proof cannot be consumed twice",
            consume_recovery_proof(raw_proof, misc["id"]) is None
        )

        expiring_proof = issue_recovery_proof(misc["id"])
        reset_proofs_collection.update_one(
            {"userId": str(misc["id"]), "usedAt": None},
            {"$set": {"expiresAt": datetime.utcnow() - timedelta(seconds=1)}},
        )
        checks.check(
            "an expired proof is refused",
            consume_recovery_proof(expiring_proof, misc["id"]) is None
        )

        # ------------------------------------------------------------
        # 9. Abandoned recovery does NOT start the restriction
        # ------------------------------------------------------------
        abandoned = user_doc(misc)
        checks.check(
            "an account that only requested/verified codes has no reset timestamp",
            abandoned.get("lastPasswordResetAt") is None
        )
        restricted, _ = restriction_state(abandoned)
        checks.check("such an account is not restricted", restricted is False)

        # ------------------------------------------------------------
        # 10. Concurrent resets cannot both succeed (atomic write)
        # ------------------------------------------------------------
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: apply_password_reset(
                    concurrent_user["id"], hash_password(NEW_PASSWORD)
                ),
                range(2)
            ))

        checks.check(
            f"exactly one concurrent reset wins (got {results})",
            sorted(results) == [False, True]
        )

        # ------------------------------------------------------------
        # 11. Multi-tenant isolation: resetting one user leaves others intact
        # ------------------------------------------------------------
        iso_b_hash_before = user_doc(iso_b).get("passwordHash")

        forgot(iso_a["email"])
        iso_a_otp = last_otp_for(iso_a["email"])
        iso_a_proof = verify(iso_a["email"], iso_a_otp).json().get("recoveryToken")
        checks.check(
            "isolation: user A reset succeeds (200)",
            reset_password(iso_a["email"], iso_a_proof, NEW_PASSWORD).status_code == 200
        )
        checks.check(
            "isolation: user B's password hash is untouched",
            user_doc(iso_b).get("passwordHash") == iso_b_hash_before
        )
        checks.check(
            "isolation: user B can still log in with their own password",
            login(iso_b["email"], OLD_PASSWORD).status_code == 200
        )
        checks.check(
            "isolation: user A keeps membership and role",
            user_doc(iso_a).get("businessId") == business
            and user_doc(iso_a).get("role") == "Manager"
        )

        # ------------------------------------------------------------
        # 12. Change password
        # ------------------------------------------------------------
        session_one = login(change_user["email"]).json()
        session_two = login(change_user["email"]).json()

        unauthorized = client.post("/auth/change-password", json={
            "currentPassword": OLD_PASSWORD,
            "newPassword": NEW_PASSWORD,
            "confirmPassword": NEW_PASSWORD,
        })
        checks.check(
            "change-password without a token is rejected (401)",
            unauthorized.status_code == 401
        )

        def change(headers, current, new, confirm=None):
            return client.post("/auth/change-password", headers=headers, json={
                "currentPassword": current,
                "newPassword": new,
                "confirmPassword": confirm if confirm is not None else new,
            })

        wrong_current = change(
            auth_headers(session_one["access_token"]), "NotMyPassword1!", NEW_PASSWORD
        )
        checks.check(
            "an incorrect current password is rejected (400)",
            wrong_current.status_code == 400
        )
        checks.check(
            "an incorrect current password does not change the stored password",
            login(change_user["email"], OLD_PASSWORD).status_code == 200
        )

        mismatch = change(
            auth_headers(session_one["access_token"]), OLD_PASSWORD, NEW_PASSWORD, "DifferentPass1!"
        )
        checks.check(
            "a new/confirm mismatch is rejected (422)",
            mismatch.status_code == 422
        )

        same = change(
            auth_headers(session_one["access_token"]), OLD_PASSWORD, OLD_PASSWORD
        )
        checks.check(
            "reusing the current password is rejected (422)",
            same.status_code == 422
        )

        weak = change(
            auth_headers(session_one["access_token"]), OLD_PASSWORD, WEAK_PASSWORD
        )
        checks.check(
            "a password that breaks the policy is rejected (422)",
            weak.status_code == 422
        )

        changed = change(
            auth_headers(session_one["access_token"]), OLD_PASSWORD, NEW_PASSWORD
        )
        checks.check("a valid change succeeds (200)", changed.status_code == 200)
        checks.check(
            "the change did not auto-login the user",
            "access_token" not in changed.json()
        )
        checks.check(
            "the new password works for login",
            login(change_user["email"], NEW_PASSWORD).status_code == 200
        )
        checks.check(
            "the old password is rejected after the change",
            login(change_user["email"], OLD_PASSWORD).status_code == 401
        )
        checks.check(
            "the current session is invalidated after the change (401)",
            client.get(
                "/auth/me",
                headers=auth_headers(session_one["access_token"])
            ).status_code == 401
        )
        checks.check(
            "other sessions are invalidated after the change (401)",
            client.get(
                "/auth/me",
                headers=auth_headers(session_two["access_token"])
            ).status_code == 401
        )
        checks.check(
            "the change did not alter business ownership or role",
            user_doc(change_user).get("businessId") == business
            and user_doc(change_user).get("role") == "Admin"
        )
        checks.check(
            "change-password does not start the 15-day forgot restriction",
            user_doc(change_user).get("lastPasswordResetAt") is None
        )

        # ------------------------------------------------------------
        # 13. Remaining-time formatting (server-side)
        # ------------------------------------------------------------
        checks.check(
            "format_remaining renders '12 days 8 hours'",
            format_remaining(12 * 86400 + 8 * 3600) == "12 days 8 hours"
        )
        checks.check(
            "restriction_state returns no restriction when never reset",
            restriction_state({"lastPasswordResetAt": None}) == (False, 0)
        )

        # ------------------------------------------------------------
        # 14. Rolling 15-day limit on NORMAL password changes
        # ------------------------------------------------------------
        checks.check(
            "the change cap is 3 per 15 days",
            MAX_PASSWORD_CHANGES == 3 and PASSWORD_CHANGE_WINDOW_DAYS == 15
        )
        checks.check(
            "the limit message matches the required wording",
            password_change_limit_message(8 * 86400 + 4 * 3600)
            == "You can change your password a maximum of 3 times within "
               "15 days. Please try again after 8 days 4 hours 0 minutes."
        )
        checks.check(
            "the restriction message includes days, hours and minutes",
            password_change_limit_message(14 * 86400 + 23 * 3600 + 42 * 60)
            == "You can change your password a maximum of 3 times within "
               "15 days. Please try again after 14 days 23 hours 42 minutes."
        )
        checks.check(
            "the remaining-time formatter pluralises single units",
            format_change_remaining(86400 + 3600 + 60)
            == "1 day 1 hour 1 minute"
        )
        checks.check(
            "the Forgot-Password formatter is untouched (no minutes added)",
            format_remaining(14 * 86400 + 23 * 3600 + 42 * 60)
            == "14 days 23 hours"
        )
        checks.check(
            "the 4 failed attempts in section 12 consumed no slot",
            len(user_doc(change_user).get("passwordChangeLog", [])) == 1
        )

        change_limit_user = make_user(business, "changelimit")
        limit_passwords = [OLD_PASSWORD, "ChangePw1!", "ChangePw2!", "ChangePw3!"]

        for index in range(3):
            token = login(
                change_limit_user["email"], limit_passwords[index]
            ).json().get("access_token")
            response = change(
                auth_headers(token),
                limit_passwords[index],
                limit_passwords[index + 1],
            )
            checks.check(
                f"change #{index + 1} within the cap succeeds (200)",
                response.status_code == 200
            )

        limited_doc = user_doc(change_limit_user)
        checks.check(
            "3 successful changes are recorded persistently",
            len(limited_doc.get("passwordChangeLog", [])) == MAX_PASSWORD_CHANGES
        )

        restricted, remaining = password_change_state(limited_doc)
        checks.check("the account is now change-restricted", restricted is True)
        checks.check(
            "the reported wait time is inside the 15-day window",
            0 < remaining <= PASSWORD_CHANGE_WINDOW_DAYS * 86400
        )

        version_before_block = limited_doc.get("tokenVersion")
        block_token = login(
            change_limit_user["email"], limit_passwords[3]
        ).json().get("access_token")
        fourth = change(
            auth_headers(block_token), limit_passwords[3], "ChangePw4!"
        )
        checks.check("the 4th change is blocked (429)", fourth.status_code == 429)
        fourth_detail = fourth.json().get("detail", "")
        checks.check(
            "the 4th-change message states the 3-per-15-days rule",
            "maximum of 3 times within 15 days" in fourth_detail
            and "Please try again after" in fourth_detail
        )
        checks.check(
            "the blocked change does NOT log the user out (token still valid)",
            client.get(
                "/auth/me", headers=auth_headers(block_token)
            ).status_code == 200
        )
        checks.check(
            "the blocked change keeps the current password working",
            login(
                change_limit_user["email"], limit_passwords[3]
            ).status_code == 200
        )
        checks.check(
            "the blocked change consumed no slot and bumped no version",
            len(user_doc(change_limit_user).get("passwordChangeLog", []))
            == MAX_PASSWORD_CHANGES
            and user_doc(change_limit_user).get("tokenVersion")
            == version_before_block
        )
        checks.check(
            "the change limit never touches the reset-restriction field",
            user_doc(change_limit_user).get("lastPasswordResetAt") is None
        )

        # 14c. The pre-check endpoint behind "check the limit before opening the
        # form". It is a UX convenience; change_password stays authoritative.
        restricted_status = client.get(
            "/auth/password-change-status", headers=auth_headers(block_token)
        )
        restricted_payload = restricted_status.json() if restricted_status.status_code == 200 else {}
        checks.check(
            "the change-status pre-check reports the account as restricted",
            restricted_status.status_code == 200
            and restricted_payload.get("restricted") is True
        )
        checks.check(
            "the pre-check restriction message states days, hours and minutes",
            "maximum of 3 times within 15 days" in restricted_payload.get("message", "")
            and " day" in restricted_payload.get("message", "")
            and " hour" in restricted_payload.get("message", "")
            and " minute" in restricted_payload.get("message", "")
        )

        eligible_user = make_user(business, "precheckok")
        eligible_token = login(
            eligible_user["email"], OLD_PASSWORD
        ).json().get("access_token")
        eligible_status = client.get(
            "/auth/password-change-status", headers=auth_headers(eligible_token)
        )
        eligible_payload = eligible_status.json() if eligible_status.status_code == 200 else {}
        checks.check(
            "the pre-check reports an eligible account as unrestricted",
            eligible_status.status_code == 200
            and eligible_payload.get("restricted") is False
            and eligible_payload.get("message") == ""
        )
        checks.check(
            "the pre-check never logs the user out",
            client.get(
                "/auth/me", headers=auth_headers(block_token)
            ).status_code == 200
        )

        # 14b. Atomic concurrency: the cap can never be exceeded
        concurrent_change = make_user(business, "concchange")
        with ThreadPoolExecutor(max_workers=5) as pool:
            applied = list(pool.map(
                lambda _: apply_password_change(
                    concurrent_change["id"], hash_password("RacePass1!")
                ),
                range(5)
            ))
        granted = [ok for ok, _ in applied if ok]
        checks.check(
            f"exactly {MAX_PASSWORD_CHANGES} of 5 concurrent changes apply "
            f"(got {len(granted)})",
            len(granted) == MAX_PASSWORD_CHANGES
        )
        checks.check(
            "the concurrent changes never exceed the persisted cap",
            len(user_doc(concurrent_change).get("passwordChangeLog", []))
            == MAX_PASSWORD_CHANGES
        )

        # ------------------------------------------------------------
        # 15. Rolling-window expiry (helper + endpoint)
        # ------------------------------------------------------------
        old_entry = datetime.utcnow() - timedelta(
            days=PASSWORD_CHANGE_WINDOW_DAYS + 1
        )
        recent_entry = datetime.utcnow() - timedelta(days=1)

        checks.check(
            "3 changes older than 15 days do not restrict",
            password_change_state(
                {"passwordChangeLog": [{"at": old_entry}] * 3}
            ) == (False, 0)
        )
        checks.check(
            "3 changes inside the window do restrict",
            password_change_state(
                {"passwordChangeLog": [{"at": recent_entry}] * 3}
            )[0] is True
        )

        rolling_user = make_user(business, "rolling")
        users_collection.update_one(
            {"_id": rolling_user["id"]},
            {"$set": {"passwordChangeLog": [
                {"at": old_entry, "token": f"old-{index}"} for index in range(3)
            ]}},
        )
        rolling_token = login(
            rolling_user["email"], OLD_PASSWORD
        ).json().get("access_token")
        rolling_change = change(
            auth_headers(rolling_token), OLD_PASSWORD, "RollingPw1!"
        )
        checks.check(
            "a change is allowed again once old entries leave the window (200)",
            rolling_change.status_code == 200
        )

        # ------------------------------------------------------------
        # 16. Security notification email after a change or reset
        # ------------------------------------------------------------
        # 16a. Successful change → "account settings" notification
        notify_user = make_user(business, "notify")
        notify_token = login(
            notify_user["email"], OLD_PASSWORD
        ).json().get("access_token")
        notify_change = change(
            auth_headers(notify_token), OLD_PASSWORD, "NotifyPw1!"
        )
        checks.check(
            "notify: the change succeeds (200)", notify_change.status_code == 200
        )

        change_notices = security_notices_for(notify_user["email"])
        checks.check(
            "a successful change sends exactly one notification",
            len(change_notices) == 1
        )
        change_body = (
            (change_notices[0]["html"] + change_notices[0]["text"]).lower()
            if change_notices else ""
        )
        checks.check(
            "the change notification says the password was changed",
            "password" in change_body and "changed" in change_body
        )
        checks.check(
            "the change notification identifies the settings source",
            "account settings" in change_body
        )
        checks.check(
            "the notification includes a UTC event time",
            "utc" in change_body
        )
        checks.check(
            "the notification never leaks a secret",
            "argon2" not in change_body
            and "hash" not in change_body
            and "otp" not in change_body
        )
        checks.check(
            "the notification advises securing the account if it was not them",
            "did not make this change" in change_body
            and "contact support" in change_body
        )
        # Both footer paragraphs must be present, in order, in EACH body.
        checks.check(
            "the change notification HTML carries both footer paragraphs",
            has_security_footer(change_notices[0]["html"] if change_notices else "")
        )
        checks.check(
            "the change notification plain-text carries both footer paragraphs",
            has_security_footer(change_notices[0]["text"] if change_notices else "")
        )

        # 16b. Successful reset → "password recovery" notification
        reset_notify_user = make_user(business, "resetnotify")
        forgot(reset_notify_user["email"])
        reset_notify_otp = last_otp_for(reset_notify_user["email"])
        reset_notify_proof = verify(
            reset_notify_user["email"], reset_notify_otp
        ).json().get("recoveryToken")
        reset_notify_response = reset_password(
            reset_notify_user["email"], reset_notify_proof, NEW_PASSWORD
        )
        checks.check(
            "notify: the reset succeeds (200)",
            reset_notify_response.status_code == 200
        )
        reset_notices = security_notices_for(reset_notify_user["email"])
        checks.check(
            "a successful reset sends exactly one notification",
            len(reset_notices) == 1
        )
        reset_body = (
            (reset_notices[0]["html"] + reset_notices[0]["text"]).lower()
            if reset_notices else ""
        )
        checks.check(
            "the reset notification identifies password recovery",
            "password recovery" in reset_body
        )
        checks.check(
            "the reset notification HTML carries both footer paragraphs",
            has_security_footer(reset_notices[0]["html"] if reset_notices else "")
        )
        checks.check(
            "the reset notification plain-text carries both footer paragraphs",
            has_security_footer(reset_notices[0]["text"] if reset_notices else "")
        )

        # 16c. A notification delivery failure must not undo the change
        def failing_send_email(to_email, subject, html_content, text_content):
            raise RuntimeError("simulated Brevo outage")

        auth_route.send_email = failing_send_email

        fail_notify_user = make_user(business, "failnotify")
        fail_token = login(
            fail_notify_user["email"], OLD_PASSWORD
        ).json().get("access_token")
        fail_change = change(
            auth_headers(fail_token), OLD_PASSWORD, "FailNotify1!"
        )
        checks.check(
            "a notification failure does not fail the change (200)",
            fail_change.status_code == 200
        )
        checks.check(
            "after a notification failure the new password works",
            login(fail_notify_user["email"], "FailNotify1!").status_code == 200
        )
        checks.check(
            "after a notification failure the session is still invalidated (401)",
            client.get(
                "/auth/me", headers=auth_headers(fail_token)
            ).status_code == 401
        )

        auth_route.send_email = fake_send_email

        # ------------------------------------------------------------
        # 17. Security-email event time uses the business timezone
        # ------------------------------------------------------------
        # A fixed UTC instant so the rendered local time is deterministic.
        instant = datetime(2026, 12, 2, 11, 5, tzinfo=timezone.utc)

        ist_business = make_business("ist", business_timezone="Asia/Kolkata")
        ist_user = user_doc(make_user(ist_business, "tzist"))

        london_business = make_business("london", business_timezone="Europe/London")
        london_user = user_doc(make_user(london_business, "tzlondon"))

        ny_business = make_business("ny", business_timezone="America/New_York")
        ny_user = user_doc(make_user(ny_business, "tzny"))

        notz_business = make_business("notz")
        notz_user = user_doc(make_user(notz_business, "tznotz"))

        badtz_business = make_business("badtz", business_timezone="Mars/Olympus")
        badtz_user = user_doc(make_user(badtz_business, "tzbad"))

        checks.check(
            "Indian business renders the event in IST, not UTC",
            auth_route._format_password_event_time(instant, ist_user)
            == "02 December 2026 at 16:35 IST"
        )
        checks.check(
            "another business timezone renders its own abbreviation",
            auth_route._format_password_event_time(instant, london_user)
            == "02 December 2026 at 11:05 GMT"
        )
        # Daylight saving: New York is EST in winter and EDT in summer.
        checks.check(
            "DST winter renders EST (-5)",
            auth_route._format_password_event_time(instant, ny_user)
            == "02 December 2026 at 06:05 EST"
        )
        checks.check(
            "DST summer renders EDT (-4)",
            auth_route._format_password_event_time(
                datetime(2026, 7, 15, 16, 0, tzinfo=timezone.utc), ny_user
            )
            == "15 July 2026 at 12:00 EDT"
        )
        checks.check(
            "a business with no timezone falls back to UTC",
            auth_route._format_password_event_time(instant, notz_user)
            == "02 December 2026 at 11:05 UTC"
        )
        checks.check(
            "an invalid business timezone falls back to UTC",
            auth_route._format_password_event_time(instant, badtz_user)
            == "02 December 2026 at 11:05 UTC"
        )

        # End-to-end: a change in an Indian business emails IST, never UTC.
        ist_notify_user = make_user(ist_business, "tzistnotice")
        ist_token = login(
            ist_notify_user["email"], OLD_PASSWORD
        ).json().get("access_token")
        ist_change = change(
            auth_headers(ist_token), OLD_PASSWORD, "TzNotice1!"
        )
        checks.check(
            "notify: the IST-business change succeeds (200)",
            ist_change.status_code == 200
        )
        ist_notices = security_notices_for(ist_notify_user["email"])
        checks.check(
            "the IST-business change sends exactly one notification",
            len(ist_notices) == 1
        )
        ist_body = (
            (ist_notices[0]["html"] + ist_notices[0]["text"]) if ist_notices else ""
        )
        checks.check(
            "the notification email shows the business timezone (IST, not UTC)",
            " IST" in ist_body and "UTC" not in ist_body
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
