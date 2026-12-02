
"""Stockify AI - purchase order manual-item + receiving suite.

Exercises the real API + database to confirm that a Purchase Order can carry
manually entered (non-catalog) line items, that creating such an item never
implicitly creates a permanent inventory product, that receiving requires an
explicit link/create resolution, and that duplicate catalog products are
rejected. It does NOT require pytest and can be run directly:

    .venv/Scripts/python.exe tests/test_purchase_orders.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from app.database import db, verify_effective_database
from app.main import app
from app.security import hash_password


REQUIRED_DATABASE = "stockify-ai"

users_collection = db["users"]
businesses_collection = db["businesses"]
products_collection = db["products"]
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
transactions_collection = db["transactions"]
po_counters_collection = db["po_counters"]
store_settings_collection = db["store_settings"]

created = {"users": [], "businesses": [], "products": [], "suppliers": []}

TEST_EMAIL_SUFFIX = "@po-manual-test.local"


class Checker:
    def __init__(self):
        self.passed = 0
        self.failed = 0

    def check(self, label, condition):
        if condition:
            self.passed += 1
            print(f"  PASS  {label}")
        else:
            self.failed += 1
            print(f"  FAIL  {label}")


checks = Checker()


def make_owner(email, role="Admin"):
    business = businesses_collection.insert_one({
        "businessName": f"PO Manual {email}",
        "businessType": "General Store",
        "createdAt": datetime.utcnow(),
        "isActive": True,
    })
    business_id = str(business.inserted_id)

    user = users_collection.insert_one({
        "fullName": "Owner " + email,
        "email": email,
        "phone": email,
        "phoneNormalized": email,
        "passwordHash": hash_password("Passw0rd!X"),
        "role": role,
        "isActive": True,
        "emailVerified": True,
        "businessId": business_id,
        "createdAt": datetime.utcnow(),
    })

    created["businesses"].append(business.inserted_id)
    created["users"].append(user.inserted_id)

    return business_id


def make_supplier(business_id, supplier_id):
    doc = {
        "id": supplier_id,
        "name": f"Supplier {supplier_id}",
        "status": "Active",
        "leadTime": 4,
        "businessId": business_id,
    }
    result = suppliers_collection.insert_one(doc)
    created["suppliers"].append(result.inserted_id)
    return supplier_id


def cleanup():
    business_ids = [str(value) for value in created["businesses"]]

    purchase_orders_collection.delete_many({"businessId": {"$in": business_ids}})
    suppliers_collection.delete_many({"businessId": {"$in": business_ids}})
    products_collection.delete_many({"businessId": {"$in": business_ids}})
    transactions_collection.delete_many({"businessId": {"$in": business_ids}})
    store_settings_collection.delete_many({"_id": {"$in": business_ids}})
    # po_counters is a shared global counter (keyed by year) and is left intact.

    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for supplier_id in created["suppliers"]:
        suppliers_collection.delete_one({"_id": supplier_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    users_collection.delete_many(
        {"email": {"$regex": "@po-manual-test\\.local$"}}
    )


def future_date(days=7):
    return (datetime.utcnow() + timedelta(days=days)).strftime("%Y-%m-%d")


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    if effective != REQUIRED_DATABASE:
        print("Refusing to run: wrong database.")
        return

    with TestClient(app) as client:

        def login(email, password="Passw0rd!X"):
            return client.post(
                "/auth/login",
                json={"email": email, "password": password}
            )

        def auth_headers(email):
            token = login(email).json()["access_token"]
            return {"Authorization": f"Bearer {token}"}

        owner_email = f"po_owner{TEST_EMAIL_SUFFIX}"
        business_id = make_owner(owner_email)
        headers = auth_headers(owner_email)

        supplier_id = make_supplier(business_id, "SUP-PO-TEST-1")

        # Catalog product used for linking + mixed-order tests.
        catalog = client.post("/products/", json={
            "name": "Existing Catalog Item", "sku": "TEST-PO-CAT-1",
            "sellingPrice": 60, "purchasePrice": 40,
            "currentStock": 3, "minStockLevel": 1
        }, headers=headers)
        catalog_id = catalog.json()["id"]
        catalog_oid = products_collection.find_one(
            {"id": catalog_id, "businessId": business_id}
        )["_id"]
        created["products"].append(catalog_oid)
        checks.check("catalog product created", catalog.status_code == 200)

        def po_payload(items, total, supplier=supplier_id):
            return {
                "supplierId": supplier,
                "supplierName": f"Supplier {supplier}",
                "expectedDelivery": future_date(),
                "notes": "Test order",
                "totalAmount": total,
                "items": items,
            }

        manual_item = {
            "isManual": True,
            "name": "Brand New Widget",
            "sku": "TEST-PO-MAN-1",
            "gstRate": 5,
            "quantity": 5,
            "unitCost": 100,
            "totalCost": 500,
            "receivedQuantity": 0,
        }
        catalog_item = {
            "productId": catalog_id,
            "name": "Existing Catalog Item",
            "quantity": 2,
            "unitCost": 50,
            "totalCost": 100,
            "receivedQuantity": 0,
        }

        # ------------------------------------------------------------
        # Manual line items can be added without creating a product
        # ------------------------------------------------------------
        mixed = client.post(
            "/purchase-orders/",
            json=po_payload([manual_item, catalog_item], 600),
            headers=headers,
        )
        checks.check("mixed manual + catalog PO is created (200)", mixed.status_code == 200)

        mixed_order = mixed.json() if mixed.status_code == 200 else {}
        manual_line = next(
            (i for i in mixed_order.get("items", []) if i.get("isManual")),
            None
        )
        checks.check(
            "manual line item is stored with isManual=True",
            manual_line is not None and manual_line.get("isManual") is True
        )
        checks.check(
            "manual line item receives a synthetic MANUAL- id",
            bool(manual_line) and str(manual_line.get("productId", "")).startswith("MANUAL-")
        )
        checks.check(
            "mixed PO total equals the item totals",
            mixed_order.get("totalAmount") == 600
        )
        checks.check(
            "no catalog product is created for the manual line",
            products_collection.count_documents(
                {"sku": "TEST-PO-MAN-1", "businessId": business_id}
            ) == 0
        )

        # ------------------------------------------------------------
        # Validation guards on create
        # ------------------------------------------------------------
        blank_name = client.post(
            "/purchase-orders/",
            json=po_payload([{**manual_item, "name": "   "}], 500),
            headers=headers,
        )
        checks.check(
            "manual item with a blank name is rejected (400)",
            blank_name.status_code == 400
        )

        mismatch = client.post(
            "/purchase-orders/",
            json=po_payload([manual_item], 999),
            headers=headers,
        )
        checks.check(
            "PO whose total does not match item totals is rejected (400)",
            mismatch.status_code == 400
        )

        duplicate_catalog = client.post(
            "/purchase-orders/",
            json=po_payload([catalog_item, catalog_item], 200),
            headers=headers,
        )
        checks.check(
            "duplicate catalog products in one PO are rejected (400)",
            duplicate_catalog.status_code == 400
        )

        # ------------------------------------------------------------
        # Receiving a manual line requires an explicit resolution
        # ------------------------------------------------------------
        client.put(
            f"/purchase-orders/{mixed_order['id']}/status",
            json={"status": "Approved"},
            headers=headers,
        )

        no_resolution = client.post(
            f"/purchase-orders/{mixed_order['id']}/receive",
            json={
                "receivedQuantities": {
                    manual_line["productId"]: 5,
                    catalog_id: 2,
                }
            },
            headers=headers,
        )
        checks.check(
            "receiving a manual line without a resolution is rejected (400)",
            no_resolution.status_code == 400
        )

        # ------------------------------------------------------------
        # Receiving with action "create" intentionally makes a product
        # ------------------------------------------------------------
        create_resolution = client.post(
            f"/purchase-orders/{mixed_order['id']}/receive",
            json={
                "receivedQuantities": {
                    manual_line["productId"]: 5,
                    catalog_id: 2,
                },
                "manualItemResolutions": {
                    manual_line["productId"]: {
                        "action": "create",
                        "sku": "TEST-PO-MAN-1",
                        "sellingPrice": 150,
                    }
                },
            },
            headers=headers,
        )
        checks.check(
            "receiving with action 'create' succeeds (200)",
            create_resolution.status_code == 200
        )

        new_product = products_collection.find_one(
            {"sku": "TEST-PO-MAN-1", "businessId": business_id}
        )
        checks.check(
            "a catalog product is created from the manual line",
            new_product is not None
        )
        checks.check(
            "the created product starts with the received stock",
            bool(new_product) and new_product.get("currentStock") == 5
        )
        checks.check(
            "the created product uses the supplied selling price",
            bool(new_product) and new_product.get("sellingPrice") == 150
        )

        received_order = create_resolution.json() if create_resolution.status_code == 200 else {}
        checks.check(
            "the fully received order is marked Completed",
            received_order.get("status") == "Completed"
        )

        catalog_after = products_collection.find_one({"_id": catalog_oid})
        checks.check(
            "the existing catalog product stock was incremented",
            catalog_after.get("currentStock") == 5
        )
        checks.check(
            "stock-in transactions were logged for the receipt",
            transactions_collection.count_documents(
                {"businessId": business_id, "type": "Stock In"}
            ) >= 2
        )

        # ------------------------------------------------------------
        # Receiving with action "link" maps to an existing product
        # ------------------------------------------------------------
        link_po = client.post(
            "/purchase-orders/",
            json=po_payload([
                {**manual_item, "name": "Link Target Item", "sku": "TEST-PO-LINK-1",
                 "quantity": 4, "unitCost": 25, "totalCost": 100}
            ], 100),
            headers=headers,
        )
        link_order = link_po.json()
        link_line = link_order["items"][0]
        client.put(
            f"/purchase-orders/{link_order['id']}/status",
            json={"status": "Approved"},
            headers=headers,
        )

        products_before = products_collection.count_documents(
            {"businessId": business_id}
        )
        link_receive = client.post(
            f"/purchase-orders/{link_order['id']}/receive",
            json={
                "receivedQuantities": {link_line["productId"]: 4},
                "manualItemResolutions": {
                    link_line["productId"]: {"action": "link", "productId": catalog_id}
                },
            },
            headers=headers,
        )
        checks.check(
            "receiving with action 'link' succeeds (200)",
            link_receive.status_code == 200
        )
        checks.check(
            "linking does not create a new catalog product",
            products_collection.count_documents({"businessId": business_id}) == products_before
        )
        checks.check(
            "the linked product stock was incremented",
            products_collection.find_one({"_id": catalog_oid}).get("currentStock") == 9
        )

        # ------------------------------------------------------------
        # Duplicate catalog products are rejected at receiving time
        # ------------------------------------------------------------
        dup_po = client.post(
            "/purchase-orders/",
            json=po_payload([
                {**manual_item, "name": "Duplicate Attempt", "sku": None,
                 "quantity": 1, "unitCost": 10, "totalCost": 10}
            ], 10),
            headers=headers,
        )
        dup_order = dup_po.json()
        dup_line = dup_order["items"][0]
        client.put(
            f"/purchase-orders/{dup_order['id']}/status",
            json={"status": "Approved"},
            headers=headers,
        )

        dup_receive = client.post(
            f"/purchase-orders/{dup_order['id']}/receive",
            json={
                "receivedQuantities": {dup_line["productId"]: 1},
                "manualItemResolutions": {
                    dup_line["productId"]: {
                        "action": "create",
                        "sku": "TEST-PO-MAN-1",
                        "sellingPrice": 20,
                    }
                },
            },
            headers=headers,
        )
        checks.check(
            "creating a duplicate SKU at receiving is rejected (409)",
            dup_receive.status_code == 409
        )

        # ------------------------------------------------------------
        # Business isolation
        # ------------------------------------------------------------
        other_email = f"po_other{TEST_EMAIL_SUFFIX}"
        make_owner(other_email)
        other_headers = auth_headers(other_email)

        foreign = client.post(
            f"/purchase-orders/{link_order['id']}/receive",
            json={
                "receivedQuantities": {link_line["productId"]: 1},
                "manualItemResolutions": {
                    link_line["productId"]: {"action": "link", "productId": catalog_id}
                },
            },
            headers=other_headers,
        )
        checks.check(
            "another business cannot receive this PO (404)",
            foreign.status_code == 404
        )

        # ------------------------------------------------------------
        # Role enforcement
        # ------------------------------------------------------------
        staff_email = f"po_staff{TEST_EMAIL_SUFFIX}"
        make_owner(staff_email, role="Staff")
        staff_headers = auth_headers(staff_email)
        staff_create = client.post(
            "/purchase-orders/",
            json=po_payload([{**manual_item, "quantity": 1, "unitCost": 10, "totalCost": 10}], 10),
            headers=staff_headers,
        )
        checks.check(
            "Staff cannot create purchase orders (403)",
            staff_create.status_code == 403
        )

        unauth = client.post("/purchase-orders/", json=po_payload([manual_item], 500))
        checks.check(
            "unauthenticated PO creation is rejected (401/403)",
            unauth.status_code in (401, 403)
        )


if __name__ == "__main__":
    try:
        run_suite()
    finally:
        cleanup()

    print("\n" + "=" * 60)
    print(f"RESULT: {checks.passed} passed, {checks.failed} failed")
    print("=" * 60)

    sys.exit(1 if checks.failed else 0)
