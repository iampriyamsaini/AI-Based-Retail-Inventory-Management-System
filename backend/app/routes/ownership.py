
"""Business ownership-transfer endpoints.

Security properties (all enforced server-side):

- Only an Admin (the current Owner) may initiate/verify/cancel a transfer.
  Managers and Staff always receive 403.
- Fresh authentication: the Owner must re-enter their password.
- Email OTP: the Owner must prove control of their email address.
- Explicit acceptance: the recipient must actively accept using a single-use,
  expiring token delivered to their email.
- Atomic handover: the recipient is promoted and the previous Owner demoted
  in one transaction, so the business is never left without an Owner.
- The recipient gains **no** access to business data until the transfer
  transaction commits (their membership/role is only written then).
"""

import os
import re
from datetime import datetime, timezone
from html import escape

from bson import ObjectId
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.audit import record_activity
from app.businesses import businesses_collection
from app.database import db, client, verify_effective_database
from app.dependencies import require_roles, get_business_id
from app.email_service import send_email
from app.otp_service import create_email_otp, verify_email_otp
from app.ownership import (
    STATUS_AWAITING_OTP,
    STATUS_COMPLETED,
    STATUS_PENDING_RECIPIENT,
    cancel_transfer,
    create_transfer,
    find_pending_by_token,
    generate_ownership_token,
    get_transfer,
    mark_owner_verified,
    ownership_transfers_collection,
)
from app.routes.auth import normalize_email, normalize_phone
from app.security import decode_access_token, hash_password, verify_password


router = APIRouter(prefix="/ownership", tags=["Ownership Transfer"])

users_collection = db["users"]

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")


class InitiateTransferRequest(BaseModel):
    recipientEmail: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class VerifyTransferRequest(BaseModel):
    transferId: str = Field(min_length=1, max_length=64)
    otp: str = Field(pattern=r"^\d{6}$")


class CancelTransferRequest(BaseModel):
    transferId: str = Field(min_length=1, max_length=64)


class AcceptTransferRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    fullName: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=30)
    password: str = Field(default="", max_length=128)
    confirmPassword: str = Field(default="", max_length=128)


def _validate_password(password: str, confirm: str):
    if password != confirm:
        raise HTTPException(status_code=422, detail="Passwords do not match")

    if (
        not re.search(r"[A-Z]", password)
        or not re.search(r"[a-z]", password)
        or not re.search(r"\d", password)
        or not re.search(r"[^A-Za-z0-9\s]", password)
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Password must contain at least one uppercase letter, one "
                "lowercase letter, one number and one special symbol."
            ),
        )


def _optional_user(authorization):
    """Resolve the caller from a Bearer header when present, else None.

    Used by the public accept endpoint so an already-registered recipient
    must be authenticated as themselves before they can take ownership.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        return None

    token = authorization.split(" ", 1)[1].strip()

    try:
        payload = decode_access_token(token)
        user_id = payload.get("sub")
    except Exception:
        return None

    if not user_id or not ObjectId.is_valid(user_id):
        return None

    user = users_collection.find_one({"_id": ObjectId(user_id)})

    if (
        not user
        or user.get("emailVerified") is not True
        or user.get("isActive") is not True
        or int(payload.get("ver", 0) or 0) != int(user.get("tokenVersion", 0) or 0)
    ):
        return None

    return user


def send_owner_otp_email(email, otp, business_name):
    safe_otp = escape(otp)
    safe_business = escape(business_name or "your business")

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto">
        <h2>Confirm ownership transfer</h2>
        <p>You requested to transfer ownership of <b>{safe_business}</b>.</p>
        <p>Enter this verification code to continue:</p>
        <h1 style="letter-spacing:8px">{safe_otp}</h1>
        <p>This code expires in 5 minutes and can be used once.</p>
        <p>If you did not request this, change your password immediately.</p>
    </div>
    """

    text_content = (
        f"Confirm the ownership transfer of {business_name}. "
        f"Verification code: {otp} (expires in 5 minutes, single use)."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Ownership transfer verification",
        html_content=html_content,
        text_content=text_content,
    )


