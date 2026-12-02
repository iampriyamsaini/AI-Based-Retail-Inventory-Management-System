
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pymongo import ReturnDocument
from datetime import datetime
from typing import List
from bson import ObjectId

from app.database import db, verify_effective_database
from app.routes.categories import (
    cleanup_unused_custom_category,
    ensure_category_exists,
)
from app.routes.settings import ALLOWED_GST_RATES, DEFAULT_GST_RATE

router = APIRouter(
    prefix="/products",
    tags=["Products"]
)

products_collection = db["products"]
store_settings_collection = db["store_settings"]


def serialize_product(product):
    mongo_id = product.pop("_id", None)

    if not product.get("id") and mongo_id:
        product["id"] = str(mongo_id)

    return product


def business_default_gst_rate(business_id):
    """Return the business's configured default GST slab.

    Falls back to the documented platform default when the store has not
    configured a valid rate, so new products always get a usable slab.
    """
    store = store_settings_collection.find_one({"_id": business_id}) or {}
    rate = store.get("taxRate", DEFAULT_GST_RATE)

    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or rate not in ALLOWED_GST_RATES
    ):
        return DEFAULT_GST_RATE

    return rate


def resolve_gst_rate(source, fallback):
    """Validate an explicit GST rate from a payload, or apply the default.

    Only the documented GST slabs are accepted. A missing value falls back
    to the business default; an invalid value is rejected so corrupt tax
    configuration never reaches an invoice.
    """
    rate = source.get("gstRate", fallback)

    if rate is None or rate == "":
        return fallback

    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or rate not in ALLOWED_GST_RATES
    ):
        raise HTTPException(
            status_code=400,
            detail="GST rate must be 0, 5, 12, 18 or 28"
        )

    return rate


def generate_next_product_id(business_id, session=None):
    """Return the next sequential product id (PRD-###) for a business."""
    existing_ids = products_collection.find(
        {
            "businessId": business_id,
            "id": {"$regex": r"^PRD-\d+$"}
        },
        {"id": 1, "_id": 0},
        session=session
    )

    max_number = max(
        (
            int(item["id"].split("-")[1])
            for item in existing_ids
        ),
        default=100
    )

    return f"PRD-{max_number + 1}"


def create_catalog_product(business_id, fields, session=None):
    """Insert a business-scoped catalog product directly.

    Shared by the products API and the purchase-order receiving workflow (when
    a user intentionally chooses to create a catalog product for a manually
    entered PO line item). The product id is generated here so both callers
    stay consistent.
    """
    fields = dict(fields)

    # Business ownership is always derived from the caller, never the body.
    fields.pop("businessId", None)
    fields["id"] = generate_next_product_id(business_id, session=session)
    fields["createdAt"] = datetime.utcnow().isoformat()
    fields["businessId"] = business_id

    result = products_collection.insert_one(fields, session=session)

    return products_collection.find_one(
        {"_id": result.inserted_id, "businessId": business_id},
        session=session
    )


