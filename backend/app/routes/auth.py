
import logging
import re
from datetime import datetime, timezone
from html import escape
from typing import Optional

import phonenumbers
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import db, verify_effective_database
from app.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    create_access_token,
    hash_password,
    verify_password,
)
from app.dependencies import get_current_user
from app.timeutils import (
    default_timezone_for_country,
    normalize_timezone,
    resolve_timezone,
    stored_timezone_name,
    timezone_name,
)
from app.refresh_tokens import (
    issue_refresh_token,
    consume_refresh_token,
    revoke_refresh_token,
    revoke_all_for_user,
)
from app.businesses import businesses_collection, create_business
from app.email_service import send_email
from app.otp_service import create_email_otp, verify_email_otp
from app.password_reset import (
    apply_password_reset,
    clear_account_reset_artifacts,
    consume_recovery_proof,
    issue_recovery_proof,
    otp_delivery_limit_message,
    release_otp_delivery,
    resend_reset_otp,
    reserve_otp_delivery,
    restriction_message,
    restriction_state,
    start_reset_request,
    verify_reset_otp,
)
from app.password_change import (
    apply_password_change,
    password_change_limit_message,
    password_change_state,
)
from app.account_lifecycle import (
    RECOVERY_WINDOW_HOURS,
    SCOPE_BUSINESS_CLOSURE,
    business_recovery_context,
    consume_deletion_token,
    create_deletion_token,
    deletion_scope_for,
    perform_account_deletion,
    recover_business,
)
from app.rate_limit import (
    enforce_login_rate_limit,
    register_failed_login,
    clear_login_attempts
)


router = APIRouter(prefix="/auth", tags=["Authentication"])

logger = logging.getLogger("stockify.auth")

users_collection = db["users"]

users_collection.create_index("email", unique=True)

users_collection.create_index("businessId")

users_collection.create_index(
    "phoneNormalized",
    unique=True,
    partialFilterExpression={
        "phoneNormalized": {"$type": "string"}
    }
)


class RegisterRequest(BaseModel):
    fullName: str = Field(min_length=2, max_length=100)
    email: str = Field(max_length=254)
    phone: str = Field(min_length=7, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    confirmPassword: str = Field(min_length=8, max_length=128)
    businessName: str = Field(min_length=2, max_length=150)
    businessType: str = Field(min_length=2, max_length=100)
    # The device/browser IANA timezone (e.g. "Asia/Kolkata") captured on the
    # client. Optional: the country calling code in the phone number provides
    # the country, and a country-based default is used if this is unavailable.
    timezone: Optional[str] = Field(default=None, max_length=64)


class VerifyOTPRequest(BaseModel):
    email: str = Field(max_length=254)
    otp: str = Field(pattern=r"^\d{6}$")


class ResendOTPRequest(BaseModel):
    email: str = Field(max_length=254)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)
    # Device/browser IANA timezone. Accepted for backward compatibility with
    # older clients but deliberately NOT applied: login must never change the
    # business's authoritative timezone.
    timezone: Optional[str] = Field(default=None, max_length=64)


class ProfileUpdateRequest(BaseModel):
    fullName: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=30)
    jobDesignation: Optional[str] = Field(default=None, max_length=100)
    department: Optional[str] = Field(default=None, max_length=100)
    avatarUrl: Optional[str] = Field(default=None, max_length=500)
    # Allow the stored timezone to be corrected/updated by the user.
    timezone: Optional[str] = Field(default=None, max_length=64)
    # Per-user UI theme preference ("light" / "dark"). This is an INDIVIDUAL
    # user preference persisted against the authenticated account; it is never
    # a shared business-wide setting.
    theme: Optional[str] = Field(default=None, max_length=16)


class AccountDeleteConfirmRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class BusinessRecoveryRequest(BaseModel):
    email: str = Field(max_length=254)


class BusinessRecoveryConfirmRequest(BaseModel):
    email: str = Field(max_length=254)
    otp: str = Field(pattern=r"^\d{6}$")


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=256)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(max_length=254)


class ResetVerifyRequest(BaseModel):
    email: str = Field(max_length=254)
    otp: str = Field(pattern=r"^\d{6}$")


class ResetResendRequest(BaseModel):
    email: str = Field(max_length=254)


class ResetPasswordRequest(BaseModel):
    email: str = Field(max_length=254)
    recoveryToken: str = Field(min_length=10, max_length=256)
    newPassword: str = Field(min_length=8, max_length=128)
    confirmPassword: str = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    currentPassword: str = Field(min_length=1, max_length=128)
    newPassword: str = Field(min_length=8, max_length=128)
    confirmPassword: str = Field(min_length=8, max_length=128)









def normalize_email(email: str) -> str:
    email = email.strip().lower()

    if len(email) > 254:
        raise HTTPException(
            status_code=422,
            detail="Please enter a valid email address."
        )

    email_pattern = (
        r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+"
        r"(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
        r"@"
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
    )

    if not re.fullmatch(email_pattern, email):
        raise HTTPException(
            status_code=422,
            detail="Please enter a valid email address."
        )

    return email


def validate_password_policy(password: str) -> None:
    """The Stockify password policy, shared by registration, password reset
    and change-password so every entry point enforces the exact same rule."""
    if (
        not re.search(r"[A-Z]", password) or
        not re.search(r"[a-z]", password) or
        not re.search(r"\d", password) or
        not re.search(r"[^A-Za-z0-9\s]", password)
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Password must contain at least one uppercase letter, one "
                "lowercase letter, one number and one special symbol."
            )
        )






