
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from app.database import db
from app.security import JWT_SECRET_KEY


otp_collection = db["email_otps"]
otp_collection.create_index("email", unique=True)
otp_collection.create_index("expiresAt", expireAfterSeconds=0)

OTP_EXPIRY_MINUTES = 5
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5


def hash_otp(otp: str) -> str:
    return hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        otp.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def generate_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def create_email_otp(email: str) -> str:
    email = email.strip().lower()
    now = datetime.utcnow()

    existing = otp_collection.find_one({"email": email})

    if existing:
        last_sent = existing.get("createdAt")

        if last_sent:
            elapsed = (now - last_sent).total_seconds()

            if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
                raise ValueError("Please wait before requesting another OTP")

    otp = generate_otp()

    otp_collection.update_one(
        {"email": email},
        {
            "$set": {
                "otpHash": hash_otp(otp),
                "createdAt": now,
                "expiresAt": now + timedelta(minutes=OTP_EXPIRY_MINUTES),
                "attempts": 0
            }
        },
        upsert=True
    )

    return otp


def verify_email_otp(email: str, submitted_otp: str) -> bool:
    email = email.strip().lower()
    now = datetime.utcnow()

    record = otp_collection.find_one({"email": email})

    if not record:
        return False

    if record.get("expiresAt") <= now:
        otp_collection.delete_one({"_id": record["_id"]})
        return False

    if record.get("attempts", 0) >= OTP_MAX_ATTEMPTS:
        otp_collection.delete_one({"_id": record["_id"]})
        return False

    if not secrets.compare_digest(
        record.get("otpHash", ""),
        hash_otp(submitted_otp)
    ):
        otp_collection.update_one(
            {"_id": record["_id"]},
            {"$inc": {"attempts": 1}}
        )
        return False

    otp_collection.delete_one({"_id": record["_id"]})
    return True
