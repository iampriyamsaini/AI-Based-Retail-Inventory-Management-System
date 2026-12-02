
"""Safe account + business lifecycle: email-verified, single-use, time-limited.

This module implements the 7-day business deletion / recovery policy:

- An Admin (business owner) deleting their account triggers a **business
  deletion**: the business is immediately deactivated, every member's access
  is revoked and the business is marked *pending permanent deletion* with an
  accurate UTC timestamp and a 168-hour (7-day) recovery deadline. Nothing is
  hard-deleted on day 0.
- The original owner can **recover** the business within 168 hours by proving
  control of the registered email address (email OTP). Recovery restores the
  original business id, data, memberships and settings.
- A background sweep **permanently deletes** a business (and its operational
  data, uploaded files and the owner's global identity) once the 168-hour
  window has passed. The purge is idempotent, so retries or server restarts
  never produce errors or a partial/inconsistent state.
- A Manager or Staff member deleting their account simply **leaves** the
  business: their membership is removed and access revoked, while their global
  account record is retained for audit.

Safety rules enforced here:
- ``verify_effective_database`` is called before every write.
- A global user identity is only ever deleted when it has no other active
  business membership (never when it still belongs to another business).
- Deletion never trusts a client-supplied ``businessId``/``userId``: ownership
  is always derived from trusted records (the authenticated user or the
  registered email).
"""

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from bson import ObjectId

from app.businesses import businesses_collection
from app.database import db, verify_effective_database
from app.invitations import invitations_collection, STATUS_PENDING
from app.refresh_tokens import revoke_all_for_user
from app.security import JWT_SECRET_KEY


logger = logging.getLogger("stockify.account_lifecycle")


users_collection = db["users"]
deletion_collection = db["account_deletion_tokens"]
deletion_jobs_collection = db["business_deletions"]
products_collection = db["products"]
store_settings_collection = db["store_settings"]

deletion_collection.create_index("expiresAt", expireAfterSeconds=0)
deletion_collection.create_index("userId")

deletion_jobs_collection.create_index("businessId")
deletion_jobs_collection.create_index("status")
deletion_jobs_collection.create_index("dueAt")

# Uploaded images (product photos, store logo, member avatars) live on disk
# inside the backend project and are referenced by a relative "/uploads/..."
# URL. They are deleted alongside the business they belong to.
BACKEND_DIR = Path(__file__).resolve().parents[1]
UPLOAD_DIR = BACKEND_DIR / "uploads"

DELETION_TOKEN_EXPIRY_MINUTES = 15

# Exactly 7 days (168 hours) of recovery before permanent deletion.
RECOVERY_WINDOW_HOURS = 168

SCOPE_BUSINESS_CLOSURE = "business_closed"
SCOPE_MEMBERSHIP_REMOVAL = "membership_removed"

# Collections whose documents are owned by a single business and are removed
# when that business is permanently deleted. ``store_settings`` is handled
# separately because it is keyed by ``_id`` = businessId (a string).
BUSINESS_SCOPED_COLLECTIONS = (
    "invitations",
    "activity_logs",
    "products",
    "sales",
    "suppliers",
    "purchase_orders",
    "wastage",
    "transactions",
    "returns",
    "damaged_stock",
    "return_receipts",
    "alert_states",
    "anomaly_acknowledgements",
    "categories",
    "monthly_targets",
    "ownership_transfers",
)


def _now():
    """Naive UTC, matching the other token/OTP collections in this project."""
    return datetime.utcnow()


def _iso_utc(value):
    """ISO-8601 UTC string (``...Z``) for a naive-UTC datetime, or None."""
    if not value:
        return None

    return value.isoformat() + "Z"


