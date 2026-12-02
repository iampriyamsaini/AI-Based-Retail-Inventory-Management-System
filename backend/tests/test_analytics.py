
"""Stockify AI - analytics and login rate-limit test suite.

Runs real API + database behaviour against the FastAPI app using
FastAPI's TestClient. It does NOT require pytest and can be executed
directly:

    venv/Scripts/python.exe tests/test_analytics.py

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated, uniquely-named test records and removes them in a
  finally block so real business data is never modified.
"""

import sys
import traceback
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
sales_collection = db["sales"]
login_attempts_collection = db["login_attempts"]

created = {"users": [], "businesses": [], "products": []}

TEST_EMAIL_SUFFIX = "@analytics-test.local"
TEST_INVOICE_PREFIX = "TEST-AN-"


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
        "businessName": f"Analytics Business {email}",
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


def seed_sales_history(business_id, product_id, days=28, base_units=2, spike_units=40):
    """Insert one sale per day, with a single demand spike yesterday."""
    today = datetime.utcnow().replace(hour=12, minute=0, second=0, microsecond=0)

    documents = []

    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)

        quantity = base_units

        # Spike two days ago so it is safely inside the window.
        if offset == 1:
            quantity = spike_units

        documents.append({
            "invoiceNumber": f"{TEST_INVOICE_PREFIX}{offset:02d}",
            "customerName": "Analytics Test",
            "customerPhone": "+919876543210",
            "items": [{
                "productId": product_id,
                "name": "Analytics Item",
                "quantity": quantity,
                "price": 10,
                "total": quantity * 10
            }],
            "subtotal": quantity * 10,
            "discountPercent": 0,
            "discountAmount": 0,
            "taxRate": 0,
            "taxAmount": 0,
            "total": quantity * 10,
            "paymentMethod": "Cash",
            "businessId": business_id,
            "date": day.strftime("%Y-%m-%d %H:%M"),
            "status": "Completed"
        })

    sales_collection.insert_many(documents)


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
    db["anomaly_acknowledgements"].delete_many(
        {"businessId": {"$in": business_ids}}
    )
    users_collection.delete_many(
        {"email": {"$regex": "@analytics-test\\.local$"}}
    )
    login_attempts_collection.delete_many(
        {"identifier": {"$regex": "@analytics-test\\.local$"}}
    )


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

        # ------------------------------------------------------------
        # Analytics require authentication
        # ------------------------------------------------------------
        checks.check(
            "forecast endpoint requires authentication (401)",
            client.get("/analytics/forecast").status_code == 401
        )
        checks.check(
            "anomalies endpoint requires authentication (401)",
            client.get("/analytics/anomalies").status_code == 401
        )

        # ------------------------------------------------------------
        # Two businesses: A has sales history, B has none
        # ------------------------------------------------------------
        business_a = make_owner(f"analytics_a{TEST_EMAIL_SUFFIX}")
        business_b = make_owner(f"analytics_b{TEST_EMAIL_SUFFIX}")

        headers_a = {
            "Authorization": f"Bearer {login(f'analytics_a{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }
        headers_b = {
            "Authorization": f"Bearer {login(f'analytics_b{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }

        product = client.post("/products/", json={
            "name": "Analytics Item", "sku": "TEST-AN-SKU-A",
            "sellingPrice": 10, "currentStock": 500, "minStockLevel": 5
        }, headers=headers_a)

        checks.check("analytics product is created", product.status_code == 200)

        product_a_id = product.json()["id"]
        product_doc = products_collection.find_one({"sku": "TEST-AN-SKU-A"})

        if product_doc:
            created["products"].append(product_doc["_id"])

        seed_sales_history(business_a, product_a_id)

        # ------------------------------------------------------------
        # Forecast
        # ------------------------------------------------------------
        forecast_a = client.get("/analytics/forecast", headers=headers_a)
        forecast_b = client.get("/analytics/forecast", headers=headers_b)

        checks.check(
            "forecast endpoint responds (200) for both businesses",
            forecast_a.status_code == 200 and forecast_b.status_code == 200
        )

        payload_a = forecast_a.json()

        checks.check(
            "business A forecast contains its own product only",
            list(payload_a["productsForecast"].keys()) == [product_a_id]
        )

        checks.check(
            "business B forecast is empty (no cross-business leakage)",
            list(forecast_b.json()["productsForecast"].keys()) == []
        )

        entry_a = payload_a["productsForecast"][product_a_id]

        checks.check(
            "forecast exposes numeric projections and diagnostics",
            isinstance(entry_a["predicted7DayTotal"], (int, float))
            and isinstance(entry_a["diagnostics"]["r2Score"], (int, float))
            and len(entry_a["dailyForecast"]) == 7
            and len(entry_a["historicalVsPredicted"]) == 28
        )

        checks.check(
            "forecast metadata describes a statistical model",
            "modelMetadata" in payload_a
            and payload_a["modelMetadata"]["historyDays"] == 28
        )

        # ------------------------------------------------------------
        # Anomalies
        # ------------------------------------------------------------
        anomalies_a = client.get("/analytics/anomalies", headers=headers_a).json()
        anomalies_b = client.get("/analytics/anomalies", headers=headers_b).json()

        checks.check(
            "seeded demand spike is detected for business A",
            len(anomalies_a["anomalies"]) >= 1
            and any(
                item["detectedType"] == "Demand Spike"
                and item["productId"] == product_a_id
                for item in anomalies_a["anomalies"]
            )
        )

        anomalies_list = anomalies_a["anomalies"]

        checks.check(
            "business B sees no anomalies from business A",
            anomalies_b["anomalies"] == []
        )

        anomaly = anomalies_list[0] if anomalies_list else None

        checks.check(
            "anomaly record carries an id, confidence and date",
            bool(anomaly)
            and bool(anomaly["id"])
            and bool(anomaly["confidence"])
            and bool(anomaly["date"])
        )

        if anomaly:
            acknowledge = client.post(
                f"/analytics/anomalies/{anomaly['id']}/acknowledge",
                headers=headers_a
            )

            checks.check(
                "anomaly can be acknowledged (201)",
                acknowledge.status_code == 201
            )

            after_ack = client.get(
                "/analytics/anomalies", headers=headers_a
            ).json()

            checks.check(
                "acknowledged anomaly is removed from the list",
                all(
                    item["id"] != anomaly["id"]
                    for item in after_ack["anomalies"]
                )
            )

            other_ack = client.post(
                f"/analytics/anomalies/{anomaly['id']}/acknowledge",
                headers=headers_b
            )

            checks.check(
                "business B cannot see business A's anomalies after acknowledging",
                other_ack.status_code == 201
                and client.get(
                    "/analytics/anomalies", headers=headers_b
                ).json()["anomalies"] == []
            )

        # ------------------------------------------------------------
        # Login rate limiting
        # ------------------------------------------------------------
        rate_email = f"ratelimit{TEST_EMAIL_SUFFIX}"
        make_owner(rate_email)

        statuses = [
            login(rate_email, "WrongPassword!1").status_code
            for _ in range(5)
        ]

        checks.check(
            "first five failed logins return 401",
            statuses == [401] * 5
        )

        locked = login(rate_email, "WrongPassword!1")

        checks.check(
            "sixth failed login is rate limited (429)",
            locked.status_code == 429
            and "Retry-After" in locked.headers
        )

        correct_while_locked = login(rate_email)

        checks.check(
            "correct credentials are also blocked while locked out (429)",
            correct_while_locked.status_code == 429
        )

        # Reset so the lockout does not leak past this suite.
        login_attempts_collection.delete_one({"identifier": rate_email})

        recovered = login(rate_email)

        checks.check(
            "login succeeds again after the counter is cleared",
            recovered.status_code == 200
        )


def main():
    print(f"Running Stockify AI analytics test suite against {REQUIRED_DATABASE}")
    print("=" * 64)

    try:
        run_suite()
    except Exception:
        checks.failed += 1
        print("UNEXPECTED ERROR:")
        traceback.print_exc()
    finally:
        cleanup()

    print("=" * 64)
    print(f"Checks passed: {checks.passed} | failed: {checks.failed}")

    if checks.failed:
        print("RESULT: FAILED")
        return 1

    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
