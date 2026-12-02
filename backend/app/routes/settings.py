
import re
import math
from datetime import datetime
from typing import Optional

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pydantic import BaseModel, Field, field_validator

from app.database import db
from app.businesses import businesses_collection
from app.timeutils import (
    DEFAULT_WEEK_START,
    normalize_timezone,
    normalize_week_start,
)


router = APIRouter(
    prefix="/settings",
    tags=["Settings"]
)

monthly_targets_collection = db["monthly_targets"]
store_settings_collection = db["store_settings"]

monthly_targets_collection.create_index(
    [("businessId", 1), ("month", 1)],
    unique=True
)

ALLOWED_GST_RATES = {0, 5, 12, 18, 28}

# Platform default GST slab applied until a business explicitly configures
# its own rate in Store Config. It is a documented, user-editable default
# (never fabricated business data) and can be changed to any allowed slab.
DEFAULT_GST_RATE = 5

# Maximum length allowed for each free-text store profile field.
STORE_TEXT_LIMITS = {
    "name": 150,
    "storeCode": 40,
    "gstNumber": 20,
    "phone": 30,
    "email": 254,
    "address": 500,
    "logoUrl": 2048,
    "receiptHeader": 200,
    "receiptFooter": 300,
}

STORE_PROFILE_FIELDS = (
    "storeCode",
    "gstNumber",
    "phone",
    "email",
    "address",
    "logoUrl",
    "receiptHeader",
    "receiptFooter",
)


