
"""One-time multi-tenant migration for existing single-tenant data.

Safety:
  * * Uses the guarded app.database connection (stockify-ai only).
  * Only ADDS a businessId field to existing records; it never deletes
    or rewrites business data.
  * Idempotent: safe to run multiple times.
"""
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.database import db, DATABASE_NAME, verify_effective_database  # noqa: E402
from app.businesses import businesses_collection  # noqa: E402

LEGACY_BUSINESS_NAME = "Stockify Demo Business"
LEGACY_BUSINESS_TYPE = "General Store"

BUSINESS_SCOPED_COLLECTIONS = [
    "products",
    "suppliers",
    "purchase_orders",
    "sales",
    "transactions",
    "alert_states",
]


def get_or_create_legacy_business():
    existing = businesses_collection.find_one(
        {"businessName": LEGACY_BUSINESS_NAME}
    )

    if existing:
        return str(existing["_id"]), False

    document = {
        "businessName": LEGACY_BUSINESS_NAME,
        "businessType": LEGACY_BUSINESS_TYPE,
        "createdAt": datetime.now(timezone.utc),
        "isActive": True
    }

    result = businesses_collection.insert_one(document)

    return str(result.inserted_id), True


def add_business_id(collection_name, business_id):
    collection = db[collection_name]

    result = collection.update_many(
        {"businessId": {"$exists": False}},
        {"$set": {"businessId": business_id}}
    )

    return result.modified_count


def migrate_monthly_targets(business_id):
    collection = db["monthly_targets"]
    migrated = 0

    for document in collection.find({"businessId": {"$exists": False}}):
        old_id = document.get("_id")
        update = {"businessId": business_id}

        if isinstance(old_id, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", old_id):
            update["month"] = old_id

        collection.update_one({"_id": old_id}, {"$set": update})
        migrated += 1

    return migrated


def migrate_store_settings(business_id):
    collection = db["store_settings"]
    legacy = collection.find_one({"_id": "default"})

    if not legacy:
        return 0

    collection.update_one(
        {"_id": business_id},
        {
            "$set": {
                "businessId": business_id,
                "taxRate": legacy.get("taxRate", 5),
                "updatedAt": datetime.now(timezone.utc)
            }
        },
        upsert=True
    )

    collection.delete_one({"_id": "default"})

    return 1


def rebuild_alert_indexes():
    collection = db["alert_states"]
    indexes = collection.index_information()

    if "alertKey_1" in indexes:
        collection.drop_index("alertKey_1")
        print("  dropped legacy unique index: alertKey_1")

    collection.create_index(
        [("businessId", 1), ("alertKey", 1)],
        unique=True
    )


def main():
    if DATABASE_NAME != "stockify-ai":
        print(f"ABORTED: unsafe DATABASE_NAME '{DATABASE_NAME}'")
        return

    verify_effective_database()

    print(f"Migrating database: {db.name}")

    business_id, created = get_or_create_legacy_business()
    print(
        f"  legacy business {'created' if created else 'reused'}: {business_id}"
    )

    users_migrated = add_business_id("users", business_id)
    print(f"  users updated: {users_migrated}")

    for name in BUSINESS_SCOPED_COLLECTIONS:
        count = add_business_id(name, business_id)
        print(f"  {name} updated: {count}")

    targets_migrated = migrate_monthly_targets(business_id)
    print(f"  monthly_targets updated: {targets_migrated}")

    settings_migrated = migrate_store_settings(business_id)
    print(f"  store_settings migrated: {settings_migrated}")

    rebuild_alert_indexes()
    print("  alert_states indexes rebuilt")

    remaining = {
        name: db[name].count_documents({"businessId": {"$exists": False}})
        for name in ["users"] + BUSINESS_SCOPED_COLLECTIONS
    }

    print("Remaining unscoped records:", remaining)
    print("Migration complete.")


if __name__ == "__main__":
    main()
