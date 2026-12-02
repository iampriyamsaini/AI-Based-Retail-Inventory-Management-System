
"""Stockify AI - POS customer-detail validation + oversell protection suite.

Exercises the real API + database to confirm that a POS sale cannot be
completed without a valid customer name and phone number, that invalid
payloads never create a sale or move stock, and that completed sales store
the normalised customer details. It does NOT require pytest and can be run
directly:

    .venv/Scripts/python.exe tests/test_pos_validation.py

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

TEST_EMAIL_SUFFIX = "@pos-validation-test.local"
TEST_INVOICE_PREFIX = "TEST-POSVAL-"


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
        "businessName": f"POS Validation {email}",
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
        {"email": {"$regex": "@pos-validation-test\\.local$"}}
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

    if effective != REQUIRED_DATABASE:
        print("Refusing to run: wrong database.")
        return

    with TestClient(app) as client:

        def login(email, password="Passw0rd!X"):
            return client.post(
                "/auth/login",
                json={"email": email, "password": password}
            )

        business_id = make_owner(f"posval_a{TEST_EMAIL_SUFFIX}")
        store_profile = {
            "businessId": business_id,
            "logoUrl": "/uploads/pos-validation-logo.png",
            "address": "12 Test Market Road",
            "phone": "+91 1234567890",
            "email": "billing@pos-validation-test.local",
            "gstNumber": "TESTGSTIN123",
            "receiptHeader": "Thank you for shopping",
            "receiptFooter": "Returns accepted as per policy"
        }
        store_settings_collection.update_one(
            {"_id": business_id},
            {"$set": store_profile},
            upsert=True
        )
        headers = {
            "Authorization": (
                f"Bearer {login(f'posval_a{TEST_EMAIL_SUFFIX}').json()['access_token']}"
            )
        }

        product = client.post("/products/", json={
            "name": "Validation Item", "sku": "TEST-POSVAL-1",
            "sellingPrice": 100, "currentStock": 10, "minStockLevel": 2
        }, headers=headers)
        product_id = product.json()["id"]
        # Product ids (PRD-###) are only unique per business, so resolve the
        # exact document by businessId + Mongo _id to avoid other businesses.
        product_oid = products_collection.find_one(
            {"id": product_id, "businessId": business_id}
        )["_id"]
        created["products"].append(product_oid)
        checks.check("product created for POS validation", product.status_code == 200)

        def sale_payload(invoice, name="Valid Customer",
                         phone="+919876543210", qty=1,
                         address="12 Main Street\nBengaluru 560001"):
            return {
                "invoiceNumber": f"{TEST_INVOICE_PREFIX}{invoice}",
                "customerName": name,
                "customerPhone": phone,
                "customerAddress": address,
                "items": [{"productId": product_id, "quantity": qty}],
                "discountPercent": 0,
                "paymentMethod": "Cash",
            }

        def current_stock():
            return products_collection.find_one({"_id": product_oid})["currentStock"]

        # ------------------------------------------------------------
        # Mandatory customer name
        # ------------------------------------------------------------
        missing_name = client.post(
            "/sales/", json=sale_payload("NAME-MISSING", name=""), headers=headers
        )
        checks.check(
            "sale with empty customer name is rejected (422)",
            missing_name.status_code == 422
        )

        whitespace_name = client.post(
            "/sales/", json=sale_payload("NAME-SPACE", name="   "), headers=headers
        )
        checks.check(
            "sale with whitespace-only customer name is rejected (422)",
            whitespace_name.status_code == 422
        )

        no_name_field = client.post("/sales/", json={
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}NAME-ABSENT",
            "customerPhone": "+919876543210",
            "items": [{"productId": product_id, "quantity": 1}],
            "discountPercent": 0,
            "paymentMethod": "Cash",
        }, headers=headers)
        checks.check(
            "sale with a missing customer name field is rejected (422)",
            no_name_field.status_code == 422
        )

        # ------------------------------------------------------------
        # Mandatory customer phone
        # ------------------------------------------------------------
        empty_phone = client.post(
            "/sales/", json=sale_payload("PHONE-EMPTY", phone=""), headers=headers
        )
        checks.check(
            "sale with empty customer phone is rejected (422)",
            empty_phone.status_code == 422
        )

        whitespace_phone = client.post(
            "/sales/", json=sale_payload("PHONE-SPACE", phone="   "), headers=headers
        )
        checks.check(
            "sale with whitespace-only customer phone is rejected (422)",
            whitespace_phone.status_code == 422
        )

        no_plus_phone = client.post(
            "/sales/", json=sale_payload("PHONE-NOPLUS", phone="919876543210"),
            headers=headers
        )
        checks.check(
            "sale with a phone missing the country code is rejected (422)",
            no_plus_phone.status_code == 422
        )

        invalid_phone = client.post(
            "/sales/", json=sale_payload("PHONE-BAD", phone="+91123"),
            headers=headers
        )
        checks.check(
            "sale with an invalid phone number is rejected (422)",
            invalid_phone.status_code == 422
        )

        # ------------------------------------------------------------
        # Mandatory customer address (at least one line)
        # ------------------------------------------------------------
        empty_address = client.post(
            "/sales/", json=sale_payload("ADDR-EMPTY", address=""), headers=headers
        )
        checks.check(
            "sale with an empty customer address is rejected (422)",
            empty_address.status_code == 422
        )

        whitespace_address = client.post(
            "/sales/", json=sale_payload("ADDR-SPACE", address="   \n  \t "),
            headers=headers
        )
        checks.check(
            "sale with a whitespace-only customer address is rejected (422)",
            whitespace_address.status_code == 422
        )

        # ------------------------------------------------------------
        # Invalid payloads must not create sales or move stock
        # ------------------------------------------------------------
        checks.check(
            "no sale documents were created by the rejected requests",
            sales_collection.count_documents(
                {"invoiceNumber": {"$regex": f"^{TEST_INVOICE_PREFIX}"}}
            ) == 0
        )

        checks.check(
            "stock is unchanged after the rejected requests",
            current_stock() == 10
        )

        # ------------------------------------------------------------
        # Quantity guards + oversell protection
        # ------------------------------------------------------------
        zero_qty = client.post(
            "/sales/", json=sale_payload("QTY-ZERO", qty=0), headers=headers
        )
        checks.check(
            "sale with zero quantity is rejected (422)",
            zero_qty.status_code == 422
        )

        negative_qty = client.post(
            "/sales/", json=sale_payload("QTY-NEG", qty=-3), headers=headers
        )
        checks.check(
            "sale with a negative quantity is rejected (422)",
            negative_qty.status_code == 422
        )

        oversell = client.post(
            "/sales/", json=sale_payload("QTY-OVER", qty=999), headers=headers
        )
        checks.check(
            "sale exceeding available stock is rejected (400)",
            oversell.status_code == 400
        )

        checks.check(
            "stock is unchanged after the oversell attempt",
            current_stock() == 10
        )

        # ------------------------------------------------------------
        # Valid details complete the sale and persist normalised data
        # ------------------------------------------------------------
        valid = client.post(
            "/sales/",
            json=sale_payload("OK-1", name="  Jane Doe  ", phone="+919876543210", qty=2),
            headers=headers
        )
        checks.check("valid sale completes (200)", valid.status_code == 200)

        if valid.status_code == 200:
            saved = valid.json()
            checks.check(
                "saved customer name is trimmed",
                saved.get("customerName") == "Jane Doe"
            )
            checks.check(
                "saved customer phone is normalised to E.164",
                saved.get("customerPhone") == "+919876543210"
            )
            checks.check(
                "saved customer address is persisted",
                saved.get("customerAddress")
                == "12 Main Street\nBengaluru 560001"
            )
            checks.check(
                "invoice response includes the authenticated business profile",
                saved.get("businessProfile", {}).get("logoUrl")
                == store_profile["logoUrl"]
                and saved.get("businessProfile", {}).get("address")
                == store_profile["address"]
                and saved.get("businessProfile", {}).get("gstNumber")
                == store_profile["gstNumber"]
            )
            checks.check(
                "invoice line items retain the product SKU",
                saved.get("items", [{}])[0].get("sku") == "TEST-POSVAL-1"
            )
        else:
            print("    detail:", valid.text)

        checks.check(
            "stock is decremented by the completed sale",
            current_stock() == 8
        )

        # ------------------------------------------------------------
        # Historical invoices remain accessible with their details
        # ------------------------------------------------------------
        history = client.get("/sales/", headers=headers)
        stored = None
        if history.status_code == 200:
            stored = next(
                (
                    s for s in history.json()
                    if s.get("invoiceNumber") == f"{TEST_INVOICE_PREFIX}OK-1"
                ),
                None,
            )

        checks.check(
            "completed sale is retrievable from the sales history",
            stored is not None
        )
        checks.check(
            "historical invoice retains its customer details",
            stored is not None
            and stored.get("customerPhone") == "+919876543210"
            and stored.get("customerName") == "Jane Doe"
            and stored.get("customerAddress") == "12 Main Street\nBengaluru 560001"
        )
        checks.check(
            "historical invoice retains its business branding snapshot",
            stored is not None
            and stored.get("businessProfile", {}).get("logoUrl")
            == store_profile["logoUrl"]
        )

        # ------------------------------------------------------------
        # Unauthenticated requests are still rejected
        # ------------------------------------------------------------
        unauth = client.post("/sales/", json=sale_payload("UNAUTH"))
        checks.check(
            "unauthenticated sale request is rejected (401/403)",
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
