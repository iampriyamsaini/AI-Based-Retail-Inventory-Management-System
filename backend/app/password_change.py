"""Rolling 15-day limit on *normal* password changes.

This applies ONLY to password changes made through Settings → My Profile. It is
deliberately independent from the Forgot-Password 15-day successful-reset
restriction in :mod:`app.password_reset`: that rule lives on the user document's
``lastPasswordResetAt`` and is never read or written here, and a recovery reset
never consumes this limit.

Each successful change is recorded as a timestamped entry on the *user*
document (``passwordChangeLog``), so the limit is persistent and enforced per
account across browsers, devices and sessions. The cap is applied by a single
atomic aggregation-pipeline update that updates the password hash, bumps
``tokenVersion`` and appends the entry together, so:

- concurrent requests can never exceed the cap, and
- a failed attempt (wrong current password, weak password, blocked by the cap)
  never consumes a slot — only a genuinely applied change appends an entry.
"""

import secrets
from datetime import datetime, timedelta

from pymongo import ReturnDocument

from app.database import db, verify_effective_database


users_collection = db["users"]

# At most 3 successful password changes inside any rolling 15-day window.
MAX_PASSWORD_CHANGES = 3
PASSWORD_CHANGE_WINDOW_DAYS = 15


def _now():
    # Naive UTC, matching the other token/limit collections in this project.
    return datetime.utcnow()


def _active_changes(entries, cutoff):
    """Entries still inside the rolling window, tolerating legacy shapes."""
    result = []
    for entry in entries or []:
        at = entry.get("at") if isinstance(entry, dict) else None
        if at and at >= cutoff:
            result.append(entry)
    return result


def password_change_state(user, now=None):
    """Return ``(restricted, remaining_seconds)`` for the rolling 15-day rule."""
    now = now or _now()
    cutoff = now - timedelta(days=PASSWORD_CHANGE_WINDOW_DAYS)
    entries = _active_changes((user or {}).get("passwordChangeLog"), cutoff)

    if len(entries) < MAX_PASSWORD_CHANGES:
        return False, 0

    oldest = min(entry["at"] for entry in entries)
    remaining = int(
        (oldest + timedelta(days=PASSWORD_CHANGE_WINDOW_DAYS) - now).total_seconds()
    )

    return True, max(0, remaining)


def format_change_remaining(seconds: int) -> str:
    """Days, hours and minutes, e.g. ``"14 days 23 hours 42 minutes"``.

    A dedicated formatter so the password-change message always shows all three
    units without touching the shared ``format_remaining`` used by the
    Forgot-Password restriction and the OTP-delivery limit.
    """
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60

    def plural(value, unit):
        return f"{value} {unit}" + ("s" if value != 1 else "")

    if days == 0 and hours == 0 and minutes == 0:
        return "less than a minute"

    return (
        f"{plural(days, 'day')} {plural(hours, 'hour')} "
        f"{plural(minutes, 'minute')}"
    )


def password_change_limit_message(remaining_seconds: int) -> str:
    return (
        "You can change your password a maximum of 3 times within 15 days. "
        f"Please try again after {format_change_remaining(remaining_seconds)}."
    )


def apply_password_change(user_id, new_password_hash):
    """Atomically enforce the rolling 15-day cap and update the password.

    Returns ``(applied, remaining_seconds)``. When the cap has been reached the
    write changes nothing — no hash update, no ``tokenVersion`` bump and no log
    entry — and returns ``(False, remaining)`` with the accurate wait time.
    """
    verify_effective_database()

    now = _now()
    cutoff = now - timedelta(days=PASSWORD_CHANGE_WINDOW_DAYS)
    token = secrets.token_hex(12)

    # The same predicate is reused for all three fields; it is evaluated against
    # the stage input (the window-filtered log), so it describes the state
    # *before* this change is appended.
    within_cap = {"$lt": [{"$size": "$passwordChangeLog"}, MAX_PASSWORD_CHANGES]}

    pipeline = [
        # 1. Drop entries that have fallen out of the rolling window.
        {"$set": {
            "passwordChangeLog": {
                "$filter": {
                    "input": {"$ifNull": ["$passwordChangeLog", []]},
                    "as": "entry",
                    "cond": {"$gte": ["$$entry.at", cutoff]},
                }
            }
        }},
        # 2. Apply the change and record it only when the cap allows it.
        {"$set": {
            "passwordChangeLog": {
                "$cond": [
                    within_cap,
                    {"$concatArrays": [
                        "$passwordChangeLog",
                        [{"at": now, "token": token}],
                    ]},
                    "$passwordChangeLog",
                ]
            },
            # Argon2 hashes start with "$argon2id$…", so the value must be
            # wrapped in $literal — otherwise MongoDB reads it as a field path.
            "passwordHash": {
                "$cond": [within_cap, {"$literal": new_password_hash}, "$passwordHash"]
            },
            # Invalidate every previously issued access token at once.
            "tokenVersion": {
                "$cond": [
                    within_cap,
                    {"$add": [{"$ifNull": ["$tokenVersion", 0]}, 1]},
                    "$tokenVersion",
                ]
            },
        }},
    ]

    record = users_collection.find_one_and_update(
        {"_id": user_id},
        pipeline,
        return_document=ReturnDocument.AFTER,
    )

    log = (record or {}).get("passwordChangeLog", [])

    # The per-call token proves *this* change was the one applied.
    if any(entry.get("token") == token for entry in log):
        return True, 0

    if log:
        oldest = min(entry["at"] for entry in log)
        remaining = int(
            (oldest + timedelta(days=PASSWORD_CHANGE_WINDOW_DAYS) - now)
            .total_seconds()
        )
    else:
        remaining = 0

    return False, max(0, remaining)
