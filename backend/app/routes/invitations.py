
import os
import re
from datetime import datetime, timezone
from html import escape

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from app.businesses import businesses_collection
from app.database import db, verify_effective_database
from app.dependencies import require_roles, get_business_id
from app.email_service import send_email
from app.invitations import (
    INVITABLE_ROLES,
    create_invitation,
    find_pending_by_token,
    mark_accepted,
    resend_invitation,
    revoke_invitation,
    serialize_invitation,
    invitations_collection
)
from app.routes.auth import normalize_email, normalize_phone
from app.security import hash_password


router = APIRouter(prefix="/invitations", tags=["Invitations"])

users_collection = db["users"]

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")


class InvitationRequest(BaseModel):
    email: str = Field(max_length=254)
    role: str = Field(min_length=2, max_length=20)


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    fullName: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=7, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    confirmPassword: str = Field(min_length=8, max_length=128)


def send_invitation_email(to_email, token, business_name, role):
    """Send the invitation email. Defined as a module-level function so it
    can be replaced during testing; the raw token only ever travels in the
    email, never in the API response."""
    invite_link = f"{FRONTEND_URL}/accept-invitation?token={token}"

    safe_link = escape(invite_link, quote=True)

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto">
        <h2>You have been invited to Stockify AI</h2>
        <p><b>{escape(business_name)}</b> has invited you to join as <b>{escape(role)}</b>.</p>
        <p>Click the button below to create your account:</p>
        <p><a href="{safe_link}" style="display:inline-block;padding:12px 20px;background:#0f766e;color:#fff;border-radius:8px;text-decoration:none">Accept Invitation</a></p>
        <p>Or paste this link in your browser:</p>
        <p style="word-break:break-all">{safe_link}</p>
        <p>This invitation expires in 48 hours and can be used once.</p>
        <p>If you were not expecting this invitation, you can ignore this email.</p>
    </div>
    """

    text_content = (
        f"{business_name} has invited you to join Stockify AI as {role}. "
        f"Accept your invitation here: {invite_link} "
        "(expires in 48 hours, single use)."
    )

    send_email(
        to_email=to_email,
        subject="Stockify AI - Invitation to join",
        html_content=html_content,
        text_content=text_content
    )


def _validate_invitation_id(invitation_id: str):
    if not ObjectId.is_valid(invitation_id):
        raise HTTPException(status_code=400, detail="Invalid invitation ID")
    return ObjectId(invitation_id)


@router.get("/")
def list_invitations(current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    invitations = invitations_collection.find(
        {"businessId": business_id}
    ).sort("createdAt", -1)

    return [serialize_invitation(invitation) for invitation in invitations]


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_invitation_endpoint(
    data: InvitationRequest,
    current_user=Depends(require_roles("Admin", "Manager"))
):
    business_id = get_business_id(current_user)

    email = normalize_email(data.email)

    if data.role not in INVITABLE_ROLES:
        raise HTTPException(
            status_code=422,
            detail="Invitations may only grant the Staff or Manager role"
        )

    existing_user = users_collection.find_one({
        "email": email,
        "businessId": business_id
    })

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="This person is already part of your business"
        )

    if users_collection.find_one({"email": email}):
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists"
        )

    invitation_id, raw_token = create_invitation(
        business_id,
        email,
        data.role,
        current_user["fullName"]
    )

    business = businesses_collection.find_one({"_id": ObjectId(business_id)})
    business_name = business.get("businessName", "Stockify AI") if business else "Stockify AI"

    try:
        send_invitation_email(email, raw_token, business_name, data.role)
    except Exception:
        revoke_invitation(business_id, ObjectId(invitation_id))
        raise HTTPException(
            status_code=503,
            detail="Unable to send the invitation email. Please try again."
        )

    invitation = invitations_collection.find_one({"_id": ObjectId(invitation_id)})

    return {
        "message": "Invitation sent",
        "invitation": serialize_invitation(invitation)
    }


@router.post("/{invitation_id}/resend")
def resend_invitation_endpoint(
    invitation_id: str,
    current_user=Depends(require_roles("Admin", "Manager"))
):
    business_id = get_business_id(current_user)
    invitation_oid = _validate_invitation_id(invitation_id)

    raw_token, invitation = resend_invitation(business_id, invitation_oid)

    if not invitation:
        raise HTTPException(
            status_code=404,
            detail="Pending invitation not found"
        )

    business = businesses_collection.find_one({"_id": ObjectId(business_id)})
    business_name = business.get("businessName", "Stockify AI") if business else "Stockify AI"

    try:
        send_invitation_email(
            invitation["email"],
            raw_token,
            business_name,
            invitation["role"]
        )
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to send the invitation email. Please try again."
        )

    return {
        "message": "Invitation resent",
        "invitation": serialize_invitation(invitation)
    }


@router.delete("/{invitation_id}")
def revoke_invitation_endpoint(
    invitation_id: str,
    current_user=Depends(require_roles("Admin", "Manager"))
):
    business_id = get_business_id(current_user)
    invitation_oid = _validate_invitation_id(invitation_id)

    if not revoke_invitation(business_id, invitation_oid):
        raise HTTPException(
            status_code=404,
            detail="Pending invitation not found"
        )

    return {"message": "Invitation revoked"}


@router.get("/verify")
def verify_invitation(token: str):
    invitation = find_pending_by_token(token)

    if not invitation:
        raise HTTPException(
            status_code=404,
            detail="This invitation is invalid, expired or has already been used"
        )

    business = businesses_collection.find_one({
        "_id": ObjectId(invitation["businessId"])
    })

    return {
        "valid": True,
        "email": invitation["email"],
        "role": invitation["role"],
        "businessName": business.get("businessName", "") if business else "",
        "expiresAt": invitation.get("expiresAt")
    }


@router.post("/accept", status_code=status.HTTP_201_CREATED)
def accept_invitation(data: AcceptInvitationRequest):
    invitation = find_pending_by_token(data.token)

    if not invitation:
        raise HTTPException(
            status_code=404,
            detail="This invitation is invalid, expired or has already been used"
        )

    if data.password != data.confirmPassword:
        raise HTTPException(status_code=422, detail="Passwords do not match")

    if (
        not re.search(r"[A-Z]", data.password)
        or not re.search(r"[a-z]", data.password)
        or not re.search(r"\d", data.password)
        or not re.search(r"[^A-Za-z0-9\s]", data.password)
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Password must contain at least one uppercase letter, one "
                "lowercase letter, one number and one special symbol."
            )
        )

    # The email and role come exclusively from the invitation record, so an
    # invited user cannot choose their identity or escalate their role.
    email = invitation["email"]
    role = invitation["role"]

    if role not in INVITABLE_ROLES:
        raise HTTPException(status_code=400, detail="Invalid invitation role")

    phone = normalize_phone(data.phone)

    if users_collection.find_one({"email": email}):
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists"
        )

    phone_conditions = [{"phone": phone}, {"phoneNormalized": phone}]

    if phone.startswith("+91"):
        phone_conditions.append({"phone": phone[3:]})

    if users_collection.find_one({"$or": phone_conditions}):
        raise HTTPException(
            status_code=409,
            detail="An account with this phone number already exists"
        )

    verify_effective_database()

    user = {
        "fullName": data.fullName.strip(),
        "email": email,
        "phone": phone,
        "phoneNormalized": phone,
        "passwordHash": hash_password(data.password),
        "role": role,
        "isActive": True,
        "emailVerified": True,
        "businessId": invitation["businessId"],
        # New accounts start on Light; the theme is a per-user preference and is
        # never shared across the business.
        "theme": "light",
        "createdAt": datetime.now(timezone.utc)
    }

    try:
        users_collection.insert_one(user)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=409,
            detail="An account with these details already exists"
        )

    mark_accepted(invitation["_id"])

    return {"message": "Invitation accepted. You can now log in."}
