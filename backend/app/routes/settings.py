
import re
import math
from datetime import datetime

from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles
from pydantic import BaseModel, Field, field_validator

from app.database import db


router = APIRouter(
    prefix="/settings",
    tags=["Settings"],
    dependencies=[Depends(get_current_user)]
)

monthly_targets_collection = db["monthly_targets"]
store_settings_collection = db["store_settings"]

ALLOWED_GST_RATES = {0, 5, 12, 18, 28}
DEFAULT_GST_RATE = 5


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
    taxRate: float

    @field_validator("taxRate", mode="before")
    @classmethod
    def validate_tax_rate(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("GST rate must be a valid number")

        if not math.isfinite(value):
            raise ValueError("GST rate must be finite")

        if value not in ALLOWED_GST_RATES:
            raise ValueError("GST rate must be 0, 5, 12, 18 or 28")

        return value


def validate_month(month):
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(
            status_code=400,
            detail="Month must be in YYYY-MM format"
        )


@router.get("/store")
def get_store_settings():
    settings = store_settings_collection.find_one(
        {"_id": "default"},
        {"_id": 0, "taxRate": 1}
    )

    return {
        "taxRate": (
            settings["taxRate"]
            if settings and "taxRate" in settings
            else DEFAULT_GST_RATE
        )
    }


@router.put(
    "/store",
    dependencies=[Depends(require_roles("Admin"))]
)
def update_store_settings(data: StoreSettingsRequest):
    store_settings_collection.update_one(
        {"_id": "default"},
        {
            "$set": {
                "taxRate": data.taxRate,
                "updatedAt": datetime.utcnow()
            }
        },
        upsert=True
    )

    return {
        "message": "Store settings updated successfully",
        "taxRate": data.taxRate
    }


@router.get(
    "/monthly-targets",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def get_monthly_targets():
    records = monthly_targets_collection.find(
        {},
        {"_id": 1, "target": 1}
    )

    monthly_targets = {
        record["_id"]: record["target"]
        for record in records
    }

    return {
        "monthlyTargets": monthly_targets
    }


@router.put(
    "/monthly-targets/{month}",
    dependencies=[Depends(require_roles("Admin"))]
)
def update_monthly_target(
    month: str,
    data: MonthlyTargetRequest
):
    validate_month(month)

    monthly_targets_collection.update_one(
        {"_id": month},
        {
            "$set": {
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