def normalize_phone(phone: str) -> str:
    phone = phone.strip()

    if not phone.startswith("+"):
        raise HTTPException(
            status_code=422,
            detail="Please enter your phone number with country code (e.g. +919876543210)"
        )

    try:
        parsed_phone = phonenumbers.parse(phone, None)



        if parsed_phone.country_code == 91:
            national_number = str(parsed_phone.national_number)

            if (
                len(national_number) != 10 or
                national_number[0] not in "6789"
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Invalid phone number. Try Again."
                )

        

        if not phonenumbers.is_valid_number(parsed_phone):
            raise HTTPException(
                status_code=422,
                detail="Please enter a valid international phone number"
            )

        return phonenumbers.format_number(
            parsed_phone,
            phonenumbers.PhoneNumberFormat.E164
        )

    except phonenumbers.NumberParseException:
        raise HTTPException(
            status_code=422,
            detail="Please enter a valid international phone number"
        )



def country_code_for_phone(phone: str) -> Optional[str]:
    """ISO-3166 region code for an E.164 phone number, if determinable."""
    try:
        parsed = phonenumbers.parse(phone, None)
        region = phonenumbers.region_code_for_number(parsed)
        return region.upper() if region else None
    except phonenumbers.NumberParseException:
        return None


def _business_timezone(user):
    """The authoritative IANA timezone stored on the user's business, if any."""
    business_id = user.get("businessId")

    if business_id and ObjectId.is_valid(str(business_id)):
        business = businesses_collection.find_one(
            {"_id": ObjectId(str(business_id))},
            {"timezone": 1}
        )

        if business:
            return business.get("timezone")

    return None


def _timezone_source(user):
    """Inputs for timezone resolution, with the business zone taking priority."""
    return {
        "businessTimezone": _business_timezone(user),
        "timezone": user.get("timezone"),
        "countryCode": user.get("countryCode"),
    }


# The UI theme is an INDIVIDUAL user preference. Every account owns exactly one
# value on its own user document; there is no shared/business-level theme.
THEME_DEFAULT = "light"
THEME_VALUES = ("light", "dark")


def normalize_theme(value):
    """Return a valid theme name, or None when the value is not recognised."""
    if isinstance(value, str):
        candidate = value.strip().lower()

        if candidate in THEME_VALUES:
            return candidate

    return None


def serialize_profile(user):
    """Return the authenticated user's own profile (never a password)."""
    return {
        "id": str(user["_id"]),
        "fullName": user.get("fullName", ""),
        "email": user.get("email", ""),
        "phone": user.get("phone", ""),
        "role": user.get("role", ""),
        "isActive": user.get("isActive", False),
        "emailVerified": user.get("emailVerified", False),
        "businessId": (
            str(user["businessId"]) if user.get("businessId") else None
        ),
        "jobDesignation": user.get("jobDesignation", "") or "",
        "department": user.get("department", "") or "",
        "avatarUrl": user.get("avatarUrl", "") or "",
        # The business's authoritative IANA timezone (falling back to the
        # per-user value), so every member displays dates in the same zone.
        "countryCode": user.get("countryCode", "") or "",
        "timezone": stored_timezone_name(_timezone_source(user)),
        # The user's own UI theme preference (defaults to Light when unset).
        "theme": normalize_theme(user.get("theme")) or THEME_DEFAULT,
        "createdAt": user.get("createdAt")
    }


