
"""Stockify AI - POS + GST test suite.

Exercises the real API + database for product-level GST slabs, the
business default GST, the editable POS GST override and the server-side
per-line tax computation. It does NOT require pytest and can be run
directly:

    venv/Scripts/python.exe tests/test_pos_gst.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
from datetime import datetime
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
sales_collection = db["sales"]
store_settings_collection = db["store_settings"]

created = {"users": [], "businesses": [], "products": []}

TEST_EMAIL_SUFFIX = "@pos-gst-test.local"
TEST_INVOICE_PREFIX = "TEST-GST-"

EQUAL = lambda a, b: abs(float(a) - float(b)) < 0.001  # noqa: E731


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
        "businessName": f"GST Business {email}",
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


def cleanup():
    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    business_ids = [str(value) for value in created["businesses"]]

    sales_collection.delete_many(
        {"invoiceNumber": {"$regex": f"^{TEST_INVOICE_PREFIX}"}}
    )
    store_settings_collection.delete_many({"_id": {"$in": business_ids}})
    users_collection.delete_many(
        {"email": {"$regex": "@pos-gst-test\\.local$"}}
    )


def track_product(response):
    doc = products_collection.find_one({"id": response.json()["id"]})
    if doc:
        created["products"].append(doc["_id"])


def run_suite():
    effective = verify_effective_database()
    checks.check(
        f"effective database is {REQUIRED_DATABASE} (got {effective})",
        effective == REQUIRED_DATABASE
    )

    with TestClient(app) as client:

        def login(email, password="Passw0rd!X"):
            return client.post(
                "/auth/login",
                json={"email": email, "password": password}
            )

        business_a = make_owner(f"gst_a{TEST_EMAIL_SUFFIX}")
        business_b = make_owner(f"gst_b{TEST_EMAIL_SUFFIX}")

        headers_a = {
            "Authorization": f"Bearer {login(f'gst_a{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }
        headers_b = {
            "Authorization": f"Bearer {login(f'gst_b{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }

        # ------------------------------------------------------------
        # Business default GST is persisted through the store settings API
        # ------------------------------------------------------------
        settings_update = client.put(
            "/settings/store",
            json={"taxRate": 12},
            headers=headers_a
        )

        checks.check(
            "business A can set its default GST to 12%",
            settings_update.status_code == 200
            and settings_update.json().get("taxRate") == 12
        )

        settings_b = client.get("/settings/store", headers=headers_b)

        checks.check(
            "business B keeps the platform default GST of 5%",
            settings_b.status_code == 200
            and settings_b.json().get("taxRate") == 5
        )

        checks.check(
            "changing business A's GST does not affect business B",
            client.get("/settings/store", headers=headers_a).json().get("taxRate") == 12
        )

        # ------------------------------------------------------------
        # Product-level GST: default, explicit and validated
        # ------------------------------------------------------------
        default_product = client.post("/products/", json={
            "name": "Default GST Item", "sku": "TEST-GST-DEFAULT",
            "sellingPrice": 100, "currentStock": 50, "minStockLevel": 5
        }, headers=headers_a)

        checks.check(
            "new product inherits the business default GST (12)",
            default_product.status_code == 200
            and default_product.json().get("gstRate") == 12
        )
        track_product(default_product)

        explicit_product = client.post("/products/", json={
            "name": "Explicit GST Item", "sku": "TEST-GST-EXPLICIT",
            "sellingPrice": 100, "currentStock": 50, "minStockLevel": 5,
            "gstRate": 18
        }, headers=headers_a)

        checks.check(
            "product can be created with an explicit GST slab (18)",
            explicit_product.status_code == 200
            and explicit_product.json().get("gstRate") == 18
        )
        track_product(explicit_product)

        five_product = client.post("/products/", json={
            "name": "Five Percent Item", "sku": "TEST-GST-FIVE",
            "sellingPrice": 100, "currentStock": 50, "minStockLevel": 5,
            "gstRate": 5
        }, headers=headers_a)

        checks.check(
            "product can be created with a 5% GST slab",
            five_product.status_code == 200
            and five_product.json().get("gstRate") == 5
        )
        track_product(five_product)

        invalid_product = client.post("/products/", json={
            "name": "Bad GST Item", "sku": "TEST-GST-BAD",
            "sellingPrice": 100, "currentStock": 10, "minStockLevel": 5,
            "gstRate": 7
        }, headers=headers_a)

        checks.check(
            "an unsupported product GST slab is rejected (400)",
            invalid_product.status_code == 400
        )

        invalid_update = client.put(
            f"/products/{explicit_product.json()['id']}",
            json={"gstRate": 99},
            headers=headers_a
        )

        checks.check(
            "an unsupported GST slab on update is rejected (400)",
            invalid_update.status_code == 400
        )

        # ------------------------------------------------------------
        # Independent businesses get their own default GST on products
        # ------------------------------------------------------------
        product_b = client.post("/products/", json={
            "name": "Business B Item", "sku": "TEST-GST-B",
            "sellingPrice": 100, "currentStock": 50, "minStockLevel": 5
        }, headers=headers_b)

        checks.check(
            "business B's product uses business B's default GST (5)",
            product_b.status_code == 200
            and product_b.json().get("gstRate") == 5
        )
        track_product(product_b)

        # ------------------------------------------------------------
        # Per-line GST on a sale (item-rate mode: no client taxRate)
        # ------------------------------------------------------------
        item_ids = {
            "explicit": explicit_product.json()["id"],
            "five": five_product.json()["id"],
        }

        sale_18 = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}18",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": item_ids["explicit"], "quantity": 2}],
            "discountPercent": 0,
            "paymentMethod": "Cash"
        }, headers=headers_a)

        body_18 = sale_18.json() if sale_18.status_code == 200 else {}

        checks.check(
            "a sale without an override is taxed at the product's slab (18%)",
            sale_18.status_code == 200
            and body_18.get("taxRate") == 18
            and EQUAL(body_18.get("taxAmount"), 36)
            and EQUAL(body_18.get("total"), 236)
        )

        checks.check(
            "the 18% sale records a single-rate GST breakup",
            isinstance(body_18.get("taxBreakup"), list)
            and len(body_18["taxBreakup"]) == 1
            and body_18["taxBreakup"][0].get("rate") == 18
            and EQUAL(body_18["taxBreakup"][0].get("taxAmount"), 36)
        )

        checks.check(
            "each sale line records its own GST slab and tax",
            body_18.get("items")
            and body_18["items"][0].get("gstRate") == 18
            and EQUAL(body_18["items"][0].get("taxAmount"), 36)
        )

        # ------------------------------------------------------------
        # Discount is applied before tax
        # ------------------------------------------------------------
        sale_discount = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}DISC",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": item_ids["explicit"], "quantity": 1}],
            "discountPercent": 10,
            "paymentMethod": "Cash"
        }, headers=headers_a)

        body_discount = sale_discount.json() if sale_discount.status_code == 200 else {}

        checks.check(
            "GST is computed on the discounted taxable amount (16.20)",
            sale_discount.status_code == 200
            and EQUAL(body_discount.get("discountAmount"), 10)
            and EQUAL(body_discount.get("taxAmount"), 16.20)
            and EQUAL(body_discount.get("total"), 106.20)
        )

        # ------------------------------------------------------------
        # Editable POS GST override (invoice-wide)
        # ------------------------------------------------------------
        sale_override = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}OVR",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": item_ids["explicit"], "quantity": 2}],
            "discountPercent": 0,
            "paymentMethod": "Cash",
            "taxRate": 5
        }, headers=headers_a)

        body_override = sale_override.json() if sale_override.status_code == 200 else {}

        checks.check(
            "a cashier GST override replaces the product slab (5%)",
            sale_override.status_code == 200
            and body_override.get("taxRate") == 5
            and EQUAL(body_override.get("taxAmount"), 10)
            and EQUAL(body_override.get("total"), 210)
            and body_override["items"][0].get("gstRate") == 5
        )

        invalid_override = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}BADOvr",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": item_ids["explicit"], "quantity": 1}],
            "discountPercent": 0,
            "paymentMethod": "Cash",
            "taxRate": 7
        }, headers=headers_a)

        checks.check(
            "an unsupported GST override is rejected (400)",
            invalid_override.status_code == 400
        )

        # ------------------------------------------------------------
        # Mixed basket: per-rate breakup and no single rate
        # ------------------------------------------------------------
        sale_mixed = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}MIX",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [
                {"productId": item_ids["explicit"], "quantity": 1},
                {"productId": item_ids["five"], "quantity": 1}
            ],
            "discountPercent": 0,
            "paymentMethod": "Cash"
        }, headers=headers_a)

        body_mixed = sale_mixed.json() if sale_mixed.status_code == 200 else {}
        breakup = body_mixed.get("taxBreakup") or []
        breakup_rates = sorted(group.get("rate") for group in breakup)

        checks.check(
            "a mixed basket is taxed per line (18 + 5 = 23)",
            sale_mixed.status_code == 200
            and EQUAL(body_mixed.get("taxAmount"), 23)
            and EQUAL(body_mixed.get("total"), 223)
        )

        checks.check(
            "a mixed basket reports a per-rate GST breakup with no single rate",
            body_mixed.get("taxRate") is None
            and breakup_rates == [5, 18]
        )

        # ------------------------------------------------------------
        # Stock persistence + business isolation
        # ------------------------------------------------------------
        stock_after = client.get("/products/", headers=headers_a).json()
        explicit_stock = next(
            (p["currentStock"] for p in stock_after if p["id"] == item_ids["explicit"]),
            None
        )

        checks.check(
            "stock is decremented and persisted after the GST sales",
            explicit_stock == 50 - (2 + 1 + 2 + 1)
        )

        cross_sale = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}CROSS",
            "customerName": "GST Test",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street, Bengaluru 560001",
            "items": [{"productId": item_ids["explicit"], "quantity": 1}],
            "discountPercent": 0,
            "paymentMethod": "Cash"
        }, headers=headers_b)

        checks.check(
            "business B cannot sell business A's product (404)",
            cross_sale.status_code == 404
        )

        b_products = client.get("/products/", headers=headers_b).json()

        checks.check(
            "business B never sees business A's GST-configured products",
            all(p["id"] != item_ids["explicit"] for p in b_products)
            and all(p.get("gstRate") == 5 for p in b_products)
        )

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")
    print("RESULT: " + ("ALL CHECKS PASSED" if checks.failed == 0 else "FAILURES DETECTED"))
    return checks.failed == 0


if __name__ == "__main__":
    try:
        success = run_suite()
    finally:
        cleanup()
    sys.exit(0 if success else 1)