def _hash_token(token: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def deletion_scope_for(user) -> str:
    """Admins (owners) schedule their business for deletion; Managers/Staff
    leave it."""
    if user.get("role") == "Admin":
        return SCOPE_BUSINESS_CLOSURE

    return SCOPE_MEMBERSHIP_REMOVAL


def create_deletion_token(user_id, email: str) -> str:
    """Create (or replace) a single-use deletion token and return the raw
    value. Only the HMAC hash is stored."""
    verify_effective_database()

    now = _now()
    raw_token = secrets.token_urlsafe(24)

    deletion_collection.delete_many({"userId": str(user_id)})

    deletion_collection.insert_one({
        "userId": str(user_id),
        "email": email.strip().lower(),
        "tokenHash": _hash_token(raw_token),
        "createdAt": now,
        "expiresAt": now + timedelta(minutes=DELETION_TOKEN_EXPIRY_MINUTES),
    })

    return raw_token


def consume_deletion_token(token: str, user_id):
    """Validate and atomically consume a deletion token for a specific user.

    Matching on both the token hash and the owning user id means a token
    issued to one account can never be used against another (and is not
    burned by a mismatched attempt). Returns the record only on the first
    successful use and only before it expires.
    """
    if not token:
        return None

    record = deletion_collection.find_one_and_delete(
        {"tokenHash": _hash_token(token), "userId": str(user_id)}
    )

    if not record:
        return None

    if record.get("expiresAt") and record["expiresAt"] <= _now():
        return None

    return record


# ---------------------------------------------------------------------------
# Day 0 - business deletion (soft, reversible, 168h)
# ---------------------------------------------------------------------------

def _start_business_deletion(user):
    """Deactivate a business, revoke every member's access and mark it pending
    permanent deletion. Data is retained for exactly 168 hours."""
    now = _now()
    user_id = user["_id"]
    business_id = str(user.get("businessId"))
    email = (user.get("email") or "").strip().lower()
    due_at = now + timedelta(hours=RECOVERY_WINDOW_HOURS)

    if ObjectId.is_valid(business_id):
        businesses_collection.update_one(
            {"_id": ObjectId(business_id)},
            {"$set": {
                "isActive": False,
                "pendingPermanentDeletion": True,
                "deletionScheduledAt": now,
                "deletionDueAt": due_at,
                "deletedBy": str(user_id),
                "deletedByEmail": email,
                # Kept for continuity with the previous archiving fields.
                "archivedAt": now,
                "closedBy": str(user_id),
            }}
        )

    # One durable job per (business, deletion cycle). A recovered business that
    # is deleted again gets a fresh pending job because the previous one is no
    # longer "pending".
    deletion_jobs_collection.update_one(
        {"businessId": business_id, "status": "pending"},
        {
            "$set": {
                "businessId": business_id,
                "ownerId": str(user_id),
                "scheduledAt": now,
                "dueAt": due_at,
                "lastAttemptAt": None,
                "lastError": None,
            },
            "$setOnInsert": {"createdAt": now, "attempts": 0, "status": "pending"},
        },
        upsert=True,
    )

    # Revoke access for every member of the business (owner included).
    member_ids = [
        str(doc["_id"])
        for doc in users_collection.find({"businessId": business_id}, {"_id": 1})
    ]

    users_collection.update_many(
        {"businessId": business_id},
        {
            "$set": {
                "isActive": False,
                "deactivatedAt": now,
                "membershipStatus": "pending_deletion",
            },
            "$inc": {"tokenVersion": 1},
        }
    )

    # Immediately invalidate every refresh session belonging to the business.
    for member_id in member_ids:
        revoke_all_for_user(member_id)

    # Revoke any pending invitations for the business.
    invitations_collection.update_many(
        {"businessId": business_id, "status": STATUS_PENDING},
        {"$set": {"status": "revoked", "revokedAt": now}}
    )

    logger.info("Business %s scheduled for permanent deletion", business_id)

    return {
        "scope": SCOPE_BUSINESS_CLOSURE,
        "businessId": business_id,
        "recoveryDeadline": _iso_utc(due_at),
        "recoveryWindowHours": RECOVERY_WINDOW_HOURS,
    }


def perform_account_deletion(user):
    """Execute the lifecycle for the given user document.

    Admins (owners) schedule their business for permanent deletion (reversible
    for 168 hours). Managers/Staff leave the business immediately.
    """
    verify_effective_database()

    now = _now()
    user_id = user["_id"]
    business_id = user.get("businessId")
    scope = deletion_scope_for(user)

    if scope == SCOPE_BUSINESS_CLOSURE and business_id:
        return _start_business_deletion(user)

    # Manager / Staff leaving: remove membership, keep the account record.
    users_collection.update_one(
        {"_id": user_id},
        {
            "$set": {
                "isActive": False,
                "deactivatedAt": now,
                "membershipStatus": scope,
                "previousBusinessId": business_id,
                "businessId": None,
            },
            "$inc": {"tokenVersion": 1},
        }
    )

    revoke_all_for_user(str(user_id))

    return {"scope": scope}


# ---------------------------------------------------------------------------
# Recovery (within 168 hours)
# ---------------------------------------------------------------------------

def business_recovery_context(email: str):
    """Trusted view of a member's business-deletion state.

    Used by the authentication layer to decide (a) whether to surface the
    recovery flow on login and (b) whether a recovery request/confirmation is
    permitted. Every value is derived from authoritative records only — the
    user document looked up by ``email`` and the business's stored
    ``deletedBy`` / ``deletionDueAt`` markers. A client-supplied role, user id
    or business id is never consulted.

    Returns ``None`` when the email is unknown. Otherwise a dict with:

    - ``pending``  - the member's business is pending permanent deletion
    - ``isOwner``  - this member is the owner that scheduled the deletion
    - ``expired``  - the 168-hour window has elapsed
    - ``businessId``, ``businessName``, ``ownerId``, ``dueAt``
    """
    email = (email or "").strip().lower()

    if not email:
        return None

    user = users_collection.find_one({"email": email})

    if not user:
        return None

    context = {
        "pending": False,
        "isOwner": False,
        "expired": False,
        "businessId": None,
        "businessName": "",
        "ownerId": str(user["_id"]),
        "dueAt": None,
    }

    business_id = user.get("businessId")

    if not business_id or not ObjectId.is_valid(str(business_id)):
        return context

    business = businesses_collection.find_one({"_id": ObjectId(str(business_id))})

    if not business or not business.get("pendingPermanentDeletion"):
        return context

    due_at = business.get("deletionDueAt")

    context.update({
        "pending": True,
        "businessId": str(business_id),
        "businessName": business.get("businessName", ""),
        # Only the exact owner who scheduled the deletion may recover it.
        "isOwner": str(business.get("deletedBy")) == str(user["_id"]),
        "dueAt": due_at,
        "expired": bool(due_at and due_at <= _now()),
    })

    return context


def find_recoverable_business(email: str):
    """Look up a business pending deletion that belongs to ``email``.

    Returns the recoverable-business view only when the caller is the exact
    owner who scheduled the deletion (verified against trusted records, never
    a client-supplied business id or role). Managers and Staff of the same
    business never match. Returns a dict, or ``None`` when nothing matches.
    """
    context = business_recovery_context(email)

    if not context or not context["pending"] or not context["isOwner"]:
        return None

    return {
        "businessId": context["businessId"],
        "businessName": context["businessName"],
        "ownerId": context["ownerId"],
        "dueAt": context["dueAt"],
        "expired": context["expired"],
    }


def recover_business(email: str):
    """Restore a business that is pending permanent deletion.

    Re-verifies ownership and the 168-hour window on the server, then restores
    the original business id, data, memberships and settings. Only records that
    belong to this business are touched.
    """
    verify_effective_database()

    info = find_recoverable_business(email)

    if not info:
        return None

    if info["expired"]:
        # Recovery is refused after the deadline even if the sweep has not run.
        return None

    now = _now()
    business_id = info["businessId"]

    if ObjectId.is_valid(business_id):
        businesses_collection.update_one(
            {"_id": ObjectId(business_id)},
            {
                "$set": {"isActive": True, "recoveredAt": now},
                "$unset": {
                    "pendingPermanentDeletion": "",
                    "deletionScheduledAt": "",
                    "deletionDueAt": "",
                    "deletedBy": "",
                    "deletedByEmail": "",
                    "archivedAt": "",
                    "closedBy": "",
                },
            }
        )

    # Reactivate only the memberships that were suspended by this deletion.
    users_collection.update_many(
        {"businessId": business_id, "membershipStatus": "pending_deletion"},
        {
            "$set": {"isActive": True},
            "$unset": {"membershipStatus": "", "deactivatedAt": ""},
            "$inc": {"tokenVersion": 1},
        }
    )

    deletion_jobs_collection.update_one(
        {"businessId": business_id, "status": "pending"},
        {"$set": {"status": "recovered", "recoveredAt": now}}
    )

    logger.info("Business %s recovered within the 168-hour window", business_id)

    return business_id


# ---------------------------------------------------------------------------
# Permanent deletion (after 168 hours)
# ---------------------------------------------------------------------------

def _has_other_active_membership(user, deleting_business_id: str) -> bool:
    """True when ``user`` still belongs to a different, active business.

    A global identity is never deleted while this is true.
    """
    other_id = user.get("businessId")

    if not other_id or str(other_id) == deleting_business_id:
        return False

    if not ObjectId.is_valid(str(other_id)):
        return False

    other = businesses_collection.find_one({"_id": ObjectId(str(other_id))})

    return bool(other and other.get("isActive"))


def _collect_business_file_urls(business_id: str):
    urls = []

    for product in products_collection.find(
        {"businessId": business_id}, {"image": 1}
    ):
        urls.append(product.get("image"))

    settings = store_settings_collection.find_one(
        {"_id": business_id}, {"logoUrl": 1}
    )

    if settings:
        urls.append(settings.get("logoUrl"))

    for member in users_collection.find({"businessId": business_id}, {"avatarUrl": 1}):
        urls.append(member.get("avatarUrl"))

    return urls


def _delete_uploaded_file(url) -> bool:
    """Delete a single "/uploads/<name>" file. Missing files are ignored and
    any name containing a path separator is refused (no traversal)."""
    if not url or not isinstance(url, str) or not url.startswith("/uploads/"):
        return False

    filename = url[len("/uploads/"):].split("?")[0].split("#")[0]

    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        return False

    path = UPLOAD_DIR / filename

    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        return False

    return False


def purge_business(business_id) -> dict:
    """Permanently delete a business and everything it owns.

    Idempotent: every step is a ``delete_many``/``delete_one`` (or a guarded
    file unlink), so running it twice is harmless and a retry after a partial
    failure simply finishes the remaining work.
    """
    verify_effective_database()

    business_id = str(business_id)
    summary = {"businessId": business_id, "deletedCounts": {}}

    user_docs = list(users_collection.find({"businessId": business_id}))
    emails = sorted({
        (doc.get("email") or "").strip().lower()
        for doc in user_docs
        if doc.get("email")
    })

    # 1. Uploaded business files (product images, store logo, member avatars).
    for url in _collect_business_file_urls(business_id):
        _delete_uploaded_file(url)

    # 2. Business-scoped operational data.
    for name in BUSINESS_SCOPED_COLLECTIONS:
        result = db[name].delete_many({"businessId": business_id})
        summary["deletedCounts"][name] = result.deleted_count

    # store_settings is keyed by _id = businessId (a string).
    settings_result = store_settings_collection.delete_one({"_id": business_id})
    summary["deletedCounts"]["store_settings"] = settings_result.deleted_count

    # 3. Global identities. A user is deleted only when they do not belong to
    #    another active business; otherwise the identity is kept and detached.
    deleted_users = 0

    for user in user_docs:
        user_id = str(user["_id"])

        if _has_other_active_membership(user, business_id):
            users_collection.update_one(
                {"_id": user["_id"]},
                {"$set": {
                    "businessId": None,
                    "isActive": False,
                    "membershipStatus": SCOPE_MEMBERSHIP_REMOVAL,
                }}
            )
            continue

        users_collection.delete_one({"_id": user["_id"]})
        deletion_collection.delete_many({"userId": user_id})
        db["refresh_tokens"].delete_many({"userId": user_id})
        deleted_users += 1

    summary["deletedCounts"]["users"] = deleted_users

    # 4. Orphaned authentication artefacts for the removed identities so the
    #    old email/phone can be reused for fresh registration.
    for email in emails:
        db["email_otps"].delete_many({"email": email})
        db["login_attempts"].delete_many({"identifier": email})

    # 5. The business record itself.
    if ObjectId.is_valid(business_id):
        business_result = businesses_collection.delete_one({"_id": ObjectId(business_id)})
        summary["deletedCounts"]["businesses"] = business_result.deleted_count
    else:
        summary["deletedCounts"]["businesses"] = 0

    removed = sum(
        count for name, count in summary["deletedCounts"].items()
        if name != "businesses"
    )
    logger.info(
        "Permanent deletion purge finished for business %s (%s records removed)",
        business_id, removed
    )

    return summary


def run_due_deletions(now=None, limit: int = 50):
    """Purge every business whose 168-hour window has elapsed.

    Safe to run repeatedly (background sweep, manual run, server restart). A
    failure on one business is recorded and retried on the next sweep without
    affecting the others.
    """
    verify_effective_database()

    now = now or _now()
    results = []

    due_jobs = list(
        deletion_jobs_collection
        .find({"status": "pending", "dueAt": {"$lte": now}})
        .sort("dueAt", 1)
        .limit(limit)
    )

    for job in due_jobs:
        business_id = job.get("businessId")

        try:
            summary = purge_business(business_id)
            deletion_jobs_collection.update_one(
                {"_id": job["_id"]},
                {
                    "$set": {
                        "status": "completed",
                        "completedAt": _now(),
                        "lastAttemptAt": _now(),
                        "lastError": None,
                    },
                    "$inc": {"attempts": 1},
                }
            )
            results.append({
                "businessId": business_id,
                "status": "completed",
                "deletedCounts": summary["deletedCounts"],
            })
        except Exception as error:  # noqa: BLE001 - recorded, then retried
            deletion_jobs_collection.update_one(
                {"_id": job["_id"]},
                {
                    "$set": {
                        "lastAttemptAt": _now(),
                        "lastError": type(error).__name__,
                    },
                    "$inc": {"attempts": 1},
                }
            )
            logger.error(
                "Permanent deletion failed for business %s (%s)",
                business_id, type(error).__name__
            )
            results.append({"businessId": business_id, "status": "failed"})

    return results


def reapply_deletion_ledger() -> dict:
    """Restore-safety: re-erase every business that was permanently deleted.

    Deleting documents from the live MongoDB database does NOT scrub an
    external full-database backup. If such a backup is ever restored, a
    previously deleted tenant could reappear. The ``business_deletions``
    collection is therefore kept as an *erasure ledger*: calling this function
    re-runs the idempotent purge for every business whose deletion already
    completed, so a restored snapshot can never resurrect a deleted tenant.

    Business ids are Mongo ``ObjectId``s and are never re-used, so re-purging
    an old id can only remove that tenant's resurrected records and can never
    affect a different (newly registered) business.
    """
    verify_effective_database()

    replayed = []

    for job in deletion_jobs_collection.find({"status": "completed"}):
        business_id = job.get("businessId")

        if not business_id:
            continue

        purge_business(business_id)
        replayed.append(business_id)

    logger.info(
        "Re-applied the permanent-deletion ledger for %s business(es)",
        len(replayed)
    )

    return {"replayed": replayed, "count": len(replayed)}


# ---------------------------------------------------------------------------
# Legacy adoption (businesses closed by the pre-lifecycle "archive" logic)
# ---------------------------------------------------------------------------

# A pre-lifecycle closure set only these markers: the business is inactive and
# has an ``archivedAt`` timestamp, and it is NOT already pending permanent
# deletion. This narrow signature guarantees active businesses (and businesses
# already inside the new lifecycle) are never matched.
LEGACY_CLOSURE_QUERY = {
    "isActive": False,
    "pendingPermanentDeletion": {"$exists": False},
    "archivedAt": {"$exists": True},
}


def adopt_legacy_business_closures(dry_run: bool = True, business_id=None) -> dict:
    """Adopt pre-lifecycle "archived" businesses into the 7-day lifecycle.

    Businesses closed before this module existed only carried
    ``isActive=False`` / ``archivedAt`` / ``closedBy`` (and their members
    ``isActive=False`` / ``membershipStatus="business_closed"``). They have no
    ``pendingPermanentDeletion`` / ``deletionDueAt`` and no ``business_deletions``
    ledger entry, so the sweeper, the restore-safety replay and the recovery
    flow all ignore them — leaving the owner's email/phone stuck in the unique
    indexes forever.

    This idempotent one-off derives the deletion deadline from ``archivedAt``
    and hands each match to the *existing* lifecycle paths:

    - ``archivedAt + 168h`` in the future -> the owner can recover normally.
    - ``archivedAt + 168h`` in the past   -> ``run_due_deletions`` purges it
      and frees the old email/phone.

    ``dry_run=True`` (the default) performs NO writes and returns the plan.
    """
    query = dict(LEGACY_CLOSURE_QUERY)

    if business_id is not None:
        scoped = str(business_id)
        if not ObjectId.is_valid(scoped):
            return {"dryRun": dry_run, "matched": []}
        query["_id"] = ObjectId(scoped)

    if not dry_run:
        verify_effective_database()

    now = _now()
    matched = []

    for business in businesses_collection.find(query):
        bsid = str(business["_id"])
        base = business.get("archivedAt")
        due = base + timedelta(hours=RECOVERY_WINDOW_HOURS) if base else None

        owner_id = business.get("closedBy")
        owner = None

        if owner_id and ObjectId.is_valid(str(owner_id)):
            owner = users_collection.find_one({"_id": ObjectId(str(owner_id))})

        if owner is None:
            owner = users_collection.find_one({"businessId": bsid, "role": "Admin"})
            owner_id = owner["_id"] if owner else None

        owner_id = str(owner_id) if owner_id else None
        owner_email = (owner.get("email") or "").strip().lower() if owner else None

        members_to_reclassify = users_collection.count_documents({
            "businessId": bsid,
            "membershipStatus": SCOPE_BUSINESS_CLOSURE,
        })

        entry = {
            "businessId": bsid,
            "businessName": business.get("businessName", ""),
            "archivedAt": base,
            "deletionScheduledAt": base,
            "deletionDueAt": due,
            "ownerId": owner_id,
            "ownerEmail": owner_email,
            "membersToReclassify": members_to_reclassify,
            "eligibleForRecovery": bool(due and due > now),
            "action": (
                "recoverable (within 168-hour window)"
                if due and due > now
                else "purge on next sweep (past 168-hour window)"
            ),
        }
        matched.append(entry)

        if dry_run or not due:
            continue

        # Bring this closure into the lifecycle using the same shape as
        # ``_start_business_deletion`` so every existing path recognises it.
        businesses_collection.update_one(
            {"_id": business["_id"]},
            {"$set": {
                "pendingPermanentDeletion": True,
                "deletionScheduledAt": base,
                "deletionDueAt": due,
                "deletedBy": owner_id,
                "deletedByEmail": owner_email,
            }},
        )

        deletion_jobs_collection.update_one(
            {"businessId": bsid, "status": "pending"},
            {
                "$set": {
                    "businessId": bsid,
                    "ownerId": owner_id,
                    "scheduledAt": base,
                    "dueAt": due,
                    "lastAttemptAt": None,
                    "lastError": None,
                },
                "$setOnInsert": {"createdAt": now, "attempts": 0, "status": "pending"},
            },
            upsert=True,
        )

        # Let the existing recovery flow reactivate the members it suspended.
        users_collection.update_many(
            {"businessId": bsid, "membershipStatus": SCOPE_BUSINESS_CLOSURE},
            {"$set": {"membershipStatus": "pending_deletion"}},
        )

    return {
        "dryRun": dry_run,
        "matched": matched,
        "adopted": [entry["businessId"] for entry in matched] if not dry_run else [],
    }


if __name__ == "__main__":
    # Operator entry point. Safe to run repeatedly (e.g. after restoring a
    # backup, or from a cron/task scheduler):
    #   backend/.venv/Scripts/python.exe -m app.account_lifecycle
    #
    # Legacy adoption (dry-run by default; pass --apply to write):
    #   python -m app.account_lifecycle --legacy-closures
    #   python -m app.account_lifecycle --legacy-closures --business-id <id> --apply
    import argparse
    import json

    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser(
        description="Business deletion lifecycle operator tasks."
    )
    parser.add_argument(
        "--legacy-closures",
        action="store_true",
        help="Adopt pre-lifecycle archived businesses into the 7-day lifecycle.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="With --legacy-closures, write changes (default is dry-run).",
    )
    parser.add_argument(
        "--business-id",
        default=None,
        help="Restrict --legacy-closures to a single business id.",
    )
    args = parser.parse_args()

    if args.legacy_closures:
        result = adopt_legacy_business_closures(
            dry_run=not args.apply,
            business_id=args.business_id,
        )
        print(json.dumps(result, default=str, indent=2))
    else:
        due = run_due_deletions()
        replay = reapply_deletion_ledger()

        print(f"Due deletions processed: {len(due)}")
        print(f"Erasure ledger re-applied: {replay['count']}")
