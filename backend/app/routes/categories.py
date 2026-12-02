
from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.database import db, verify_effective_database
from app.dependencies import get_current_user, require_roles, get_business_id

router = APIRouter(
    prefix="/categories",
    tags=["Categories"]
)

categories_collection = db["categories"]
products_collection = db["products"]

MAX_CATEGORY_LENGTH = 60

# Documented starter set provisioned once per business. These are editable
# defaults (never fabricated business data): a business can rename/remove
# them by adding or deleting categories.
DEFAULT_CATEGORIES = [
    "Dairy & Beverages",
    "Groceries & Staples",
    "Snacks & Packaged Food",
    "Health & Personal Care",
    "Home Essentials",
    "Electronics & Gadgets",
]


class CategoryRequest(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_CATEGORY_LENGTH)

    @field_validator("name", mode="before")
    @classmethod
    def validate_name(cls, value):
        if value is None:
            raise ValueError("Category name is required")

        text = str(value).strip()

        if not text:
            raise ValueError("Category name is required")

        if len(text) > MAX_CATEGORY_LENGTH:
            raise ValueError(
                f"Category name must be {MAX_CATEGORY_LENGTH} characters or fewer"
            )

        return text


def serialize_category(document):
    return {
        "id": str(document["_id"]),
        "name": document["name"],
    }


def provision_default_categories(business_id):
    """Create the documented starter categories for a business that has none.

    Uses case-insensitive de-duplication so repeated calls never create
    duplicate entries.
    """
    existing = list(
        categories_collection.find({"businessId": business_id}, {"name": 1})
    )

    if existing:
        return

    now = datetime.utcnow()

    for name in DEFAULT_CATEGORIES:
        categories_collection.update_one(
            {"businessId": business_id, "name": name},
            {
                "$setOnInsert": {
                    "businessId": business_id,
                    "name": name,
                    "isSystem": True,
                    "createdAt": now,
                }
            },
            upsert=True
        )


def list_business_categories(business_id):
    documents = categories_collection.find(
        {"businessId": business_id}
    ).sort("name", 1)

    return [serialize_category(document) for document in documents]


@router.get("/")
def get_categories(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    provision_default_categories(business_id)

    # Self-healing restore: make sure every category already assigned to this
    # business's existing products is present in the shared category list.
    sync_categories_from_products(business_id)

    return list_business_categories(business_id)


@router.post("/", status_code=201)
def create_category(
    data: CategoryRequest,
    current_user=Depends(require_roles("Admin", "Manager"))
):
    verify_effective_database()

    business_id = get_business_id(current_user)

    existing = categories_collection.find_one({
        "businessId": business_id,
        "name": {"$regex": f"^{_escape_regex(data.name)}$", "$options": "i"},
    })

    if existing:
        raise HTTPException(
            status_code=409,
            detail="A category with this name already exists"
        )

    document = {
        "businessId": business_id,
        "name": data.name,
        "isSystem": False,
        "isCustom": True,
        "createdAt": datetime.utcnow(),
    }

    result = categories_collection.insert_one(document)

    created = categories_collection.find_one({"_id": result.inserted_id})

    return serialize_category(created)


@router.delete("/{category_id}")
def delete_category(
    category_id: str,
    current_user=Depends(require_roles("Admin", "Manager"))
):
    verify_effective_database()

    business_id = get_business_id(current_user)

    document = categories_collection.find_one({
        "_id": _to_object_id(category_id),
        "businessId": business_id,
    })

    if not document:
        raise HTTPException(status_code=404, detail="Category not found")

    in_use = products_collection.find_one({
        "businessId": business_id,
        "category": document["name"],
    })

    if in_use:
        raise HTTPException(
            status_code=409,
            detail="This category is used by existing products and cannot be deleted"
        )

    categories_collection.delete_one({"_id": document["_id"]})

    return {"message": "Category deleted successfully"}


DEFAULT_CATEGORY_KEYS = {name.lower() for name in DEFAULT_CATEGORIES}
DEFAULT_CATEGORY_CANONICAL = {name.lower(): name for name in DEFAULT_CATEGORIES}


def ensure_category_exists(business_id: str, category_name: str | None) -> str | None:
    """Ensure a valid category exists in the business's categories collection.

    Trims whitespace, avoids case-insensitive duplicates, preserves
    predefined/system categories, and returns the canonical category name.
    """
    if not category_name:
        return None

    cleaned = " ".join(str(category_name).split()).strip()
    if not cleaned:
        return None

    if len(cleaned) > MAX_CATEGORY_LENGTH:
        cleaned = cleaned[:MAX_CATEGORY_LENGTH].strip()

    # Ensure starter categories exist before checking for matches
    provision_default_categories(business_id)

    canonical_default = DEFAULT_CATEGORY_CANONICAL.get(cleaned.lower())
    if canonical_default:
        return canonical_default

    pattern = f"^{_escape_regex(cleaned)}$"
    existing = categories_collection.find_one({
        "businessId": business_id,
        "name": {"$regex": pattern, "$options": "i"},
    })

    if existing:
        return existing["name"]

    categories_collection.insert_one({
        "businessId": business_id,
        "name": cleaned,
        "isSystem": False,
        "isCustom": True,
        "createdAt": datetime.utcnow(),
    })

    return cleaned


def sync_categories_from_products(business_id: str) -> None:
    """Restore missing categories from the business's existing products.

    Safe, idempotent, and strictly business-scoped: every distinct non-empty
    category currently assigned to this business's products (whether created
    manually or through a CSV import) is ensured to exist in this business's
    category list.

    Existing categories - including manually created ones - are never
    modified or deleted, original spelling is preserved, and case/whitespace
    variants never create duplicates (the de-duplication lives in
    ``ensure_category_exists``). Re-running this is a no-op.
    """
    distinct_categories = products_collection.distinct(
        "category", {"businessId": business_id}
    )

    for name in distinct_categories:
        if not isinstance(name, str):
            continue

        ensure_category_exists(business_id, name)


def cleanup_unused_custom_category(business_id: str, category_name: str | None) -> str | None:
    """Remove a business's user-created category when no products use it.

    Predefined/system categories and categories still referenced by any
    product in the same business are never deleted.
    """
    if not category_name:
        return None

    cleaned = str(category_name).strip()
    if not cleaned or cleaned.lower() in DEFAULT_CATEGORY_KEYS:
        return None

    pattern = f"^{_escape_regex(cleaned)}$"
    category_doc = categories_collection.find_one({
        "businessId": business_id,
        "name": {"$regex": pattern, "$options": "i"},
    })

    if not category_doc:
        return None

    if category_doc.get("isSystem") is True or category_doc.get("isDefault") is True:
        return None

    exact_pattern = f"^{_escape_regex(category_doc['name'])}$"
    still_in_use = products_collection.find_one({
        "businessId": business_id,
        "category": {"$regex": exact_pattern, "$options": "i"},
    })

    if still_in_use:
        return None

    delete_result = categories_collection.delete_one({
        "_id": category_doc["_id"],
        "businessId": business_id,
    })

    if delete_result.deleted_count == 1:
        return category_doc["name"]

    return None


def _escape_regex(text):
    return "".join(
        f"\\{char}" if char in r".^$*+?{}[]\|()" else char
        for char in text
    )


def _to_object_id(value):
    if not ObjectId.is_valid(value):
        raise HTTPException(status_code=404, detail="Category not found")

    return ObjectId(value)