def send_verification_email(email: str, otp: str):
    safe_otp = escape(otp)

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:500px;margin:auto">
        <h2>Verify your Stockify AI account</h2>
        <p>Your email verification code is:</p>
        <h1 style="letter-spacing:8px">{safe_otp}</h1>
        <p>This code expires in 5 minutes.</p>
        <p>If you did not request this code, you can ignore this email.</p>
    </div>
    """

    text_content = (
        f"Your Stockify AI verification code is {otp}. "
        "It expires in 5 minutes."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Email Verification",
        html_content=html_content,
        text_content=text_content
    )


def _cleanup_failed_registration(business_id, insert_result):
    """Remove partially created records so registration leaves no orphans."""
    try:
        if insert_result is not None:
            users_collection.delete_one({"_id": insert_result.inserted_id})
    except PyMongoError:
        pass

    try:
        if ObjectId.is_valid(str(business_id)):
            businesses_collection.delete_one({"_id": ObjectId(business_id)})
    except PyMongoError:
        pass


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
def register_user(data: RegisterRequest):
    email = normalize_email(data.email)

    if data.password != data.confirmPassword:
        raise HTTPException(
            status_code=422,
            detail="Passwords do not match"
        )





    if (
        not re.search(r"[A-Z]", data.password)
        or not re.search(r"[a-z]", data.password)
        or not re.search(r"\d", data.password)
        or not re.search(r"[^A-Za-z0-9\s]", data.password)
    ):
        raise HTTPException(
            status_code=422,
            detail="Password must contain at least one uppercase letter, one lowercase letter, one number and one special symbol."
        )






    

    phone = normalize_phone(data.phone)

    existing_user = users_collection.find_one({"email": email})

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists"
        )

    phone_conditions = [
        {"phone": phone},
        {"phoneNormalized": phone}
    ]

    if phone.startswith("+91"):
        phone_conditions.append({"phone": phone[3:]})

    existing_phone = users_collection.find_one({
        "$or": phone_conditions
    })

    if existing_phone:
        raise HTTPException(
            status_code=409,
            detail="An account with this phone number already exists"
        )

    # Identify the country from the phone number's calling code, but never
    # assume the phone alone pins down the exact timezone: prefer the device
    # timezone captured on the client and fall back to a country default.
    country_code = country_code_for_phone(phone)
    resolved_timezone = normalize_timezone(data.timezone) or default_timezone_for_country(
        country_code
    )

    user = {
        "fullName": data.fullName.strip(),
        "email": email,
        "phone": phone,
        "phoneNormalized": phone,
        "passwordHash": hash_password(data.password),
        "role": "Admin",
        "isActive": False,
        "emailVerified": False,
        "countryCode": country_code,
        "timezone": resolved_timezone,
        # Every newly registered user starts on the Light theme; this is a
        # per-account preference and is never shared across the business.
        "theme": THEME_DEFAULT,
        "createdAt": datetime.now(timezone.utc)
    }

    verify_effective_database()

    # A new business is created for the owner. The first (and only) owner
    # of that business is secured as its Admin by the backend; the role is
    # never taken from the client. The device timezone is only an initial
    # *suggestion* for the business's single authoritative timezone.
    business_id, _ = create_business(
        data.businessName, data.businessType, resolved_timezone
    )
    user["businessId"] = business_id

    try:
        result = users_collection.insert_one(user)

        otp = create_email_otp(email)
        send_verification_email(email, otp)

    except DuplicateKeyError as error:
        _cleanup_failed_registration(business_id, locals().get("result"))

        duplicate_field = (error.details or {}).get("keyPattern", {})

        if "phoneNormalized" in duplicate_field:
            detail = "An account with this phone number already exists"
        elif "email" in duplicate_field:
            detail = "An account with this email already exists"
        else:
            detail = "An account with these details already exists"

        raise HTTPException(
            status_code=409,
            detail=detail
        )

    except (ValueError, RuntimeError):
        _cleanup_failed_registration(business_id, locals().get("result"))

        raise HTTPException(
            status_code=503,
            detail="Unable to send verification email. Please check your email address or try again."
        )

    except Exception:
        _cleanup_failed_registration(business_id, locals().get("result"))

        raise HTTPException(
            status_code=503,
            detail="Unable to complete registration. Please try again."
        )

    return {
        "message": "Verification code sent to your email",
        "email": email,
        "businessId": business_id
    }


@router.post("/verify-email")
def verify_email(data: VerifyOTPRequest):
    email = normalize_email(data.email)

    user = users_collection.find_one({"email": email})

    if not user:
        raise HTTPException(
            status_code=404,
            detail="Account not found"
        )

    if user.get("emailVerified") is True:
        raise HTTPException(
            status_code=400,
            detail="Email is already verified"
        )

    if not verify_email_otp(email, data.otp):
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired verification code"
        )

    verify_effective_database()

    users_collection.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "emailVerified": True,
                "isActive": True
            }
        }
    )

    return {"message": "Email verified successfully. You can now log in."}


@router.post("/resend-otp", status_code=status.HTTP_202_ACCEPTED)
def resend_otp(data: ResendOTPRequest):
    email = normalize_email(data.email)

    user = users_collection.find_one({"email": email})

    if not user:
        raise HTTPException(
            status_code=404,
            detail="Account not found"
        )

    if user.get("emailVerified") is True:
        raise HTTPException(
            status_code=400,
            detail="Email is already verified"
        )

    try:
        otp = create_email_otp(email)
        send_verification_email(email, otp)

    except ValueError as error:
        raise HTTPException(status_code=429, detail=str(error))

    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to send verification email. Please try again."
        )

    return {"message": "A new verification code has been sent"}


@router.post("/login")
def login(data: LoginRequest):
    email = normalize_email(data.email)

    # Block further attempts while the identifier is locked out.
    enforce_login_rate_limit(email)

    user = users_collection.find_one({"email": email})

    if not user or not verify_password(
        data.password,
        user.get("passwordHash", "")
    ):
        register_failed_login(email)

        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )

    if user.get("emailVerified") is not True:
        raise HTTPException(
            status_code=403,
            detail="Please verify your email before logging in"
        )

    if user.get("isActive") is not True:
        # A business pending permanent deletion is a recoverable state, not a
        # generic "inactive" account. Surface it distinctly so the owner is
        # guided to the recovery flow (the response never reveals any data).
        business_id = user.get("businessId")

        if business_id and ObjectId.is_valid(str(business_id)):
            business = businesses_collection.find_one(
                {"_id": ObjectId(str(business_id))}
            )

            if business and business.get("pendingPermanentDeletion"):
                due_at = business.get("deletionDueAt")
                deadline = (
                    (due_at.isoformat() + "Z")
                    if hasattr(due_at, "isoformat") else None
                )

                # Only the owner that scheduled the deletion may recover it.
                # Ownership comes from the trusted ``deletedBy`` marker, never
                # from a client-supplied role or id.
                is_owner = str(business.get("deletedBy")) == str(user["_id"])

                if due_at and due_at <= datetime.utcnow():
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "code": "business_deletion_completed",
                            "message": (
                                "The 7-day recovery period for this business "
                                "has ended and it has been permanently deleted. "
                                "You can create a new account at any time."
                            ),
                        }
                    )

                message = (
                    "Your business is scheduled for deletion. You can recover "
                    "it before the recovery period expires."
                    if is_owner
                    else "Your business is temporarily inactive. Please contact "
                    "your business owner for assistance."
                )

                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "business_pending_deletion",
                        "message": message,
                        "recoveryDeadline": deadline,
                        # Drives the frontend: the "Recover Business" action is
                        # shown to the owner only.
                        "canRecover": is_owner,
                    }
                )

        raise HTTPException(
            status_code=403,
            detail="Your account is inactive. Contact an administrator."
        )

    if not user.get("businessId"):
        raise HTTPException(
            status_code=403,
            detail="Your account is not associated with a business. Contact support."
        )

    # Successful login resets the brute-force counter.
    clear_login_attempts(email)

    # Login never changes the business timezone. The device timezone captured
    # on the client is only an initial *suggestion* consumed once at
    # registration, so a member signing in from another country keeps the
    # business's configured zone.

    token = create_access_token(
        str(user["_id"]),
        user.get("tokenVersion", 0)
    )

    refresh_token = issue_refresh_token(user)

    return {
        "access_token": token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": {
            "id": str(user["_id"]),
            "fullName": user.get("fullName", ""),
            "email": user.get("email", ""),
            "role": user.get("role", ""),
            "businessId": str(user["businessId"]),
            "countryCode": user.get("countryCode", "") or "",
            "timezone": timezone_name(_timezone_source(user)),
            # The account's own theme preference, restored on the next login.
            "theme": normalize_theme(user.get("theme")) or THEME_DEFAULT
        }
    }


@router.post("/refresh")
def refresh_session(data: RefreshRequest):
    """Exchange a valid refresh token for a new access token.

    The presented refresh token is single-use: it is atomically revoked and a
    fresh one is issued (rotation). Every account-state check applied at login
    and on protected requests is re-applied here, so a deactivated account, an
    unverified email, or a bumped ``tokenVersion`` (account deletion / business
    closure) rejects the refresh exactly like any other request.
    """
    verify_effective_database()

    record = consume_refresh_token(data.refresh_token)

    if not record or not ObjectId.is_valid(str(record.get("userId"))):
        raise HTTPException(
            status_code=401,
            detail="Your session has expired. Please log in again."
        )

    user = users_collection.find_one({"_id": ObjectId(record["userId"])})

    if (
        not user
        or user.get("emailVerified") is not True
        or user.get("isActive") is not True
        or not user.get("businessId")
        or int(user.get("tokenVersion", 0) or 0)
        != int(record.get("tokenVersion", 0) or 0)
    ):
        raise HTTPException(
            status_code=401,
            detail="Your session has ended. Please log in again."
        )

    access_token = create_access_token(
        str(user["_id"]),
        user.get("tokenVersion", 0)
    )

    new_refresh_token = issue_refresh_token(user)

    return {
        "access_token": access_token,
        "refresh_token": new_refresh_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    }


@router.post("/logout")
def logout(data: LogoutRequest):
    """Revoke the refresh token so the session can no longer be renewed.

    Revoking is idempotent and never reveals whether the token existed, so a
    repeated or unknown token still returns success.
    """
    verify_effective_database()

    revoke_refresh_token(data.refresh_token)

    return {"message": "Logged out"}


@router.get("/me")
def get_my_profile(current_user=Depends(get_current_user)):
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(
            status_code=404,
            detail="Account not found"
        )

    # Backfill a saved preference for accounts created before per-user themes
    # existed: default them to Light and persist it on their own document.
    if normalize_theme(user.get("theme")) is None:
        verify_effective_database()

        users_collection.update_one(
            {"_id": user["_id"]},
            {"$set": {"theme": THEME_DEFAULT}}
        )

        user = {**user, "theme": THEME_DEFAULT}

    return serialize_profile(user)


@router.put("/me")
def update_my_profile(
    data: ProfileUpdateRequest,
    current_user=Depends(get_current_user)
):
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(
            status_code=404,
            detail="Account not found"
        )

    updates = {}

    if data.fullName is not None:
        full_name = data.fullName.strip()

        if len(full_name) < 2:
            raise HTTPException(
                status_code=422,
                detail="Full name must be at least 2 characters"
            )

        updates["fullName"] = full_name

    if data.phone is not None and data.phone.strip():
        phone = normalize_phone(data.phone)

        phone_conditions = [{"phone": phone}, {"phoneNormalized": phone}]

        if phone.startswith("+91"):
            phone_conditions.append({"phone": phone[3:]})

        duplicate = users_collection.find_one({
            "$or": phone_conditions,
            "_id": {"$ne": user["_id"]}
        })

        if duplicate:
            raise HTTPException(
                status_code=409,
                detail="An account with this phone number already exists"
            )

        updates["phone"] = phone
        updates["phoneNormalized"] = phone

    for field in ("jobDesignation", "department", "avatarUrl"):
        value = getattr(data, field)

        if value is not None:
            updates[field] = value.strip()

    if data.timezone is not None:
        # Only accept a valid IANA timezone; ignore junk supplied by the client.
        normalized_timezone = normalize_timezone(data.timezone)

        if normalized_timezone:
            updates["timezone"] = normalized_timezone

    if data.theme is not None:
        # Only accept a recognised theme; ignore junk supplied by the client.
        # The account is identified from the bearer token (current_user), never
        # from the request body, so this can only ever change the caller's own
        # preference.
        normalized_theme = normalize_theme(data.theme)

        if normalized_theme:
            updates["theme"] = normalized_theme

    if updates:
        verify_effective_database()

        users_collection.update_one(
            {"_id": user["_id"]},
            {"$set": updates}
        )

    updated_user = users_collection.find_one({"_id": user["_id"]})

    return serialize_profile(updated_user)


def send_account_deletion_email(email: str, token: str, scope: str):
    safe_token = escape(token)
    is_closure = scope == SCOPE_BUSINESS_CLOSURE

    action_title = (
        "Confirm closing your business"
        if is_closure
        else "Confirm leaving your business"
    )

    action_text = (
        "This will archive your business and revoke access for everyone in it."
        if is_closure
        else "This will remove your membership and revoke your access to this business."
    )

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:500px;margin:auto">
        <h2>{action_title}</h2>
        <p>You requested to delete your account. {escape(action_text)}</p>
        <p>Enter this verification code to continue:</p>
        <h1 style="letter-spacing:6px">{safe_token}</h1>
        <p>This code expires in {escape(str(15))} minutes and can be used once.</p>
        <p>If you did not request this, ignore this email — your account is unchanged.</p>
    </div>
    """

    text_content = (
        f"{action_title}. Enter this verification code to continue: {token}. "
        "It expires in 15 minutes and can be used once."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Account deletion verification",
        html_content=html_content,
        text_content=text_content
    )


