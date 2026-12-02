"""Secure, rotating, revocable refresh-token sessions.

Access tokens stay short-lived (see ``security.ACCESS_TOKEN_EXPIRE_MINUTES``).
A refresh token lets an active client silently renew an access token without
re-entering credentials, while keeping every existing safety property:

- Only the HMAC-SHA256 hash of a refresh token is ever stored (never the raw
  value). This mirrors the hashing pattern already used for email OTPs and
  account-deletion tokens, and uses the same ``JWT_SECRET_KEY``.
- Tokens are single-use: a successful refresh rotates the token and revokes
  the presented one in the same atomic update.
- Re-use of an already-rotated token is treated as possible theft: every
  refresh token for that user is revoked, forcing a fresh login.
- Each token records the user's ``tokenVersion`` at issue time, so an account
  deactivation / business closure (which bumps ``tokenVersion``) rejects every
  previously issued refresh token at once.
- Records expire automatically through a TTL index, so unused tokens are
  cleaned up without a background job.

Refresh tokens never replace or weaken the access-token checks: the access
token still expires, is still signature/claims verified, and still requires
``emailVerified``/``isActive``/matching ``tokenVersion``.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from app.database import db, verify_effective_database
from app.security import JWT_SECRET_KEY


refresh_collection = db["refresh_tokens"]

refresh_collection.create_index("tokenHash", unique=True)
refresh_collection.create_index("userId")
# Expired tokens are removed automatically by MongoDB.
refresh_collection.create_index("expiresAt", expireAfterSeconds=0)

REFRESH_TOKEN_EXPIRE_DAYS = 7


def _now():
    # Naive UTC, matching the other token/OTP collections in this project so
    # that values round-trip correctly through PyMongo (naive by default).
    return datetime.utcnow()


def _hash_token(token: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def issue_refresh_token(user) -> str:
    """Create a new single-use refresh token for ``user`` and return the raw
    value. Only the hash is persisted."""
    verify_effective_database()

    raw_token = secrets.token_urlsafe(48)
    now = _now()

    refresh_collection.insert_one({
        "userId": str(user["_id"]),
        "tokenVersion": int(user.get("tokenVersion", 0) or 0),
        "tokenHash": _hash_token(raw_token),
        "createdAt": now,
        "expiresAt": now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
        "revokedAt": None,
    })

    return raw_token


def consume_refresh_token(raw_token):
    """Atomically consume (revoke) a refresh token and return its record.

    Returns ``None`` when the token is missing, unknown, expired or already
    used. Re-use of a known-but-revoked token is treated as possible theft and
    revokes every refresh token belonging to that user.
    """
    if not raw_token:
        return None

    token_hash = _hash_token(raw_token)
    now = _now()

    record = refresh_collection.find_one_and_update(
        {
            "tokenHash": token_hash,
            "revokedAt": None,
            "expiresAt": {"$gt": now},
        },
        {"$set": {"revokedAt": now}},
    )

    if record:
        return record

    # The presented token did not match a live record. If it exists but was
    # already revoked/expired this looks like replay of a rotated token, so
    # punish the whole family by revoking every remaining token for the user.
    reused = refresh_collection.find_one({"tokenHash": token_hash})

    if reused:
        revoke_all_for_user(reused.get("userId"))

    return None


def revoke_refresh_token(raw_token) -> bool:
    """Revoke a single refresh token (used on logout)."""
    if not raw_token:
        return False

    result = refresh_collection.update_one(
        {"tokenHash": _hash_token(raw_token), "revokedAt": None},
        {"$set": {"revokedAt": _now()}},
    )

    return result.modified_count > 0


def revoke_all_for_user(user_id) -> int:
    """Revoke every active refresh token for a user."""
    if not user_id:
        return 0

    result = refresh_collection.update_many(
        {"userId": str(user_id), "revokedAt": None},
        {"$set": {"revokedAt": _now()}},
    )

    return result.modified_count
