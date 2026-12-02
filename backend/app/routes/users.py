from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from pymongo import ReturnDocument

from app.database import db, client
from app.dependencies import require_roles, get_business_id


router = APIRouter(
    prefix="/users",
    tags=["User Management"]
)

users_collection = db["users"]
admin_guard_collection = db["admin_guard"]


# Shared transaction guard prevents concurrent operations from
# simultaneously removing the last active Admin of a business.
admin_guard_collection.update_one(
    {"_id": "admin_management"},
    {"$setOnInsert": {"sequence": 0}},
    upsert=True
)


class RoleUpdateRequest(BaseModel):
    role: Literal["Staff", "Manager"]


class StatusUpdateRequest(BaseModel):
    isActive: bool


def validate_user_id(user_id: str):
    if not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID"
        )
    return ObjectId(user_id)


def protect_last_admin(session, business_id, target_user, update_fields):
    # Serialize Admin-management operations inside transactions.
    admin_guard_collection.find_one_and_update(
        {"_id": "admin_management"},
        {"$inc": {"sequence": 1}},
        return_document=ReturnDocument.AFTER,
        session=session
    )

    is_active_admin = (
        target_user.get("role") == "Admin"
        and target_user.get("isActive") is True
        and target_user.get("emailVerified") is True
    )

    removes_admin_access = (
        update_fields.get("role", "Admin") != "Admin"
        or update_fields.get("isActive", True) is not True
    )

    if is_active_admin and removes_admin_access:
        remaining_admins = users_collection.count_documents(
            {
                "businessId": business_id,
                "role": "Admin",
                "isActive": True,
                "emailVerified": True,
                "_id": {"$ne": target_user["_id"]}
            },
            session=session
        )

        if remaining_admins == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot remove or deactivate the last active Admin"
            )


@router.get("/")
def list_users(current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    users = users_collection.find(
        {"businessId": business_id},
        {
            "fullName": 1,
            "email": 1,
            "phone": 1,
            "role": 1,
            "isActive": 1,
            "emailVerified": 1,
            "createdAt": 1
        }
    ).sort("fullName", 1)

    return [
        {
            "id": str(user["_id"]),
            "fullName": user.get("fullName", ""),
            "email": user.get("email", ""),
            "phone": user.get("phone", ""),
            "role": user.get("role", "Staff"),
            "isActive": user.get("isActive", False),
            "emailVerified": user.get("emailVerified", False),
            "createdAt": user.get("createdAt")
        }
        for user in users
    ]


@router.patch("/{user_id}/role")
def update_user_role(user_id: str, data: RoleUpdateRequest, current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)
    target_id = validate_user_id(user_id)

    if current_user["id"] == str(target_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot change your own role"
        )

    with client.start_session() as session:
        def transaction_operation(active_session):
            target_user = users_collection.find_one(
                {"_id": target_id, "businessId": business_id},
                session=active_session
            )

            if not target_user:
                raise HTTPException(status_code=404, detail="User not found")

            protect_last_admin(
                active_session,
                business_id,
                target_user,
                {"role": data.role}
            )

            users_collection.update_one(
                {"_id": target_id, "businessId": business_id},
                {"$set": {"role": data.role}},
                session=active_session
            )

        session.with_transaction(transaction_operation)

    return {"message": "User role updated successfully", "role": data.role}


@router.patch("/{user_id}/status")
def update_user_status(user_id: str, data: StatusUpdateRequest, current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)
    target_id = validate_user_id(user_id)

    if current_user["id"] == str(target_id) and data.isActive is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account"
        )

    with client.start_session() as session:
        def transaction_operation(active_session):
            target_user = users_collection.find_one(
                {"_id": target_id, "businessId": business_id},
                session=active_session
            )

            if not target_user:
                raise HTTPException(status_code=404, detail="User not found")

            protect_last_admin(
                active_session,
                business_id,
                target_user,
                {"isActive": data.isActive}
            )

            users_collection.update_one(
                {"_id": target_id, "businessId": business_id},
                {"$set": {"isActive": data.isActive}},
                session=active_session
            )

        session.with_transaction(transaction_operation)

    return {
        "message": "User status updated successfully",
        "isActive": data.isActive
    }
