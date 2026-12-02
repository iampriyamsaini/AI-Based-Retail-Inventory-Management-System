
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from pymongo import ReturnDocument

from app.database import db
from app.security import JWT_SECRET_KEY


invitations_collection = db["invitations"]

invitations_collection.create_index("businessId")
invitations_collection.create_index("email")
invitations_collection.create_index("tokenHash", unique=True)
# Automatically remove expired invitations from the collection.
invitations_collection.create_index("expiresAt", expireAfterSeconds=0)


INVITATION_EXPIRY_HOURS = 48

# Only non-privileged roles may ever be granted through an invitation.
# Admin is never invitable: the first owner is secured as Admin by the
# backend, and existing Admins cannot create more Admins via invitations.
INVITABLE_ROLES = {"Staff", "Manager"}

STATUS_PENDING = "pending"
STATUS_ACCEPTED = "accepted"
STATUS_REVOKED = "revoked"


def hash_invitation_token(token: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def generate_invitation_token() -> str:
    return secrets.token_urlsafe(32)


def _new_invitation_document(business_id, email, role, invited_by):
    now = datetime.utcnow()

    return {
        "businessId": business_id,
        "email": email,
        "role": role,
        "status": STATUS_PENDING,
        "invitedBy": invited_by,
        "createdAt": now,
        "expiresAt": now + timedelta(hours=INVITATION_EXPIRY_HOURS)
    }


def create_invitation(business_id, email, role, invited_by):
    """Create a fresh invitation and return (invitation_id, raw_token).

    Any previous pending invitation for the same business and email is
    revoked first so that duplicate invitations can never be reused.
    The raw token is returned only so the caller can build the invite
    email; it is never stored or returned through the API.
    """
    if role not in INVITABLE_ROLES:
        raise ValueError("This role cannot be invited")

    email = email.strip().lower()

    invitations_collection.update_many(
        {
            "businessId": business_id,
            "email": email,
            "status": STATUS_PENDING
        },
        {"$set": {"status": STATUS_REVOKED, "revokedAt": datetime.utcnow()}}
    )

    raw_token = generate_invitation_token()

    document = _new_invitation_document(
        business_id, email, role, invited_by
    )
    document["tokenHash"] = hash_invitation_token(raw_token)

    result = invitations_collection.insert_one(document)

    return str(result.inserted_id), raw_token


def resend_invitation(business_id, invitation_id):
    """Issue a brand new token for an existing pending invitation."""
    raw_token = generate_invitation_token()

    now = datetime.utcnow()

    updated = invitations_collection.find_one_and_update(
        {
            "_id": invitation_id,
            "businessId": business_id,
            "status": STATUS_PENDING
        },
        {
            "$set": {
                "tokenHash": hash_invitation_token(raw_token),
                "expiresAt": now + timedelta(hours=INVITATION_EXPIRY_HOURS),
                "updatedAt": now
            }
        },
        return_document=ReturnDocument.AFTER
    )

    if not updated:
        return None, None

    return raw_token, updated


def revoke_invitation(business_id, invitation_id):
    result = invitations_collection.update_one(
        {
            "_id": invitation_id,
            "businessId": business_id,
            "status": STATUS_PENDING
        },
        {"$set": {"status": STATUS_REVOKED, "revokedAt": datetime.utcnow()}}
    )

    return result.modified_count == 1


def find_pending_by_token(token: str):
    if not token:
        return None

    invitation = invitations_collection.find_one({
        "tokenHash": hash_invitation_token(token)
    })

    if not invitation:
        return None

    if invitation.get("status") != STATUS_PENDING:
        return None

    if invitation.get("expiresAt") and invitation["expiresAt"] <= datetime.utcnow():
        return None

    return invitation


def mark_accepted(invitation_id):
    """Atomically accept an invitation; returns True only once."""
    result = invitations_collection.update_one(
        {"_id": invitation_id, "status": STATUS_PENDING},
        {"$set": {"status": STATUS_ACCEPTED, "acceptedAt": datetime.utcnow()}}
    )

    return result.modified_count == 1


def serialize_invitation(invitation):
    if not invitation:
        return None

    return {
        "id": str(invitation["_id"]),
        "email": invitation.get("email", ""),
        "role": invitation.get("role", ""),
        "status": invitation.get("status", ""),
        "invitedBy": invitation.get("invitedBy", ""),
        "createdAt": invitation.get("createdAt"),
        "expiresAt": invitation.get("expiresAt")
    }