@router.post("/account/delete-request", status_code=status.HTTP_202_ACCEPTED)
def request_account_deletion(current_user=Depends(get_current_user)):
    """Send a single-use, time-limited verification code before deletion.

    Deletion is never performed without first proving control of the
    account's email address.
    """
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(status_code=404, detail="Account not found")

    scope = deletion_scope_for(user)

    try:
        token = create_deletion_token(user["_id"], user.get("email", ""))
        send_account_deletion_email(user.get("email", ""), token, scope)
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to send the verification email. Please try again."
        )

    return {
        "message": "A verification code has been sent to your email.",
        "scope": scope,
    }


@router.post("/account/delete-confirm")
def confirm_account_deletion(
    data: AccountDeleteConfirmRequest,
    current_user=Depends(get_current_user)
):
    """Complete the safe account lifecycle after email verification."""
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(status_code=404, detail="Account not found")

    record = consume_deletion_token(data.token, user["_id"])

    # The token must exist for this user, be unused and be unexpired.
    if not record:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired verification code"
        )

    result = perform_account_deletion(user)

    if result["scope"] == SCOPE_BUSINESS_CLOSURE:
        message = (
            "Your business has been scheduled for permanent deletion and access "
            "has been revoked for every member. You have "
            f"{RECOVERY_WINDOW_HOURS // 24} days to recover it using your "
            "registered email. After that, all business data will be permanently "
            "deleted."
        )

        return {
            "message": message,
            "scope": result["scope"],
            "recoveryDeadline": result.get("recoveryDeadline"),
            "recoveryWindowHours": result.get("recoveryWindowHours"),
        }

    return {
        "message": "You have left the business and your access has been revoked.",
        "scope": result["scope"],
    }


