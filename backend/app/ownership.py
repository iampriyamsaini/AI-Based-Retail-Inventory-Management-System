
"""Secure business-ownership transfer primitives.

The transfer is a multi-step, verified handshake:

1. The current Owner re-confirms their password (fresh authentication) and
   an email OTP is sent to the Owner. A transfer request record is created
   in the ``awaiting_owner_otp`` state with a short expiry.
2. The Owner submits the OTP. Only then is a single-use, expiring recipient
   token minted (stored only as an HMAC hash) and emailed to the recipient.
3. The recipient accepts with the token. The token is consumed atomically
   inside the same transaction that promotes the recipient and demotes the
   previous Owner, so the business is never left without an Owner and a
   token can never be replayed.

Managers and Staff can never reach step 1 (enforced by the route's role
dependency); only an Admin may initiate a transfer.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from bson import ObjectId
from pymongo import ReturnDocument

from app.database import db
from app.security import JWT_SECRET_KEY


ownership_transfers_collection = db["ownership_transfers"]

ownership_transfers_collection.create_index("businessId")
ownership_transfers_collection.create_index("recipientEmail")
# A token hash, when present, is globally unique (sparse so the
# awaiting-OTP stage documents without a token do not collide).
ownership_transfers_collection.create_index(
    "tokenHash", unique=True, sparse=True
)
# Expired / abandoned transfers are removed automatically.
ownership_transfers_collection.create_index("expiresAt", expireAfterSeconds=0)


# The OTP stage must be completed quickly; the recipient then has a longer
# window to accept the (already verified by the Owner) transfer.
OWNER_OTP_STAGE_MINUTES = 30
RECIPIENT_ACCEPT_HOURS = 72

STATUS_AWAITING_OTP = "awaiting_owner_otp"
STATUS_PENDING_RECIPIENT = "pending_recipient"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"

ACTIVE_STATUSES = (STATUS_AWAITING_OTP, STATUS_PENDING_RECIPIENT)


def hash_ownership_token(token: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def generate_ownership_token() -> str:
    return secrets.token_urlsafe(32)


def create_transfer(
    business_id,
    initiated_by_id,
    initiated_by_email,
    recipient_email,
):
    """Create a fresh transfer request and return its id.

    Any previous in-flight transfer for the business is cancelled first so
    two conflicting transfers can never be accepted at once.
    """
    now = datetime.utcnow()

    ownership_transfers_collection.update_many(
        {"businessId": business_id, "status": {"$in": list(ACTIVE_STATUSES)}},
        {"$set": {"status": STATUS_CANCELLED, "cancelledAt": now}},
    )

    document = {
        "businessId": business_id,
        "initiatedBy": str(initiated_by_id),
        "initiatedByEmail": (initiated_by_email or "").strip().lower(),
        "recipientEmail": recipient_email.strip().lower(),
        "status": STATUS_AWAITING_OTP,
        "createdAt": now,
        "expiresAt": now + timedelta(minutes=OWNER_OTP_STAGE_MINUTES),
    }

    result = ownership_transfers_collection.insert_one(document)

    return str(result.inserted_id)


def get_transfer(business_id, transfer_id):
    if not ObjectId.is_valid(transfer_id):
        return None

    return ownership_transfers_collection.find_one({
        "_id": ObjectId(transfer_id),
        "businessId": business_id,
    })


def mark_owner_verified(transfer_id, raw_token):
    """Move a transfer from the OTP stage to the recipient stage.

    Only the HMAC hash of the token is stored. The transfer becomes
    acceptable exactly once.
    """
    now = datetime.utcnow()

    return ownership_transfers_collection.find_one_and_update(
        {"_id": ObjectId(transfer_id), "status": STATUS_AWAITING_OTP},
        {"$set": {
            "tokenHash": hash_ownership_token(raw_token),
            "status": STATUS_PENDING_RECIPIENT,
            "verifiedAt": now,
            "expiresAt": now + timedelta(hours=RECIPIENT_ACCEPT_HOURS),
        }},
        return_document=ReturnDocument.AFTER,
    )


def find_pending_by_token(token: str):
    if not token:
        return None

    record = ownership_transfers_collection.find_one({
        "tokenHash": hash_ownership_token(token)
    })

    if not record:
        return None

    if record.get("status") != STATUS_PENDING_RECIPIENT:
        return None

    if record.get("expiresAt") and record["expiresAt"] <= datetime.utcnow():
        return None

    return record


def cancel_transfer(business_id, transfer_id):
    result = ownership_transfers_collection.update_one(
        {"_id": ObjectId(transfer_id), "businessId": business_id,
         "status": {"$in": list(ACTIVE_STATUSES)}},
        {"$set": {"status": STATUS_CANCELLED, "cancelledAt": datetime.utcnow()}},
    )

    return result.modified_count == 1