@router.get("/")
def get_products(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    products = list(products_collection.find({"businessId": business_id}))

    return [
        serialize_product(product)
        for product in products
    ]


@router.post("/")
def create_product(product: dict, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    if not product.get("name") or not product.get("sku"):
        raise HTTPException(
            status_code=400,
            detail="Product name and SKU are required"
        )

    # Business ownership is always derived from the token, never the body.
    product.pop("businessId", None)

    # Product-level GST slab, defaulting to the business's configured rate.
    product["gstRate"] = resolve_gst_rate(
        product, business_default_gst_rate(business_id)
    )

    existing = products_collection.find_one({
        "sku": product["sku"],
        "businessId": business_id
    })

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Product with this SKU already exists"
        )

    # Ensure category is registered in the business's category list without duplicates
    if product.get("category"):
        canonical_category = ensure_category_exists(business_id, product["category"])
        if canonical_category:
            product["category"] = canonical_category

    # Generate next sequential product ID scoped to this business
    product["id"] = generate_next_product_id(business_id)

    product["createdAt"] = datetime.utcnow().isoformat()

    product["businessId"] = business_id

    result = products_collection.insert_one(product)

    saved_product = products_collection.find_one({
        "_id": result.inserted_id,
        "businessId": business_id
    })

    return serialize_product(saved_product)


@router.put("/{product_id}")
def update_product(product_id: str, updates: dict, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    updates.pop("_id", None)
    updates.pop("id", None)
    updates.pop("businessId", None)

    if "gstRate" in updates:
        updates["gstRate"] = resolve_gst_rate(
            updates, business_default_gst_rate(business_id)
        )

    # Capture the product's current category BEFORE the update so we can
    # clean up the old custom category if the category field is being changed.
    old_category = None
    new_category = updates.get("category")

    if new_category is not None:
        canonical_category = ensure_category_exists(business_id, new_category)
        if canonical_category:
            updates["category"] = canonical_category
            new_category = canonical_category

        # Only need the old value when category is actually being changed.
        existing = (
            products_collection.find_one(
                {"_id": ObjectId(product_id), "businessId": business_id},
                {"category": 1}
            )
            if ObjectId.is_valid(product_id)
            else None
        )
        if not existing:
            existing = products_collection.find_one(
                {"id": product_id, "businessId": business_id},
                {"category": 1}
            )
        if existing:
            old_category = existing.get("category")

    updated_product = products_collection.find_one_and_update(
        {"_id": ObjectId(product_id), "businessId": business_id},
        {"$set": updates},
        return_document=ReturnDocument.AFTER
    ) if ObjectId.is_valid(product_id) else None

    if not updated_product:
        # Also support existing frontend IDs such as PRD-101
        updated_product = products_collection.find_one_and_update(
            {"id": product_id, "businessId": business_id},
            {"$set": updates},
            return_document=ReturnDocument.AFTER
        )

    if not updated_product:
        raise HTTPException(
            status_code=404,
            detail="Product not found"
        )

    # If the category changed, check whether the old custom category is now
    # unused and should be removed.  We compare normalised names so that a
    # no-op change (same value) never triggers a spurious cleanup.
    if (
        old_category is not None
        and new_category is not None
        and old_category.strip().lower() != new_category.strip().lower()
    ):
        cleanup_unused_custom_category(business_id, old_category)

    return serialize_product(updated_product)


@router.delete("/{product_id}")
def delete_product(product_id: str, current_user=Depends(require_roles("Admin", "Manager"))):
    verify_effective_database()
    business_id = get_business_id(current_user)

    deleted_product = products_collection.find_one_and_delete({
        "id": product_id,
        "businessId": business_id
    })

    if not deleted_product and ObjectId.is_valid(product_id):
        deleted_product = products_collection.find_one_and_delete({
            "_id": ObjectId(product_id),
            "businessId": business_id
        })

    if not deleted_product:
        raise HTTPException(
            status_code=404,
            detail="Product not found"
        )

    removed_category = cleanup_unused_custom_category(
        business_id,
        deleted_product.get("category")
    )

    return {
        "message": "Product deleted successfully",
        "removedCategory": removed_category,
    }


@router.post("/migrate")
def migrate_products(products: List[dict], current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)
    migrated = 0

    for product in products:
        product_id = product.get("id")

        if not product_id:
            continue

        product.pop("_id", None)
        product.pop("businessId", None)
        product["id"] = str(product_id)
        product["businessId"] = business_id

        # Capture the existing category before overwriting so we can clean
        # up an orphaned custom category when the import changes a product's
        # category.
        new_category = product.get("category")
        old_category = None

        if new_category is not None:
            canonical_category = ensure_category_exists(business_id, new_category)
            if canonical_category:
                product["category"] = canonical_category
                new_category = canonical_category

            existing = products_collection.find_one(
                {"id": str(product_id), "businessId": business_id},
                {"category": 1}
            )
            if existing:
                old_category = existing.get("category")

        products_collection.update_one(
            {"id": str(product_id), "businessId": business_id},
            {"$set": product},
            upsert=True
        )

        # Clean up the old custom category if the import moved this product
        # to a different category and the old one is now unused.
        if (
            old_category is not None
            and new_category is not None
            and old_category.strip().lower() != new_category.strip().lower()
        ):
            cleanup_unused_custom_category(business_id, old_category)

        migrated += 1

    return {
        "message": "Product migration completed",
        "migrated_count": migrated
    }