def send_business_recovery_email(email: str, otp: str, business_name: str,
                                 deadline_text: str):
    """Send the email-OTP used to verify ownership before a recovery.

    Defined at module level so it can be replaced during testing, mirroring the
    account-deletion email. Only the OTP (never a business id or user id) is
    ever sent."""
    safe_otp = escape(otp)
    safe_name = escape(business_name or "your business")
    safe_deadline = escape(deadline_text or "")

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:500px;margin:auto">
        <h2>Recover your Stockify AI business</h2>
        <p>Enter this verification code to restore <b>{safe_name}</b>:</p>
        <h1 style="letter-spacing:8px">{safe_otp}</h1>
        <p>This code expires in 5 minutes.</p>
        <p>Recovery is available until {safe_deadline}.</p>
        <p>If you did not request this, you can ignore this email.</p>
    </div>
    """

    text_content = (
        f"Recover your Stockify AI business. Verification code: {otp}. "
        "It expires in 5 minutes."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Business recovery code",
        html_content=html_content,
        text_content=text_content
    )


@router.post(
    "/business/recovery/request",
    status_code=status.HTTP_202_ACCEPTED
)
def request_business_recovery(data: BusinessRecoveryRequest):
    """Send an email OTP to recover a business pending permanent deletion.

    Owner-only: the business is identified from the registered email only (a
    client can never supply a businessId or userId) and a recovery code is
    issued *only* to the exact owner that scheduled the deletion. Managers and
    Staff of the same business are denied here and can never obtain a code, so
    they cannot recover even by calling this endpoint directly. The response is
    deliberately generic for every non-owner (unknown emails included) so that
    membership is never disclosed.
    """
    email = normalize_email(data.email)

    generic_response = {
        "message": (
            "If this email belongs to a business pending deletion, a recovery "
            "code has been sent."
        )
    }

    context = business_recovery_context(email)

    # Owner-only enforcement: unknown emails and non-owner members are treated
    # identically and never receive a recovery code.
    if not context or not context["pending"] or not context["isOwner"]:
        return generic_response

    if context["expired"]:
        return {
            "message": (
                "The 7-day recovery period for this business has ended. "
                "Please register a new account."
            ),
            "expired": True,
        }

    try:
        otp = create_email_otp(email)
    except ValueError as error:
        raise HTTPException(status_code=429, detail=str(error))

    deadline_text = (
        context["dueAt"].strftime("%d %b %Y, %H:%M UTC")
        if context.get("dueAt") else ""
    )

    try:
        send_business_recovery_email(
            email, otp, context["businessName"], deadline_text
        )
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to send the recovery email. Please try again."
        )

    return {"message": "A recovery code has been sent to your email."}


@router.post("/business/recovery/confirm")
def confirm_business_recovery(data: BusinessRecoveryConfirmRequest):
    """Verify the owner's email OTP and restore the business.

    Owner-only: ownership and the 168-hour deadline are re-verified on the
    server from trusted records before anything is restored. A Manager/Staff
    member of the same business is refused here (and could never have obtained
    a code), so recovery is impossible from the API even when the frontend is
    bypassed. Recovery is refused after the deadline even if the background
    cleanup has not run yet. The response for a non-owner is identical to the
    unknown-email response, so membership is never disclosed.
    """
    email = normalize_email(data.email)

    context = business_recovery_context(email)

    # Owner-only enforcement (never trusts a client-supplied role/id). Unknown
    # emails and non-owner members receive the same response.
    if not context or not context["pending"] or not context["isOwner"]:
        raise HTTPException(
            status_code=400,
            detail="No business pending deletion is associated with this email."
        )

    if context["expired"]:
        raise HTTPException(
            status_code=410,
            detail=(
                "The 7-day recovery period has ended. This business can no "
                "longer be recovered."
            )
        )

    if not verify_email_otp(email, data.otp):
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired recovery code."
        )

    business_id = recover_business(email)

    if not business_id:
        raise HTTPException(
            status_code=400,
            detail="The business could not be recovered."
        )

    return {
        "message": "Your business has been restored. You can now log in.",
        "businessId": business_id,
    }


# ---------------------------------------------------------------------------
# Forgot password / password reset
# ---------------------------------------------------------------------------

# The single response returned for EVERY initial "forgot password" submission
# (registered or not, eligible or restricted) so the endpoint can never be used
# to enumerate which email addresses belong to a Stockify account.
GENERIC_FORGOT_MESSAGE = (
    "If an account is registered with this email address, you will receive a "
    "password reset code shortly. Please check your inbox and spam folder."
)

# Identical response for every resend attempt, for the same reason.
GENERIC_RESEND_MESSAGE = (
    "If a password reset is in progress for this email address, a new code "
    "has been sent. Please check your inbox and spam folder."
)


def send_password_reset_email(email: str, otp: str):
    """Send the password-reset OTP via the existing Brevo transport.

    Module-level so it can be replaced during tests, mirroring the existing
    ``send_verification_email`` / account-deletion email helpers. Only the OTP
    is ever sent — never a password, token or account identifier.
    """
    safe_otp = escape(otp)

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:500px;margin:auto">
        <h2>Reset your Stockify AI password</h2>
        <p>Your password reset code is:</p>
        <h1 style="letter-spacing:8px">{safe_otp}</h1>
        <p>This code expires in 5 minutes.</p>
        <p>If you did not request a password reset, you can ignore this email
        — your password will not change.</p>
    </div>
    """

    text_content = (
        f"Your Stockify AI password reset code is {otp}. "
        "It expires in 5 minutes."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Password reset code",
        html_content=html_content,
        text_content=text_content
    )


