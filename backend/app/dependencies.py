
from bson import ObjectId
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import PyJWTError

from app.database import db, verify_effective_database
from app.security import decode_access_token


users_collection = db["users"]

businesses_collection = db["businesses"]

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)
):
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"}
        )

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = payload.get("sub")

        if not user_id or not ObjectId.is_valid(user_id):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token"
            )

    except PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # Safety guard: never operate unless the connection targets the
    # required local development database.
    verify_effective_database()

    user = users_collection.find_one({
        "_id": ObjectId(user_id)
    })

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found"
        )

    if user.get("emailVerified") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification required"
        )

    # Session generation check: a token issued before the user's
    # tokenVersion was bumped (account deactivated/closed/left) is rejected
    # immediately, even if it has not expired yet.
    if int(payload.get("ver", 0) or 0) != int(user.get("tokenVersion", 0) or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has ended. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if user.get("isActive") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive"
        )

    # The business timezone is authoritative for every member: it is resolved
    # here so all business-level modules compute local days and display dates
    # in the same zone, independent of the device used to sign in.
    business_timezone = None
    business_week_starts_on = None
    business_id = user.get("businessId")

    if business_id and ObjectId.is_valid(str(business_id)):
        business = businesses_collection.find_one(
            {"_id": ObjectId(str(business_id))},
            {"timezone": 1, "weekStartsOn": 1}
        )

        if business:
            business_timezone = business.get("timezone")
            business_week_starts_on = business.get("weekStartsOn")

    return {
        "id": str(user["_id"]),
        "fullName": user.get("fullName", ""),
        "email": user.get("email", ""),
        "role": user.get("role", ""),
        "isActive": user.get("isActive", False),
        "businessId": (
            str(user["businessId"]) if user.get("businessId") else None
        ),
        # The authoritative business timezone (falls back to the per-user value
        # and country default downstream), used to display dates in the
        # business's local time and to compute period filters on its local day.
        "businessTimezone": business_timezone,
        # The business's reporting week start (Monday==0 .. Sunday==6). Shared
        # by every member so weekly reports agree across the business.
        "businessWeekStartsOn": business_week_starts_on,
        "timezone": user.get("timezone"),
        "countryCode": user.get("countryCode"),
    }


def get_business_id(current_user):
    """Return the authenticated user's trusted business id.

    Business ownership is always derived from the authenticated user and
    never from request bodies, query parameters or URL parameters.
    """
    business_id = current_user.get("businessId")

    if not business_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not associated with a business"
        )

    return business_id


def require_roles(*allowed_roles):
    def role_checker(current_user=Depends(get_current_user)):
        if current_user["role"] not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action"
            )

        return current_user

    return role_checker
