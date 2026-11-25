
from fastapi import APIRouter, HTTPException, Depends
from app.dependencies import get_current_user, require_roles
from pymongo import ReturnDocument
from datetime import datetime, date
from typing import List
from bson import ObjectId

from app.database import db

router = APIRouter(
    prefix="/products",
    tags=["Products"],
    dependencies=[Depends(get_current_user)]
)

products_collection = db["products"]



def serialize_product(product):
    mongo_id = product.pop("_id", None)

    if not product.get("id") and mongo_id:
        product["id"] = str(mongo_id)

    return product


@router.get("/")
def get_products():
    products = list(products_collection.find())

    return [
        serialize_product(product)
        for product in products
    ]


@router.post(
    "/",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def create_product(product: dict):
    if not product.get("name") or not product.get("sku"):
        raise HTTPException(
            status_code=400,
            detail="Product name and SKU are required"
        )

    existing = products_collection.find_one({
        "sku": product["sku"]
    })

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Product with this SKU already exists"
        )









        # Generate next sequential product ID
    existing_ids = products_collection.find(
        {"id": {"$regex": r"^PRD-\d+$"}},
        {"id": 1, "_id": 0}
    )

    max_number = max(
        (
            int(item["id"].split("-")[1])
            for item in existing_ids
        ),
        default=100
    )

    product["id"] = f"PRD-{max_number + 1}"

    product["createdAt"] = datetime.utcnow().isoformat()

    result = products_collection.insert_one(product)










    saved_product = products_collection.find_one({
        "_id": result.inserted_id
    })

    return serialize_product(saved_product)


@router.put(
    "/{product_id}",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def update_product(product_id: str, updates: dict):
    updates.pop("_id", None)
    updates.pop("id", None)

    updated_product = products_collection.find_one_and_update(
        {"_id": ObjectId(product_id)},
        {"$set": updates},
        return_document=ReturnDocument.AFTER
    ) if ObjectId.is_valid(product_id) else None

    if not updated_product:
        # Also support existing frontend IDs such as PRD-101
        updated_product = products_collection.find_one_and_update(
            {"id": product_id},
            {"$set": updates},
            return_document=ReturnDocument.AFTER
        )

    if not updated_product:
        raise HTTPException(
            status_code=404,
            detail="Product not found"
        )

    return serialize_product(updated_product)


@router.delete(
    "/{product_id}",
    dependencies=[Depends(require_roles("Admin", "Manager"))]
)
def delete_product(product_id: str):
    result = products_collection.delete_one({
        "id": product_id
    })

    if result.deleted_count == 0 and ObjectId.is_valid(product_id):
        result = products_collection.delete_one({
            "_id": ObjectId(product_id)
        })

    if result.deleted_count == 0:
        raise HTTPException(
            status_code=404,
            detail="Product not found"
        )

    return {"message": "Product deleted successfully"}


@router.post(
    "/migrate",
    dependencies=[Depends(require_roles("Admin"))]
)
def migrate_products(products: List[dict]):
    migrated = 0

    for product in products:
        product_id = product.get("id")

        if not product_id:
            continue

        product.pop("_id", None)
        product["id"] = str(product_id)

        products_collection.update_one(
            {"id": str(product_id)},
            {"$set": product},
            upsert=True
        )

        migrated += 1

    return {
        "message": "Product migration completed",
        "migrated_count": migrated
    }