class MonthlyTargetRequest(BaseModel):
    target: float = Field(ge=0, allow_inf_nan=False)

    @field_validator("target", mode="before")
    @classmethod
    def validate_target(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Target must be a valid number")

        if not math.isfinite(value):
            raise ValueError("Target must be a finite number")

        return value


class StoreSettingsRequest(BaseModel):
    taxRate: Optional[float] = None
    name: Optional[str] = None
    storeCode: Optional[str] = None
    gstNumber: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    logoUrl: Optional[str] = None
    receiptHeader: Optional[str] = None
    receiptFooter: Optional[str] = None
    # The business's single authoritative IANA timezone. Editable by an Admin
    # so an Indian business can always be pinned to "Asia/Kolkata" even if it
    # was first registered from a device in another country.
    timezone: Optional[str] = None
    # The day the business's reporting week begins (0=Monday .. 6=Sunday).
    # Editable by an Admin so weekly reports align with the business's own
    # calendar; a business that never configured it defaults to Monday.
    weekStartsOn: Optional[int] = None

    @field_validator("weekStartsOn", mode="before")
    @classmethod
    def validate_week_starts_on(cls, value):
        if value is None or value == "":
            return None

        if isinstance(value, bool):
            raise ValueError("Week start day must be a number from 0 to 6")

        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("Week start day must be a number from 0 to 6")

        if number < 0 or number > 6:
            raise ValueError("Week start day must be 0 (Monday) to 6 (Sunday)")

        return number

    @field_validator("taxRate", mode="before")
    @classmethod
    def validate_tax_rate(cls, value):
        if value is None or value == "":
            return None

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("GST rate must be a valid number")

        if not math.isfinite(value):
            raise ValueError("GST rate must be finite")

        if value not in ALLOWED_GST_RATES:
            raise ValueError("GST rate must be 0, 5, 12, 18 or 28")

        return value

    @field_validator(*STORE_TEXT_LIMITS.keys(), mode="before")
    @classmethod
    def validate_text(cls, value, info):
        if value is None:
            return None

        text = str(value).strip()
        limit = STORE_TEXT_LIMITS.get(info.field_name, 255)

        if len(text) > limit:
            raise ValueError(
                f"This field must be {limit} characters or fewer"
            )

        return text


def validate_month(month):
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(
            status_code=400,
            detail="Month must be in YYYY-MM format"
        )


def serialize_store_profile(business_id):
    """Merge the persisted store profile with the business identity.

    Optional fields that were never configured are returned as empty
    strings so the UI can show placeholders instead of invented values.
    taxRate falls back to the documented platform default (DEFAULT_GST_RATE)
    so POS/invoices always have a usable, editable rate.
    """
    store = store_settings_collection.find_one({"_id": business_id}) or {}

    business = None

    if ObjectId.is_valid(business_id):
        business = businesses_collection.find_one(
            {"_id": ObjectId(business_id)}
        )

    tax_rate = store.get("taxRate")
    if tax_rate is None:
        tax_rate = DEFAULT_GST_RATE

    # The week start is a business-level setting; when it was never configured
    # (or holds an invalid value) it resolves to the documented default of
    # Monday (0) so the UI always shows a concrete day.
    week_starts_on = normalize_week_start((business or {}).get("weekStartsOn"))

    if week_starts_on is None:
        week_starts_on = DEFAULT_WEEK_START

    return {
        "name": (business or {}).get("businessName", "") or "",
        "businessType": (business or {}).get("businessType", "") or "",
        "storeCode": store.get("storeCode", "") or "",
        "gstNumber": store.get("gstNumber", "") or "",
        "phone": store.get("phone", "") or "",
        "email": store.get("email", "") or "",
        "address": store.get("address", "") or "",
        "logoUrl": store.get("logoUrl", "") or "",
        "receiptHeader": store.get("receiptHeader", "") or "",
        "receiptFooter": store.get("receiptFooter", "") or "",
        "taxRate": tax_rate,
        "timezone": (business or {}).get("timezone", "") or "",
        "weekStartsOn": week_starts_on,
    }


@router.get("/store")
def get_store_settings(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    return serialize_store_profile(business_id)


@router.put("/store")
def update_store_settings(data: StoreSettingsRequest, current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)

    updates = {
        field: getattr(data, field)
        for field in STORE_PROFILE_FIELDS
        if getattr(data, field) is not None
    }

    if data.taxRate is not None:
        updates["taxRate"] = data.taxRate

    updates["businessId"] = business_id
    updates["updatedAt"] = datetime.utcnow()

    store_settings_collection.update_one(
        {"_id": business_id},
        {"$set": updates},
        upsert=True
    )

    # The store display name is the business identity itself.
    if data.name and ObjectId.is_valid(business_id):
        businesses_collection.update_one(
            {"_id": ObjectId(business_id)},
            {"$set": {"businessName": data.name}}
        )

    # The timezone is the business's single authoritative zone (never a
    # per-device value). Only a valid IANA name is accepted.
    if data.timezone is not None:
        normalized_timezone = normalize_timezone(data.timezone)

        if not normalized_timezone:
            raise HTTPException(
                status_code=422,
                detail="Please provide a valid IANA timezone (e.g. Asia/Kolkata)"
            )

        if ObjectId.is_valid(business_id):
            businesses_collection.update_one(
                {"_id": ObjectId(business_id)},
                {"$set": {"timezone": normalized_timezone}}
            )

    # The reporting week start is also a business-level setting (never a
    # per-user preference). The validator already restricts it to 0..6; it is
    # stored on the business document so every member shares one week.
    if data.weekStartsOn is not None and ObjectId.is_valid(business_id):
        businesses_collection.update_one(
            {"_id": ObjectId(business_id)},
            {"$set": {"weekStartsOn": data.weekStartsOn}}
        )

    return {
        "message": "Store settings updated successfully",
        **serialize_store_profile(business_id)
    }


@router.get("/monthly-targets")
def get_monthly_targets(current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    records = monthly_targets_collection.find(
        {"businessId": business_id},
        {"month": 1, "target": 1}
    )

    monthly_targets = {
        record["month"]: record["target"]
        for record in records
        if record.get("month")
    }

    return {
        "monthlyTargets": monthly_targets
    }


@router.put("/monthly-targets/{month}")
def update_monthly_target(
    month: str,
    data: MonthlyTargetRequest,
    current_user=Depends(require_roles("Admin"))
):
    business_id = get_business_id(current_user)

    validate_month(month)

    monthly_targets_collection.update_one(
        {"businessId": business_id, "month": month},
        {
            "$set": {
                "businessId": business_id,
                "month": month,
                "target": data.target,
                "updatedAt": datetime.utcnow()
            }
        },
        upsert=True
    )

    return {
        "message": "Monthly target saved successfully",
        "month": month,
        "target": data.target
    }