def send_recipient_transfer_email(email, token, business_name, owner_email):
    accept_link = f"{FRONTEND_URL}/accept-ownership?token={token}"
    safe_link = escape(accept_link, quote=True)

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto">
        <h2>You have been invited to own a business</h2>
        <p><b>{escape(owner_email)}</b> wants to transfer ownership of
        <b>{escape(business_name or 'their business')}</b> to you on Stockify AI.</p>
        <p>Click the button below to review and accept the transfer:</p>
        <p><a href="{safe_link}" style="display:inline-block;padding:12px 20px;background:#0f766e;color:#fff;border-radius:8px;text-decoration:none">Accept Ownership</a></p>
        <p>Or paste this link in your browser:</p>
        <p style="word-break:break-all">{safe_link}</p>
        <p>This link expires in 72 hours and can be used once.</p>
        <p>If you were not expecting this, you can ignore this email.</p>
    </div>
    """

    text_content = (
        f"{owner_email} wants to transfer ownership of {business_name} to you "
        f"on Stockify AI. Review and accept here: {accept_link} "
        "(expires in 72 hours, single use)."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Business ownership transfer",
        html_content=html_content,
        text_content=text_content,
    )


def send_transfer_complete_email(email, business_name, role):
    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto">
        <h2>Ownership transfer complete</h2>
        <p>The ownership transfer for <b>{escape(business_name or 'your business')}</b>
        is complete. Your role is now <b>{escape(role)}</b>.</p>
    </div>
    """

    text_content = (
        f"Ownership transfer for {business_name} is complete. "
        f"Your role is now {role}."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Ownership transfer complete",
        html_content=html_content,
        text_content=text_content,
    )


def _business_name(business_id):
    if not ObjectId.is_valid(business_id):
        return ""

    business = businesses_collection.find_one({"_id": ObjectId(business_id)})

    return (business or {}).get("businessName", "") or ""


@router.post("/transfer/initiate", status_code=status.HTTP_202_ACCEPTED)
def initiate_transfer(
    data: InitiateTransferRequest,
    current_user=Depends(require_roles("Admin")),
):
    """Step 1: re-authenticate the Owner and send an email OTP."""
    business_id = get_business_id(current_user)

    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(status_code=404, detail="Account not found")

    # Fresh authentication: the Owner must confirm their current password.
    if not verify_password(data.password, user.get("passwordHash", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Password confirmation failed. Please re-enter your password.",
        )

    recipient_email = normalize_email(data.recipientEmail)

    if recipient_email == (user.get("email", "") or "").strip().lower():
        raise HTTPException(
            status_code=400,
            detail="You already own this business.",
        )

    verify_effective_database()

    transfer_id = create_transfer(
        business_id,
        user["_id"],
        user.get("email", ""),
        recipient_email,
    )

    try:
        otp = create_email_otp(user.get("email", ""))
        send_owner_otp_email(
            user.get("email", ""), otp, _business_name(business_id)
        )
    except Exception:
        cancel_transfer(business_id, transfer_id)
        raise HTTPException(
            status_code=503,
            detail="Unable to send the verification email. Please try again.",
        )

    return {
        "transferId": transfer_id,
        "recipientEmail": recipient_email,
        "ownerEmail": user.get("email", ""),
        "message": "A verification code has been sent to your email.",
    }


@router.post("/transfer/verify")
def verify_transfer(
    data: VerifyTransferRequest,
    current_user=Depends(require_roles("Admin")),
):
    """Step 2: verify the Owner's OTP and email the recipient a token."""
    business_id = get_business_id(current_user)

    transfer = get_transfer(business_id, data.transferId)

    if not transfer or str(transfer.get("initiatedBy")) != current_user["id"]:
        raise HTTPException(status_code=404, detail="Transfer request not found")

    if transfer.get("status") != STATUS_AWAITING_OTP:
        raise HTTPException(
            status_code=400,
            detail="This transfer is no longer awaiting verification.",
        )

    owner_email = transfer.get("initiatedByEmail", "")

    if not verify_email_otp(owner_email, data.otp):
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired verification code",
        )

    raw_token = generate_ownership_token()

    updated = mark_owner_verified(data.transferId, raw_token)

    if not updated:
        raise HTTPException(
            status_code=409,
            detail="This transfer has already been processed.",
        )

    try:
        send_recipient_transfer_email(
            transfer["recipientEmail"],
            raw_token,
            _business_name(business_id),
            owner_email,
        )
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to send the transfer email. Please try again.",
        )

    return {
        "recipientEmail": transfer["recipientEmail"],
        "message": "Verification complete. An acceptance email has been sent to the recipient.",
    }