def _format_password_event_time(now_utc, user):
    """Render a stored UTC instant in the account's business timezone.

    The timezone is resolved through the existing businessId → businesses
    architecture (:func:`_timezone_source`), so every member of a business sees
    the event in that business's configured zone (e.g. ``Asia/Kolkata`` → IST).
    A business with no configured timezone, or an invalid one, falls back safely
    to UTC, so a missing/unknown zone never breaks the password update or email
    delivery. ``now_utc`` stays a UTC instant; only the display is converted.
    """
    try:
        zone = resolve_timezone(_timezone_source(user or {}))
    except Exception:
        zone = timezone.utc

    return now_utc.astimezone(zone).strftime("%d %B %Y at %H:%M %Z")


def send_password_security_email(email: str, source: str, user=None):
    """Notify the account owner that their password was changed or reset.

    ``source`` is ``"change"`` (Settings → My Profile) or ``"reset"`` (password
    recovery). Sent ONLY after a successful password update, to the registered
    address taken from the database record — never a client-supplied address.
    The message identifies how the change happened, states the event time in the
    account's business timezone and tells the user what to do if they did not
    make the change. It never includes the password, an OTP, a hash or a token.

    Module-level so tests can replace it, mirroring the other email helpers.
    """
    if not email:
        return

    # Timestamps are stored in UTC; convert to the business timezone only for
    # display, never changing what is persisted.
    when = _format_password_event_time(datetime.now(timezone.utc), user)
    how = (
        "changed from your account settings"
        if source == "change"
        else "reset using password recovery"
    )

    html_content = f"""
    <div style="font-family:Arial,sans-serif;max-width:500px;margin:auto">
        <h2>Your Stockify AI password was changed</h2>
        <p>The password for your Stockify AI account was successfully
        {escape(how)}.</p>
        <p><strong>When:</strong> {escape(when)}</p>
        <p>If you made this change, no further action is needed.</p>
        <p>If you did NOT make this change, someone may have access to your
        account. Please secure your account immediately by resetting your
        password, and contact support.</p>
    </div>
    """

    text_content = (
        f"The password for your Stockify AI account was successfully {how}. "
        f"When: {when}. "
        "If you made this change, no further action is needed. "
        "If you did NOT make this change, someone may have access to your "
        "account. Please secure your account immediately by resetting your "
        "password, and contact support."
    )

    send_email(
        to_email=email,
        subject="Stockify AI - Your password was changed",
        html_content=html_content,
        text_content=text_content
    )


