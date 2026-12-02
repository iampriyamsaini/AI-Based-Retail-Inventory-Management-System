"""Stockify AI - Invoice verification QR test suite.

Exercises the real API + database for the public, privacy-controlled invoice
verification endpoint that backs the QR code printed on every invoice.
It does NOT require pytest and can be run directly:

    venv/Scripts/python.exe tests/test_invoice_verification.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import base64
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

TEST_EMAIL_SUFFIX = "@invoice-verify-test.local"
TEST_INVOICE_PREFIX = "TEST-VERIFY-"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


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


def make_owner(email, business_name):
    business = businesses_collection.insert_one({
        "businessName": business_name,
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
        "role": "Admin",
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
        {"email": {"$regex": "@invoice-verify-test\\.local$"}}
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

        def login(email):
            return client.post(
                "/auth/login",
                json={"email": email, "password": "Passw0rd!X"}
            )

        business_a = make_owner(
            f"verify_a{TEST_EMAIL_SUFFIX}", "Verify Business A"
        )
        make_owner(f"verify_b{TEST_EMAIL_SUFFIX}", "Verify Business B")

        headers_a = {
            "Authorization":
                f"Bearer {login(f'verify_a{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }

        # Give business A a GSTIN so the QR payload can be checked.
        client.put(
            "/settings/store",
            json={"gstNumber": "29ABCDE1234F1Z5"},
            headers=headers_a
        )

        product = client.post("/products/", json={
            "name": "Verification Widget",
            "sku": "TEST-VERIFY-SKU",
            "sellingPrice": 250,
            "currentStock": 20,
            "minStockLevel": 2,
            "gstRate": 18
        }, headers=headers_a)
        track_product(product)
        product_id = product.json()["id"]

        invoice_number = f"{TEST_INVOICE_PREFIX}1001"

        sale = client.post("/sales/", json={
            "invoiceNumber": invoice_number,
            "customerName": "Verify Customer",
            "customerPhone": "+919876543210",
            "customerAddress": "12 Main Street\nBengaluru 560001",
            "items": [{"productId": product_id, "quantity": 2}],
            "discountPercent": 0,
            "paymentMethod": "Cash"
        }, headers=headers_a)

        checks.check(
            "sale creation succeeds and returns the invoice",
            sale.status_code == 200
                and sale.json().get("invoiceNumber") == invoice_number
        )

        body = sale.json() if sale.status_code == 200 else {}

        verify_url = body.get("verifyUrl") or ""
        qr_data_uri = body.get("qrDataUri") or ""

        checks.check(
            "the sale response includes a signed verification URL",
            "/verify-invoice?" in verify_url
                and f"invoice={invoice_number}" in verify_url
                and "sig=" in verify_url
                and business_a in verify_url
        )

        # ------------------------------------------------------------
        # The QR must be a real, decodable PNG image (works in preview,
        # downloaded PDF and print, since it is embedded as a data URI).
        # ------------------------------------------------------------
        png_ok = False
        if qr_data_uri.startswith("data:image/png;base64,"):
            try:
                raw = base64.b64decode(qr_data_uri.split(",", 1)[1])
                png_ok = raw.startswith(PNG_SIGNATURE) and len(raw) > 100
            except Exception:
                png_ok = False

        checks.check(
            "the QR is a valid embedded PNG image",
            png_ok
        )

        # ------------------------------------------------------------
        # Public verification endpoint - no authentication required
        # ------------------------------------------------------------
        signature = verify_url.split("sig=", 1)[1] if "sig=" in verify_url else ""

        public = client.get("/sales/verify", params={
            "business": business_a,
            "invoice": invoice_number,
            "sig": signature
        })

        checks.check(
            "the public verify endpoint returns 200 without authentication",
            public.status_code == 200
        )

        payload = public.json() if public.status_code == 200 else {}

        checks.check(
            "the response is marked verified with the correct invoice number",
            payload.get("verified") is True
                and payload.get("invoice", {}).get("number") == invoice_number
        )

        checks.check(
            "the invoice date is returned from the stored record",
            payload.get("invoice", {}).get("date") == body.get("date")
        )

        checks.check(
            "the issuer business name and GSTIN are returned",
            payload.get("issuer", {}).get("name") == "Verify Business A"
                and payload.get("issuer", {}).get("gstin") == "29ABCDE1234F1Z5"
        )

        # ------------------------------------------------------------
        # Privacy: customer contact details are masked
        # ------------------------------------------------------------
        customer_phone = payload.get("customer", {}).get("phone", "")

        checks.check(
            "the customer phone is masked (only the last four digits shown)",
            customer_phone == "********3210"
                and "9876543210" not in customer_phone
        )

        customer_address = payload.get("customer", {}).get("address", "")

        checks.check(
            "the customer address is truncated to the first line",
            customer_address == "12 Main Street"
                and "560001" not in customer_address
        )

        checks.check(
            "the customer name is returned for the invoice",
            payload.get("customer", {}).get("name") == "Verify Customer"
        )

        # ------------------------------------------------------------
        # Line items and totals come from the stored invoice
        # ------------------------------------------------------------
        items = payload.get("items") or []

        checks.check(
            "line items include product, quantity, taxable value and GST",
            len(items) == 1
                and items[0].get("name") == "Verification Widget"
                and items[0].get("quantity") == 2
                and abs(float(items[0].get("taxableAmount")) - 500.0) < 0.001
                and abs(float(items[0].get("taxAmount")) - 90.0) < 0.001
        )

        checks.check(
            "the GST breakup is returned from the stored record",
            len(payload.get("totals", {}).get("taxBreakup") or []) == 1
                and abs(
                    float(payload["totals"]["taxBreakup"][0]["taxAmount"]) - 90.0
                ) < 0.001
        )

        checks.check(
            "the grand total matches the stored sale total",
            abs(
                float(payload.get("totals", {}).get("grandTotal", 0))
                - float(body.get("total", -1))
            ) < 0.001
        )

        # ------------------------------------------------------------
        # GST compliance + no sensitive leakage
        # ------------------------------------------------------------
        checks.check(
            "the payload states it is not a GSTN-signed e-invoice QR",
            "not a GSTN" in (payload.get("verificationNotice") or "")
        )

        raw_payload = public.text

        checks.check(
            "no sensitive fields leak through the public endpoint",
            "cashierId" not in raw_payload
                and '"customerPhone"' not in raw_payload
                and "9876543210" not in raw_payload
        )

        # ------------------------------------------------------------
        # Security: forged / cross-business links are rejected
        # ------------------------------------------------------------
        forged = client.get("/sales/verify", params={
            "business": business_a,
            "invoice": invoice_number,
            "sig": "0" * 32
        })

        checks.check(
            "a forged signature is rejected (404)",
            forged.status_code == 404
        )

        # Business B cannot reach business A's invoice even if it knows the
        # invoice number: the signature is bound to the business id, so the
        # link only resolves under its own business.
        valid_link = client.get("/sales/verify", params={
            "business": business_a,
            "invoice": invoice_number,
            "sig": signature
        })

        checks.check(
            "the same invoice number cannot verify under another business id",
            client.get("/sales/verify", params={
                "business": "000000000000000000000000",
                "invoice": invoice_number,
                "sig": signature
            }).status_code == 404
        )

        # Sanity: the valid link still verifies (guards against an
        # accidental universal lockout).
        checks.check(
            "the original signed link still verifies",
            valid_link.status_code == 200
        )

        missing_sig = client.get("/sales/verify", params={
            "business": business_a,
            "invoice": invoice_number
        })

        checks.check(
            "a missing signature never returns invoice data",
            missing_sig.status_code not in (200,) and "items" not in missing_sig.text
        )

        # ------------------------------------------------------------
        # The sales list (used by the Sales page invoice preview) also
        # carries the verification URL / QR.
        # ------------------------------------------------------------
        listed = client.get("/sales/", headers=headers_a).json()
        listed_ok = any(
            s.get("invoiceNumber") == invoice_number
                and s.get("verifyUrl")
                and s.get("qrDataUri", "").startswith("data:image/png;base64,")
            for s in listed
        )

        checks.check(
            "the sales list exposes the verification URL and QR per invoice",
            listed_ok
        )


def main():
    print("=" * 64)
    print("Stockify AI - Invoice Verification QR test suite")
    print("=" * 64)

    try:
        run_suite()
    finally:
        cleanup()
        print("-" * 64)
        print("Test data cleaned up.")

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")
    print("RESULT: " + ("ALL CHECKS PASSED" if checks.failed == 0 else "FAILURES PRESENT"))
    print("=" * 64)

    return 0 if checks.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