@router.post("/transfer/cancel")
def cancel_transfer_endpoint(
    data: CancelTransferRequest,
    current_user=Depends(require_roles("Admin")),
):
    business_id = get_business_id(current_user)

    transfer = get_transfer(business_id, data.transferId)

    if not transfer or str(transfer.get("initiatedBy")) != current_user["id"]:
        raise HTTPException(status_code=404, detail="Transfer request not found")

    if not cancel_transfer(business_id, data.transferId):
        raise HTTPException(
            status_code=400,
            detail="This transfer is no longer pending.",
        )

    return {"message": "Transfer cancelled"}


@router.get("/transfer/details")
def transfer_details(token: str):
    """Public metadata for the acceptance page (never exposes the business)."""
    transfer = find_pending_by_token(token)

    if not transfer:
        raise HTTPException(
            status_code=404,
            detail="This transfer is invalid, expired or has already been used",
        )

    existing = users_collection.find_one({"email": transfer["recipientEmail"]})

    return {
        "valid": True,
        "email": transfer["recipientEmail"],
        "businessName": _business_name(transfer["businessId"]),
        "hasAccount": bool(existing),
    }


@router.post("/transfer/accept", status_code=status.HTTP_201_CREATED)
def accept_transfer(
    data: AcceptTransferRequest,
    authorization: str = Header(default=None),
):
    """Step 3: the recipient accepts and the handover is committed atomically."""
    transfer = find_pending_by_token(data.token)

    if not transfer:
        raise HTTPException(
            status_code=404,
            detail="This transfer is invalid, expired or has already been used",
        )

    business_id = transfer["businessId"]
    recipient_email = transfer["recipientEmail"]
    previous_owner_id = transfer.get("initiatedBy")

    caller = _optional_user(authorization)
    existing = users_collection.find_one({"email": recipient_email})

    now = datetime.now(timezone.utc)

    if existing:
        # An already-registered recipient must be authenticated as themselves,
        # which proves both identity and email control.
        if not caller or str(caller["_id"]) != str(existing["_id"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "Please sign in with the invited email address to accept "
                    "this ownership transfer."
                ),
            )

        # Never leave another business without its Owner.
        if (
            existing.get("businessId")
            and str(existing["businessId"]) != str(business_id)
            and existing.get("role") == "Admin"
            and existing.get("isActive") is True
            and existing.get("emailVerified") is True
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "The recipient currently owns another business. They must "
                    "transfer or close that business before accepting."
                ),
            )

        recipient_id = existing["_id"]
        new_recipient = None
    else:
        # A brand-new recipient registers here. The token was delivered to
        # this email, so email ownership is proven by holding it.
        _validate_password(data.password, data.confirmPassword)

        full_name = (data.fullName or "").strip()

        if len(full_name) < 2:
            raise HTTPException(
                status_code=422, detail="Full name must be at least 2 characters"
            )

        phone = normalize_phone(data.phone)

        phone_conditions = [{"phone": phone}, {"phoneNormalized": phone}]

        if phone.startswith("+91"):
            phone_conditions.append({"phone": phone[3:]})

        if users_collection.find_one({"$or": phone_conditions}):
            raise HTTPException(
                status_code=409,
                detail="An account with this phone number already exists",
            )

        new_recipient = {
            "fullName": full_name,
            "email": recipient_email,
            "phone": phone,
            "phoneNormalized": phone,
            "passwordHash": hash_password(data.password),
            "role": "Admin",
            "isActive": True,
            "emailVerified": True,
            "businessId": business_id,
            # New accounts start on Light; the theme is a per-user preference
            # and is never shared across the business.
            "theme": "light",
            "createdAt": now,
        }
        recipient_id = ObjectId()

    business = businesses_collection.find_one(
        {"_id": ObjectId(business_id)} if ObjectId.is_valid(str(business_id)) else None
    )

    if not business:
        raise HTTPException(status_code=404, detail="Business not found")

    verify_effective_database()

    business_name = business.get("businessName", "") or ""

    try:
        with client.start_session() as session:

            def transaction_operation(active_session):
                # Consume the token atomically: exactly one acceptance can win,
                # and only before it expires.
                consumed = ownership_transfers_collection.find_one_and_update(
                    {
                        "_id": transfer["_id"],
                        "status": STATUS_PENDING_RECIPIENT,
                        "expiresAt": {"$gt": datetime.utcnow()},
                    },
                    {"$set": {
                        "status": STATUS_COMPLETED,
                        "completedAt": datetime.utcnow(),
                        "completedByUserId": str(recipient_id),
                    }},
                    session=active_session,
                )

                if not consumed:
                    raise HTTPException(
                        status_code=409,
                        detail="This transfer is no longer valid",
                    )

                if new_recipient is not None:
                    users_collection.insert_one(
                        {"_id": recipient_id, **new_recipient},
                        session=active_session,
                    )

                # Promote the recipient first, then demote the previous Owner,
                # inside one transaction so the business always has an Owner.
                users_collection.update_one(
                    {"_id": recipient_id},
                    {"$set": {
                        "role": "Admin",
                        "businessId": business_id,
                        "isActive": True,
                        "emailVerified": True,
                        "ownershipTransferredAt": now,
                    }},
                    session=active_session,
                )

                if ObjectId.is_valid(str(previous_owner_id)):
                    previous_owner = users_collection.find_one(
                        {"_id": ObjectId(str(previous_owner_id))},
                        session=active_session,
                    )

                    if (
                        previous_owner
                        and str(previous_owner.get("businessId")) == str(business_id)
                    ):
                        users_collection.update_one(
                            {"_id": previous_owner["_id"]},
                            {"$set": {"role": "Manager"}},
                            session=active_session,
                        )

                record_activity(
                    business_id,
                    recipient_id,
                    recipient_email,
                    "ownership_transferred",
                    {
                        "previousOwnerEmail": transfer.get("initiatedByEmail", ""),
                        "newOwnerEmail": recipient_email,
                        "businessName": business_name,
                    },
                    session=active_session,
                )

            session.with_transaction(transaction_operation)

    except DuplicateKeyError:
        raise HTTPException(
            status_code=409,
            detail="An account with these details already exists",
        )
    except PyMongoError:
        raise HTTPException(
            status_code=500,
            detail="Unable to complete the ownership transfer. Please try again.",
        )

    # Best-effort notifications; the transfer is already committed.
    for email, role in (
        (recipient_email, "Admin"),
        (transfer.get("initiatedByEmail", ""), "Manager"),
    ):
        if not email:
            continue
        try:
            send_transfer_complete_email(email, business_name, role)
        except Exception:
            pass

    return {
        "message": "Ownership transferred successfully.",
        "businessName": business_name,
    }
