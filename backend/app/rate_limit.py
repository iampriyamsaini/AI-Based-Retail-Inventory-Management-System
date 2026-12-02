
"""MongoDB-backed throttling for authentication attempts.

Protects the login endpoint against password brute-force attacks by
tracking failed attempts per identifier (email) inside a sliding window.
Records expire automatically through a TTL index, so the collection never
grows unbounded.
"""

from datetime import datetime, timedelta

from fastapi import HTTPException, status

from app.database import db


login_attempts_collection = db["login_attempts"]

login_attempts_collection.create_index("identifier", unique=True)
login_attempts_collection.create_index("expiresAt", expireAfterSeconds=0)


MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_MINUTES = 15


def _lockout_seconds_remaining(record) -> int:
    locked_until = record.get("lockedUntil")

    if not locked_until:
        return 0

    remaining = (locked_until - datetime.utcnow()).total_seconds()

    return int(remaining) if remaining > 0 else 0


def enforce_login_rate_limit(identifier: str):
    """Raise 429 when the identifier is currently locked out."""
    record = login_attempts_collection.find_one({"identifier": identifier})

    if not record:
        return

    remaining = _lockout_seconds_remaining(record)

    if remaining > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Too many failed login attempts. "
                f"Please try again in {remaining} seconds."
            ),
            headers={"Retry-After": str(remaining)}
        )


def register_failed_login(identifier: str):
    """Record a failed login attempt and lock out after the limit."""
    now = datetime.utcnow()
    window_expiry = now + timedelta(minutes=LOGIN_WINDOW_MINUTES)

    record = login_attempts_collection.find_one({"identifier": identifier})

    if record and record.get("windowExpiresAt", now) > now:
        attempts = record.get("attempts", 0) + 1
    else:
        attempts = 1

    set_fields = {
        "attempts": attempts,
        "windowExpiresAt": window_expiry,
        "expiresAt": window_expiry,
        "updatedAt": now
    }

    update = {"$set": set_fields}

    if attempts >= MAX_LOGIN_ATTEMPTS:
        set_fields["lockedUntil"] = window_expiry
    else:
        update["$unset"] = {"lockedUntil": ""}

    login_attempts_collection.update_one(
        {"identifier": identifier},
        update,
        upsert=True
    )


def clear_login_attempts(identifier: str):
    """Reset the counter after a successful login."""
    login_attempts_collection.delete_one({"identifier": identifier})
