"""Password-reset OTP / recovery-proof service.

Dedicated, self-contained store for the "Forgot password" flow. It reuses the
project's existing primitives — the cryptographically secure OTP generator and
the HMAC-SHA256 OTP hasher from :mod:`app.otp_service`, the naive-UTC time
convention used by every other token/OTP collection, and the same
``JWT_SECRET_KEY`` — so no second authentication or email system is introduced.

Security properties
-------------------
- Only HMAC-SHA256 hashes of OTPs and recovery proofs are ever persisted; the
  raw values exist only in the outbound email / API response.
- Every OTP and proof is single-use and time-limited. TTL indexes clean up
  expired records, but expiry is always enforced in application code too (TTL
  deletion timing is never relied on for security).
- The 15-day successful-reset restriction is persisted on the *user* document
  (``lastPasswordResetAt``) and enforced with a single conditional write, so
  two simultaneous requests can never both reset the same account.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from pymongo import ReturnDocument

from app.database import db, verify_effective_database
from app.otp_service import generate_otp, hash_otp
from app.security import JWT_SECRET_KEY


users_collection = db["users"]

reset_requests_collection = db["password_reset_requests"]
reset_proofs_collection = db["password_reset_proofs"]
reset_deliveries_collection = db["password_reset_deliveries"]

# One active recovery request per account.
reset_requests_collection.create_index("userId", unique=True)
reset_requests_collection.create_index("expiresAt", expireAfterSeconds=0)

# Recovery proofs: hashed, single-use, short-lived.
reset_proofs_collection.create_index("proofHash", unique=True)
reset_proofs_collection.create_index("userId")
reset_proofs_collection.create_index("expiresAt", expireAfterSeconds=0)

# One shared OTP-delivery counter per email address (initial requests and
# resends share it), enforcing a rolling 24-hour cap.
reset_deliveries_collection.create_index("identifier", unique=True)
reset_deliveries_collection.create_index("expiresAt", expireAfterSeconds=0)


# OTP lifetime and per-request limits.
RESET_OTP_EXPIRY_MINUTES = 5
RESET_MAX_ATTEMPTS = 5

# A successful reset is allowed at most once per rolling 15 days.
RESET_RESTRICTION_DAYS = 15

# A verified email buys a short-lived, single-use recovery proof.
RECOVERY_PROOF_EXPIRY_MINUTES = 15

# How long an in-flight recovery request (OTP + attempt/resend counters) lives
# before it is eligible for TTL cleanup.
RESET_REQUEST_TTL_HOURS = 1

# One shared limit for every OTP delivery (initial request or resend) per
# email address inside a rolling 24-hour window.
MAX_OTP_DELIVERIES = 3
OTP_DELIVERY_WINDOW_HOURS = 24


def _now():
    # Naive UTC, matching the other token/OTP collections in this project.
    return datetime.utcnow()


def _hash_proof(raw_proof: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        raw_proof.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


# ---------------------------------------------------------------------------
# 15-day restriction
# ---------------------------------------------------------------------------

def restriction_state(user, now=None):
    """Return ``(restricted, remaining_seconds)`` for the 15-day rule.

    The restriction starts only when ``lastPasswordResetAt`` is stamped, which
    happens exclusively on a successful reset. Anything else — requesting an
    OTP, resending, a wrong OTP, a successful OTP check with no reset, or an
    abandoned flow — leaves this value untouched.
    """
    now = now or _now()
    last = (user or {}).get("lastPasswordResetAt")

    if not last:
        return False, 0

    window = RESET_RESTRICTION_DAYS * 86400
    elapsed = (now - last).total_seconds()

    if elapsed >= window:
        return False, 0

    return True, int(window - elapsed)


def format_remaining(seconds: int) -> str:
    """Human-friendly remaining time, e.g. ``"12 days 8 hours"``."""
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60

    def plural(value, unit):
        return f"{value} {unit}" + ("s" if value != 1 else "")

    if days > 0:
        parts = [plural(days, "day")]
        if hours > 0:
            parts.append(plural(hours, "hour"))
        return " ".join(parts)

    if hours > 0:
        parts = [plural(hours, "hour")]
        if minutes > 0:
            parts.append(plural(minutes, "minute"))
        return " ".join(parts)

    if minutes > 0:
        return plural(minutes, "minute")

    return "less than a minute"


def restriction_message(remaining_seconds: int) -> str:
    return (
        "You can reset your password only once every 15 days. "
        f"Please try again after {format_remaining(remaining_seconds)}."
    )


# ---------------------------------------------------------------------------
# OTP delivery limit (one shared counter: initial requests + resends)
# ---------------------------------------------------------------------------

def otp_delivery_limit_message(remaining_seconds: int) -> str:
    return (
        "You can request a maximum of 3 password reset codes within 24 hours. "
        f"Please try again after {format_remaining(remaining_seconds)}."
    )


def reserve_otp_delivery(identifier: str):
    """Atomically reserve one of the 3 rolling-24h OTP deliveries for an email.

    Initial requests and resends share this single counter, so the limit is
    enforced per normalized email address across browsers and devices.

    Returns ``(allowed, remaining_seconds, reservation)``. ``reservation`` is
    the opaque token to hand back to :func:`release_otp_delivery` when a
    delivery attempt fails. It is applied identically to registered and
    unregistered addresses so the externally visible rate-limit behaviour is
    the same for both (no email enumeration).

    The whole reserve is one atomic aggregation-pipeline update, so concurrent
    requests for the same email are serialized and can never exceed the cap.
    """
    verify_effective_database()

    now = _now()
    cutoff = now - timedelta(hours=OTP_DELIVERY_WINDOW_HOURS)
    token = secrets.token_hex(16)

    pipeline = [
        # 1. Drop deliveries that have fallen out of the rolling window.
        {"$set": {
            "deliveries": {
                "$filter": {
                    "input": {"$ifNull": ["$deliveries", []]},
                    "as": "d",
                    "cond": {"$gte": ["$$d.at", cutoff]},
                }
            }
        }},
        # 2. Decide whether this delivery is allowed, and stamp the record.
        {"$set": {
            "allowed": {"$lt": [{"$size": "$deliveries"}, MAX_OTP_DELIVERIES]},
            "identifier": identifier,
            "updatedAt": now,
            "expiresAt": now + timedelta(hours=OTP_DELIVERY_WINDOW_HOURS),
        }},
        # 3. Append the reservation only when it is allowed.
        {"$set": {
            "deliveries": {
                "$cond": [
                    "$allowed",
                    {"$concatArrays": [
                        "$deliveries",
                        [{"token": token, "at": now}],
                    ]},
                    "$deliveries",
                ]
            }
        }},
    ]

    record = reset_deliveries_collection.find_one_and_update(
        {"identifier": identifier},
        pipeline,
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )

    if record and record.get("allowed"):
        return True, 0, token

    deliveries = (record or {}).get("deliveries", [])

    if deliveries:
        oldest = min(entry["at"] for entry in deliveries)
        remaining = int(
            (oldest + timedelta(hours=OTP_DELIVERY_WINDOW_HOURS) - now)
            .total_seconds()
        )
    else:
        remaining = 0

    return False, max(0, remaining), None


def release_otp_delivery(identifier: str, token):
    """Return an unused reservation after a failed delivery attempt.

    A failed Brevo delivery must not consume one of the 3 allowed slots.
    """
    if not token:
        return

    reset_deliveries_collection.update_one(
        {"identifier": identifier},
        {"$pull": {"deliveries": {"token": token}}},
    )


# ---------------------------------------------------------------------------
# OTP lifecycle
# ---------------------------------------------------------------------------

def start_reset_request(user) -> str:
    """Create (or replace) the account's recovery request; return the raw OTP.

    A fresh request always resets the failed-attempt and resend counters, and
    records whether the account was inside the 15-day restriction at the time.
    """
    verify_effective_database()

    now = _now()
    restricted, _ = restriction_state(user, now)
    otp = generate_otp()

    reset_requests_collection.update_one(
        {"userId": str(user["_id"])},
        {
            "$set": {
                "userId": str(user["_id"]),
                "email": user.get("email", ""),
                "otpHash": hash_otp(otp),
                "otpExpiresAt": now + timedelta(minutes=RESET_OTP_EXPIRY_MINUTES),
                "attempts": 0,
                "restrictedAtIssue": restricted,
                "createdAt": now,
                "updatedAt": now,
                "expiresAt": now + timedelta(hours=RESET_REQUEST_TTL_HOURS),
            }
        },
        upsert=True,
    )

    return otp


def resend_reset_otp(user_id):
    """Invalidate the current OTP and issue a new one.

    Preserves the failed-attempt counter and the 15-day restriction: only the
    OTP hash/expiry change. The number of deliveries is bounded by the shared
    rolling-24h counter, not by a per-request cap. Returns ``(otp, error)``.
    """
    verify_effective_database()

    now = _now()
    record = reset_requests_collection.find_one({"userId": str(user_id)})

    if not record:
        return None, "Your reset session has expired. Please start again."

    otp = generate_otp()

    reset_requests_collection.update_one(
        {"userId": str(user_id)},
        {"$set": {
            "otpHash": hash_otp(otp),
            "otpExpiresAt": now + timedelta(minutes=RESET_OTP_EXPIRY_MINUTES),
            "updatedAt": now,
            "expiresAt": now + timedelta(hours=RESET_REQUEST_TTL_HOURS),
        }},
    )

    return otp, None


def verify_reset_otp(user_id, submitted_otp):
    """Verify an OTP for an account.

    Returns ``(status, record)`` where ``status`` is one of ``"ok"``,
    ``"invalid"``, ``"expired"``, ``"locked"`` or ``"missing"``. On ``"ok"`` the
    request is deleted (single-use) and the pre-deletion record is returned so
    the caller can reason about the account.
    """
    user_id = str(user_id)
    now = _now()

    record = reset_requests_collection.find_one({"userId": user_id})

    if not record:
        return "missing", None

    if record.get("attempts", 0) >= RESET_MAX_ATTEMPTS:
        reset_requests_collection.delete_one({"userId": user_id})
        return "locked", None

    otp_expires_at = record.get("otpExpiresAt")

    if otp_expires_at and otp_expires_at <= now:
        reset_requests_collection.delete_one({"userId": user_id})
        return "expired", None

    if not secrets.compare_digest(
        record.get("otpHash", ""), hash_otp(submitted_otp)
    ):
        reset_requests_collection.update_one(
            {"userId": user_id}, {"$inc": {"attempts": 1}}
        )

        updated = reset_requests_collection.find_one({"userId": user_id})

        if updated and updated.get("attempts", 0) >= RESET_MAX_ATTEMPTS:
            reset_requests_collection.delete_one({"userId": user_id})
            return "locked", None

        return "invalid", None

    # Correct OTP: single-use, so consume the request immediately.
    reset_requests_collection.delete_one({"userId": user_id})
    return "ok", record


# ---------------------------------------------------------------------------
# Recovery proof (authorises exactly one password change for one account)
# ---------------------------------------------------------------------------

def issue_recovery_proof(user_id) -> str:
    """Issue a short-lived, single-use recovery proof for an account."""
    verify_effective_database()

    now = _now()
    raw_proof = secrets.token_urlsafe(48)

    # A newer proof supersedes any outstanding proof for the same account, so
    # only the most recently issued proof can ever be redeemed.
    reset_proofs_collection.delete_many({"userId": str(user_id), "usedAt": None})

    reset_proofs_collection.insert_one({
        "userId": str(user_id),
        "proofHash": _hash_proof(raw_proof),
        "createdAt": now,
        "expiresAt": now + timedelta(minutes=RECOVERY_PROOF_EXPIRY_MINUTES),
        "usedAt": None,
    })

    return raw_proof


def consume_recovery_proof(raw_proof, user_id):
    """Atomically consume a proof bound to ``user_id``.

    Returns the consumed record, or ``None`` when the proof is missing, of the
    wrong account, already used or expired. The proof can never authorise a
    password change for any account other than the one it was issued for.
    """
    if not raw_proof:
        return None

    now = _now()

    return reset_proofs_collection.find_one_and_update(
        {
            "proofHash": _hash_proof(raw_proof),
            "userId": str(user_id),
            "usedAt": None,
            "expiresAt": {"$gt": now},
        },
        {"$set": {"usedAt": now}},
    )


def clear_account_reset_artifacts(user_id):
    """Remove every pending reset request / proof for an account."""
    reset_requests_collection.delete_many({"userId": str(user_id)})
    reset_proofs_collection.delete_many({"userId": str(user_id)})


# ---------------------------------------------------------------------------
# Atomic password write (enforces the 15-day rule under concurrency)
# ---------------------------------------------------------------------------

def apply_password_reset(user_id, new_password_hash) -> bool:
    """Apply a reset only when the 15-day window has elapsed.

    The new hash, the ``lastPasswordResetAt`` stamp and the ``tokenVersion``
    bump all happen in a single conditional update, so two simultaneous resets
    can never both succeed — the losing request matches zero documents and
    returns ``False``. Returns ``True`` when the write was applied.
    """
    verify_effective_database()

    now = _now()
    cutoff = now - timedelta(days=RESET_RESTRICTION_DAYS)

    result = users_collection.update_one(
        {
            "_id": user_id,
            "$or": [
                {"lastPasswordResetAt": {"$exists": False}},
                {"lastPasswordResetAt": None},
                {"lastPasswordResetAt": {"$lte": cutoff}},
            ],
        },
        {
            "$set": {
                "passwordHash": new_password_hash,
                "lastPasswordResetAt": now,
            },
            # Invalidate every previously issued access token at once.
            "$inc": {"tokenVersion": 1},
        },
    )

    return result.matched_count == 1
