
from datetime import datetime

from app.database import db


businesses_collection = db["businesses"]

# Reuse existing query patterns; index the business name for lookups.
businesses_collection.create_index("businessName")


def create_business(business_name: str, business_type: str, timezone=None):
    """Create a business record and return (business_id, document).

    ``timezone`` is the single authoritative IANA zone for the business. It is
    seeded once at registration from the owner's device (an initial suggestion
    only) and is never changed by a later login.
    """
    document = {
        "businessName": business_name.strip(),
        "businessType": business_type.strip(),
        "timezone": timezone,
        "createdAt": datetime.utcnow(),
        "isActive": True
    }

    result = businesses_collection.insert_one(document)

    return str(result.inserted_id), document


def serialize_business(business: dict):
    if not business:
        return None

    business = dict(business)
    business["id"] = str(business.pop("_id"))

    return business