def _eligible_reset_user(user):
    """A registered, verified account with an active business membership.

    Only such an account can own a password reset or a recovery proof, so an
    unregistered / ineligible address can never receive an OTP.
    """
    return bool(
        user
        and user.get("emailVerified") is True
        and user.get("businessId")
    )


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(data: ForgotPasswordRequest):
    """Start a password reset without ever revealing whether the email exists.

    The 15-day restriction is evaluated here (before any OTP is issued); a
    restricted account still receives an ownership-verifying OTP, but that OTP
    is flagged as restricted and can never yield a reset proof.

    Every OTP delivery (an initial request or a resend) shares ONE rolling
    24-hour counter, so a registered email can receive at most 3 codes per day.
    The cap is applied identically to registered and unregistered addresses, so
    the externally visible behaviour never discloses registration status.
    """
    email = normalize_email(data.email)
    generic_response = {"message": GENERIC_FORGOT_MESSAGE}

    # Reserve one of the 3 rolling-24h deliveries BEFORE sending anything. This
    # is shared with the resend endpoint, persistent and concurrency-safe.
    allowed, remaining, reservation = reserve_otp_delivery(email)

    if not allowed:
        return {
            **generic_response,
            "otpLimitReached": True,
            "remainingSeconds": remaining,
            "restrictionMessage": otp_delivery_limit_message(remaining),
        }

    user = users_collection.find_one({"email": email})

    if not _eligible_reset_user(user):
        # Never send an OTP to an unregistered / ineligible address. The
        # reserved slot is intentionally kept so a throttled unregistered
        # address behaves exactly like a throttled registered one.
        return generic_response

    try:
        otp = start_reset_request(user)
        send_password_reset_email(email, otp)
    except Exception:
        # A failed delivery must not consume one of the 3 allowed slots, and
        # must not disclose that the account exists.
        release_otp_delivery(email, reservation)
        logger.warning("Password reset email could not be sent.")

    return generic_response


@router.post("/reset/verify-otp")
def verify_reset_code(data: ResetVerifyRequest):
    """Verify the recovery OTP and decide eligibility to reset.

    Account-specific information (the 15-day restriction and its remaining
    time) is only revealed AFTER the OTP has proven ownership of the registered
    email. An invalid/expired code returns one generic error for every address.
    """
    email = normalize_email(data.email)
    user = users_collection.find_one({"email": email})

    invalid_detail = "Invalid or expired verification code. Please request a new one."

    if not _eligible_reset_user(user):
        raise HTTPException(status_code=400, detail=invalid_detail)

    status_code_result, record = verify_reset_otp(user["_id"], data.otp)

    if status_code_result != "ok":
        raise HTTPException(status_code=400, detail=invalid_detail)

    # Ownership is now proven. Enforce the 15-day restriction using the current
    # server-side state (never the earlier "at issue" flag alone).
    restricted, remaining = restriction_state(user)

    if restricted:
        return {
            "verified": True,
            "restricted": True,
            "remainingSeconds": remaining,
            "message": restriction_message(remaining),
        }

    proof = issue_recovery_proof(user["_id"])

    return {
        "verified": True,
        "restricted": False,
        "recoveryToken": proof,
    }


@router.post("/reset/resend-otp", status_code=status.HTTP_202_ACCEPTED)
def resend_reset_code(data: ResetResendRequest):
    """Issue a fresh recovery OTP, invalidating the previous one.

    Shares the SAME rolling-24h delivery counter as the initial request, so an
    initial request plus two resends exhausts the 3-code budget. Never resets
    the failed-attempt counter or the 15-day restriction and never reveals
    whether an account exists (the response is always generic unless the shared
    limit is reached, which does not disclose registration).
    """
    email = normalize_email(data.email)
    generic_response = {"message": GENERIC_RESEND_MESSAGE}

    allowed, remaining, reservation = reserve_otp_delivery(email)

    if not allowed:
        return {
            **generic_response,
            "otpLimitReached": True,
            "remainingSeconds": remaining,
            "restrictionMessage": otp_delivery_limit_message(remaining),
        }

    user = users_collection.find_one({"email": email})

    if not _eligible_reset_user(user):
        # Slot intentionally kept: a throttled unregistered address behaves
        # exactly like a throttled registered one.
        return generic_response

    otp, error = resend_reset_otp(user["_id"])

    if error or not otp:
        # No active request to refresh (or the OTP could not be rotated): give
        # the slot back and stay generic.
        release_otp_delivery(email, reservation)
        return generic_response

    try:
        send_password_reset_email(email, otp)
    except Exception:
        release_otp_delivery(email, reservation)
        logger.warning("Password reset email could not be sent.")

    return generic_response


