
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles, get_business_id
from pymongo import ReturnDocument
from bson import ObjectId
from typing import List
from app.database import db

router = APIRouter(
    prefix="/suppliers",
    tags=["Suppliers"]
)

suppliers_collection = db["suppliers"]
products_collection = db["products"]


def serialize_supplier(supplier):
    mongo_id = supplier.pop("_id", None)

    if not supplier.get("id") and mongo_id:
        supplier["id"] = str(mongo_id)

    return supplier


def find_supplier(supplier_id, business_id):
    supplier = suppliers_collection.find_one({
        "id": supplier_id,
        "businessId": business_id
    })

    if not supplier and ObjectId.is_valid(supplier_id):
        supplier = suppliers_collection.find_one({
            "_id": ObjectId(supplier_id),
            "businessId": business_id
        })

    return supplier


def validate_supplier(data, is_update=False):
    if not is_update and not data.get("name"):
        raise HTTPException(
            status_code=400,
            detail="Supplier name is required"
        )

    if "name" in data and not str(data["name"]).strip():
        raise HTTPException(
            status_code=400,
            detail="Supplier name cannot be empty"
        )

    if "leadTime" in data:
        if not isinstance(data["leadTime"], (int, float)) or data["leadTime"] < 0:
            raise HTTPException(
                status_code=400,
                detail="Lead time must be a non-negative number"
            )

    if "rating" in data:
        if not isinstance(data["rating"], (int, float)) or not 0 <= data["rating"] <= 5:
            raise HTTPException(
                status_code=400,
                detail="Rating must be between 0 and 5"
            )

    if "status" in data and data["status"] not in ["Active", "Inactive"]:
        raise HTTPException(
            status_code=400,
            detail="Status must be Active or Inactive"
        )

    if "suppliedCategories" in data:
        if not isinstance(data["suppliedCategories"], list):
            raise HTTPException(
                status_code=400,
                detail="Supplied categories must be a list"
            )

    email = data.get("email")
    if email:
        data["email"] = str(email).strip().lower()


@router.get("/")
def get_suppliers(current_user=Depends(get_current_user)):
    business_id = get_business_id(current_user)

    suppliers = list(suppliers_collection.find({"businessId": business_id}))

    return [
        serialize_supplier(supplier)
        for supplier in suppliers
    ]


@router.post("/")
def create_supplier(supplier: dict, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    validate_supplier(supplier)

    supplier.pop("businessId", None)
    supplier["name"] = supplier["name"].strip()

    email = supplier.get("email")
    if email and suppliers_collection.find_one({"email": email, "businessId": business_id}):
        raise HTTPException(
            status_code=409,
            detail="Supplier with this email already exists"
        )

    existing_ids = suppliers_collection.find(
        {
            "businessId": business_id,
            "id": {"$regex": r"^SUP-\d+$"}
        },
        {"id": 1, "_id": 0}
    )

    max_number = max(
        (
            int(item["id"].split("-")[1])
            for item in existing_ids
        ),
        default=0
    )

    supplier["id"] = f"SUP-{max_number + 1:03d}"
    supplier.setdefault("contactPerson", "")
    supplier.setdefault("phone", "")
    supplier.setdefault("email", "")
    supplier.setdefault("address", "")
    supplier.setdefault("leadTime", 0)
    supplier.setdefault("rating", 0)
    supplier.setdefault("status", "Active")
    supplier.setdefault("suppliedCategories", [])
    supplier["businessId"] = business_id

    result = suppliers_collection.insert_one(supplier)

    saved_supplier = suppliers_collection.find_one({
        "_id": result.inserted_id,
        "businessId": business_id
    })

    return serialize_supplier(saved_supplier)


@router.put("/{supplier_id}")
def update_supplier(supplier_id: str, updates: dict, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    updates.pop("_id", None)
    updates.pop("id", None)
    updates.pop("businessId", None)

    if not updates:
        raise HTTPException(
            status_code=400,
            detail="No update fields provided"
        )

    validate_supplier(updates, is_update=True)

    if "name" in updates:
        updates["name"] = updates["name"].strip()

    email = updates.get("email")
    if email:
        duplicate = suppliers_collection.find_one({
            "email": email,
            "businessId": business_id,
            "id": {"$ne": supplier_id}
        })

        if duplicate:
            raise HTTPException(
                status_code=409,
                detail="Another supplier with this email already exists"
            )

    existing_supplier = find_supplier(supplier_id, business_id)

    if not existing_supplier:
        raise HTTPException(
            status_code=404,
            detail="Supplier not found"
        )

    updated_supplier = suppliers_collection.find_one_and_update(
        {"_id": existing_supplier["_id"], "businessId": business_id},
        {"$set": updates},
        return_document=ReturnDocument.AFTER
    )

    return serialize_supplier(updated_supplier)


@router.delete("/{supplier_id}")
def delete_supplier(supplier_id: str, current_user=Depends(require_roles("Admin", "Manager"))):
    business_id = get_business_id(current_user)

    supplier = find_supplier(supplier_id, business_id)

    if not supplier:
        raise HTTPException(
            status_code=404,
            detail="Supplier not found"
        )

    linked_products = products_collection.count_documents({
        "supplierId": supplier.get("id"),
        "businessId": business_id
    })

    if linked_products > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete supplier. It is linked to {linked_products} product(s)."
        )

    suppliers_collection.delete_one({
        "_id": supplier["_id"],
        "businessId": business_id
    })

    return {
        "message": "Supplier deleted successfully",
        "id": supplier.get("id")
    }


@router.post("/migrate")
def migrate_suppliers(suppliers: List[dict], current_user=Depends(require_roles("Admin"))):
    business_id = get_business_id(current_user)
    migrated = 0

    for supplier in suppliers:
        supplier_id = supplier.get("id")

        if not supplier_id or not supplier.get("name"):
            continue

        supplier.pop("_id", None)
        supplier.pop("businessId", None)
        supplier["id"] = str(supplier_id)

        validate_supplier(supplier)

        supplier["businessId"] = business_id

        suppliers_collection.update_one(
            {"id": supplier["id"], "businessId": business_id},
            {"$set": supplier},
            upsert=True
        )

        migrated += 1

    return {
        "message": "Supplier migration completed",
        "migrated_count": migrated
    }
