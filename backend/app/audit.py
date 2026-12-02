
"""Business-scoped activity/audit log.

A small append-only record of sensitive business events (currently the
ownership-transfer lifecycle). Records are always scoped to a business so
one tenant's activity can never leak into another tenant's log.
"""

from datetime import datetime, timezone

from app.database import db


activity_logs_collection = db["activity_logs"]

activity_logs_collection.create_index([("businessId", 1), ("createdAt", -1)])


def record_activity(
    business_id,
    actor_id,
    actor_email,
    action,
    details=None,
    session=None,
):
    """Append an audit entry for a business.

    Passing the surrounding transaction ``session`` keeps the audit write
    atomic with the operation it describes.
    """
    document = {
        "businessId": str(business_id) if business_id else None,
        "actorId": str(actor_id) if actor_id else None,
        "actorEmail": actor_email or "",
        "action": action,
        "details": details or {},
        "createdAt": datetime.now(timezone.utc),
    }

    activity_logs_collection.insert_one(document, session=session)

    return document