@router.post("/reset-password")
def reset_password(data: ResetPasswordRequest):
    """Complete a password reset with a verified, single-use recovery proof.

    The proof is bound to exactly one account, the policy and match checks run
    server-side, and the 15-day restriction is re-enforced atomically in the
    same conditional write that updates the hash, the reset timestamp and the
    session version. Every outstanding OTP/proof and every existing session is
    invalidated. The user is never auto-logged-in.
    """
    email = normalize_email(data.email)

    if data.newPassword != data.confirmPassword:
        raise HTTPException(status_code=422, detail="Passwords do not match")

    validate_password_policy(data.newPassword)

    user = users_collection.find_one({"email": email})
    invalid_detail = "Invalid or expired recovery session. Please start again."

    if not _eligible_reset_user(user):
        raise HTTPException(status_code=400, detail=invalid_detail)

    # The proof must belong to this exact account, be unused and unexpired.
    record = consume_recovery_proof(data.recoveryToken, user["_id"])

    if not record:
        raise HTTPException(status_code=400, detail=invalid_detail)

    # Atomic write: enforces the 15-day window again, updates the hash, stamps
    # `lastPasswordResetAt` and bumps `tokenVersion` in one operation.
    applied = apply_password_reset(user["_id"], hash_password(data.newPassword))

    if not applied:
        # A concurrent reset won the race, or the restriction re-engaged.
        fresh = users_collection.find_one({"_id": user["_id"]})
        _, remaining = restriction_state(fresh)

        raise HTTPException(
            status_code=409,
            detail=(
                restriction_message(remaining)
                if remaining > 0
                else "Your password could not be reset. Please start again."
            ),
        )

    # Invalidate every outstanding OTP/proof and every existing session/token.
    clear_account_reset_artifacts(user["_id"])
    revoke_all_for_user(user["_id"])

    # Security notification to the registered address (never a client-supplied
    # one). Best-effort: a delivery failure must not undo the successful reset.
    try:
        send_password_security_email(user.get("email"), "reset", user)
    except Exception:
        logger.warning("Password reset notification email could not be sent.")

    return {
        "message": (
            "Your password has been reset successfully. "
            "Please log in with your new password."
        )
    }


# ---------------------------------------------------------------------------
# Change password (authenticated)
# ---------------------------------------------------------------------------

@router.get("/password-change-status")
def password_change_status(current_user=Depends(get_current_user)):
    """Pre-check whether the account may change its password right now.

    Lets Settings → My Profile refuse to open the change-password form when the
    rolling 15-day cap of 3 successful changes is already reached, so the user
    is not asked to type any password first. This is a UX convenience only:
    :func:`change_password` re-enforces the same cap atomically on submit, so
    the backend remains authoritative.
    """
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(status_code=404, detail="Account not found")

    restricted, remaining = password_change_state(user)

    return {
        "restricted": restricted,
        "remainingSeconds": remaining,
        "message": password_change_limit_message(remaining) if restricted else "",
    }


@router.post("/change-password")
def change_password(
    data: ChangePasswordRequest,
    current_user=Depends(get_current_user)
):
    """Change the authenticated user's password.

    The account is always taken from the existing authentication dependency,
    never from the client. An incorrect current password never modifies the
    stored password or the session state. On success every session (including
    the current one) is invalidated and the user must log in again.
    """
    user = users_collection.find_one({"_id": ObjectId(current_user["id"])})

    if not user:
        raise HTTPException(status_code=404, detail="Account not found")

    if not verify_password(data.currentPassword, user.get("passwordHash", "")):
        raise HTTPException(
            status_code=400,
            detail="Your current password is incorrect."
        )

    if data.newPassword != data.confirmPassword:
        raise HTTPException(status_code=422, detail="Passwords do not match")

    if verify_password(data.newPassword, user.get("passwordHash", "")):
        raise HTTPException(
            status_code=422,
            detail=(
                "Your new password must be different from your current "
                "password."
            )
        )

    validate_password_policy(data.newPassword)

    verify_effective_database()

    # Rolling 15-day cap on NORMAL password changes. This is independent from
    # the Forgot-Password reset restriction and is never consumed by a reset.
    # The check here gives the accurate wait time; the write below re-enforces
    # it atomically so a concurrent request can never slip past the cap.
    restricted, remaining = password_change_state(user)

    if restricted:
        raise HTTPException(
            status_code=429,
            detail=password_change_limit_message(remaining),
        )

    # Update only this user, bump the session version (invalidating every
    # previously issued access/refresh token at once) and record the change —
    # all in one atomic, cap-checked write. A blocked change writes nothing.
    applied, remaining = apply_password_change(
        user["_id"], hash_password(data.newPassword)
    )

    if not applied:
        raise HTTPException(
            status_code=429,
            detail=password_change_limit_message(remaining),
        )

    revoke_all_for_user(user["_id"])

    # Security notification to the registered address. Best-effort: a delivery
    # failure must not undo the successful change or the session invalidation.
    try:
        send_password_security_email(user.get("email"), "change", user)
    except Exception:
        logger.warning("Password change notification email could not be sent.")

    return {
        "message": (
            "Your password has been changed successfully. "
            "Please log in again with your new password."
        )
    }
