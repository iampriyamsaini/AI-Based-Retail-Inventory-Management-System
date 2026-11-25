
import re
import phonenumbers
from html import escape

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import db
from app.security import hash_password, verify_password, create_access_token
from app.dependencies import get_current_user
from app.email_service import send_email
from app.otp_service import create_email_otp, verify_email_otp


router = APIRouter(prefix="/auth", tags=["Authentication"])

users_collection = db["users"]

users_collection.create_index("email", unique=True)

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


class VerifyOTPRequest(BaseModel):
    email: str = Field(max_length=254)
    otp: str = Field(pattern=r"^\d{6}$")


class ResendOTPRequest(BaseModel):
    email: str = Field(max_length=254)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)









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

    user = {
        "fullName": data.fullName.strip(),
        "email": email,
        "phone": phone,
        "phoneNormalized": phone,
        "passwordHash": hash_password(data.password),
        "role": "Staff",
        "isActive": False,
        "emailVerified": False
    }

    try:
        result = users_collection.insert_one(user)

        otp = create_email_otp(email)
        send_verification_email(email, otp)

    except DuplicateKeyError as error:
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
        if "result" in locals():
            users_collection.delete_one({"_id": result.inserted_id})

        raise HTTPException(
            status_code=503,
            detail="Unable to send verification email. Please check your email address or try again."
        )

    except Exception:
        if "result" in locals():
            users_collection.delete_one({"_id": result.inserted_id})

        raise HTTPException(
            status_code=503,
            detail="Unable to complete registration. Please try again."
        )

    return {
        "message": "Verification code sent to your email",
        "email": email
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

    user = users_collection.find_one({"email": email})

    if not user or not verify_password(
        data.password,
        user.get("passwordHash", "")
    ):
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
        raise HTTPException(
            status_code=403,
            detail="Your account is inactive. Contact an administrator."
        )

    token = create_access_token(str(user["_id"]))

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": str(user["_id"]),
            "fullName": user.get("fullName", ""),
            "email": user.get("email", ""),
            "role": user.get("role", "")
        }
    }


@router.get("/me")
def get_my_profile(current_user=Depends(get_current_user)):
    return current_user
