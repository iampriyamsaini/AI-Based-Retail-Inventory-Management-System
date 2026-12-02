
"""Stockify AI - Global business search test suite.

Exercises the real API + database for the business-scoped /search endpoint
that powers the global header search bar. It confirms that matches come
from the authenticated business's own products, suppliers and purchase
orders, and that one tenant can never see another tenant's records.

It does NOT require pytest and can be run directly:

    venv/Scripts/python.exe tests/test_search.py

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
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
transactions_collection = db["transactions"]
sales_collection = db["sales"]

created = {"users": [], "businesses": []}

TEST_EMAIL_SUFFIX = "@search-test.local"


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
        "businessName": f"Search Business {email}",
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
    business_ids = [str(value) for value in created["businesses"]]

    products_collection.delete_many({"businessId": {"$in": business_ids}})
    suppliers_collection.delete_many({"businessId": {"$in": business_ids}})
    purchase_orders_collection.delete_many({"businessId": {"$in": business_ids}})
    transactions_collection.delete_many({"businessId": {"$in": business_ids}})
    sales_collection.delete_many({"businessId": {"$in": business_ids}})

    users_collection.delete_many(
        {"email": {"$regex": "@search-test\\.local$"}}
    )

    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})


def result_titles(payload, result_type=None):
    results = payload.get("results", [])

    if result_type:
        results = [r for r in results if r.get("type") == result_type]

    return [r.get("title") for r in results]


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

        business_a = make_owner(f"search_a{TEST_EMAIL_SUFFIX}")
        business_b = make_owner(f"search_b{TEST_EMAIL_SUFFIX}")

        headers_a = {
            "Authorization": f"Bearer {login(f'search_a{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }
        headers_b = {
            "Authorization": f"Bearer {login(f'search_b{TEST_EMAIL_SUFFIX}').json()['access_token']}"
        }

        # ------------------------------------------------------------
        # Seed records owned by each business
        # ------------------------------------------------------------
        product_a = client.post("/products/", json={
            "name": "Alpha Widget", "sku": "ALPHA-001",
            "sellingPrice": 100, "currentStock": 25, "minStockLevel": 5,
            "category": "Widgets"
        }, headers=headers_a)

        checks.check(
            "business A can create a searchable product",
            product_a.status_code == 200
        )

        supplier_a = client.post("/suppliers/", json={
            "name": "Alpine Supplies", "contactPerson": "Ravi Kumar",
            "phone": "9000000001"
        }, headers=headers_a)

        checks.check(
            "business A can create a searchable supplier",
            supplier_a.status_code == 200
        )

        product_b = client.post("/products/", json={
            "name": "Bravo Gadget", "sku": "BRAVO-001",
            "sellingPrice": 50, "currentStock": 10, "minStockLevel": 2
        }, headers=headers_b)

        checks.check(
            "business B can create its own product",
            product_b.status_code == 200
        )

        purchase_orders_collection.insert_one({
            "businessId": business_a,
            "id": "PO-SEARCH-1",
            "poNumber": "PO-9001",
            "supplierName": "Alpine Supplies",
            "status": "Pending",
            "totalAmount": 500,
            "createdAt": datetime.utcnow(),
        })

        # ------------------------------------------------------------
        # Authentication + validation
        # ------------------------------------------------------------
        unauthenticated = client.get("/search", params={"q": "alpha"})

        checks.check(
            "search requires authentication (401)",
            unauthenticated.status_code == 401
        )

        short_query = client.get(
            "/search", params={"q": "a"}, headers=headers_a
        )

        checks.check(
            "a query shorter than 2 characters returns no results",
            short_query.status_code == 200
            and short_query.json().get("results") == []
        )

        # ------------------------------------------------------------
        # Product, SKU, supplier and purchase-order matches
        # ------------------------------------------------------------
        by_name = client.get(
            "/search", params={"q": "alpha"}, headers=headers_a
        ).json()

        checks.check(
            "product is found by name",
            "Alpha Widget" in result_titles(by_name, "product")
        )

        by_sku = client.get(
            "/search", params={"q": "ALPHA-001"}, headers=headers_a
        ).json()

        checks.check(
            "product is found by SKU",
            "Alpha Widget" in result_titles(by_sku, "product")
        )

        by_category = client.get(
            "/search", params={"q": "widgets"}, headers=headers_a
        ).json()

        checks.check(
            "product is found by category",
            "Alpha Widget" in result_titles(by_category, "product")
        )

        by_supplier = client.get(
            "/search", params={"q": "alpine"}, headers=headers_a
        ).json()

        checks.check(
            "supplier is found by name",
            "Alpine Supplies" in result_titles(by_supplier, "supplier")
        )

        by_contact = client.get(
            "/search", params={"q": "ravi"}, headers=headers_a
        ).json()

        checks.check(
            "supplier is found by contact person",
            "Alpine Supplies" in result_titles(by_contact, "supplier")
        )

        by_po = client.get(
            "/search", params={"q": "PO-9001"}, headers=headers_a
        ).json()

        checks.check(
            "purchase order is found by its number",
            "PO-9001" in result_titles(by_po, "purchase_order")
        )

        # ------------------------------------------------------------
        # Result shape is navigable
        # ------------------------------------------------------------
        first_product = next(
            (r for r in by_name.get("results", []) if r.get("type") == "product"),
            None
        )

        checks.check(
            "search results carry a type, title, route and subtitle",
            first_product is not None
            and first_product.get("type") == "product"
            and first_product.get("title") == "Alpha Widget"
            and first_product.get("route") == "/products"
            and bool(first_product.get("subtitle"))
        )

        # ------------------------------------------------------------
        # Business isolation
        # ------------------------------------------------------------
        b_search_alpha = client.get(
            "/search", params={"q": "alpha"}, headers=headers_b
        ).json()

        checks.check(
            "business B cannot see business A's product",
            "Alpha Widget" not in result_titles(b_search_alpha, "product")
        )

        checks.check(
            "business B cannot see business A's supplier",
            "Alpine Supplies" not in result_titles(b_search_alpha, "supplier")
        )

        b_search_bravo = client.get(
            "/search", params={"q": "bravo"}, headers=headers_b
        ).json()

        checks.check(
            "business B still finds its own product",
            "Bravo Gadget" in result_titles(b_search_bravo, "product")
        )

        a_search_bravo = client.get(
            "/search", params={"q": "bravo"}, headers=headers_a
        ).json()

        checks.check(
            "business A cannot see business B's product",
            "Bravo Gadget" not in result_titles(a_search_bravo, "product")
        )

        # ------------------------------------------------------------
        # Extended Global Search: details, inventory, sales, team, RBAC
        # ------------------------------------------------------------
        # Seed Staff user in Business A
        staff_email = f"staff_a{TEST_EMAIL_SUFFIX}"
        staff_doc = users_collection.insert_one({
            "fullName": "Staff Search Member",
            "email": staff_email,
            "phone": "+919999000111",
            "phoneNormalized": "+919999000111",
            "passwordHash": hash_password("Passw0rd!X"),
            "role": "Staff",
            "isActive": True,
            "emailVerified": True,
            "businessId": business_a,
            "createdAt": datetime.utcnow(),
        })
        created["users"].append(staff_doc.inserted_id)
        staff_token = login(staff_email).json()["access_token"]
        headers_staff = {"Authorization": f"Bearer {staff_token}"}

        # Seed inventory transaction & sales in Business A
        transactions_collection.insert_one({
            "id": "TX-SEARCH-1",
            "productId": "PRD-101",
            "productName": "Alpha Widget",
            "sku": "ALP-001",
            "type": "Stock In",
            "quantity": 10,
            "previousStock": 10,
            "updatedStock": 20,
            "date": "2026-11-28 10:00",
            "reason": "Alpha restock batch",
            "performedBy": "Admin",
            "businessId": business_a,
        })
        sales_collection.insert_one({
            "id": "INV-SEARCH-ADMIN",
            "invoiceNumber": "INV-SEARCH-ADMIN",
            "customerName": "Search Buyer Admin",
            "customerPhone": "+919811111111",
            "total": 500,
            "cashier": "Owner search_a@search-test.local",
            "cashierId": "admin-id",
            "businessId": business_a,
        })
        sales_collection.insert_one({
            "id": "INV-SEARCH-STAFF",
            "invoiceNumber": "INV-SEARCH-STAFF",
            "customerName": "Search Buyer Staff",
            "customerPhone": "+919822222222",
            "total": 250,
            "cashier": "Staff Search Member",
            "cashierId": str(staff_doc.inserted_id),
            "businessId": business_a,
        })

        # Product details: Admin sees purchasePrice, Staff does not
        admin_prod = client.get("/search", params={"q": "Alpha Widget"}, headers=headers_a).json()
        admin_p_item = next((r for r in admin_prod["results"] if r["type"] == "product"), None)
        checks.check(
            "product result includes details with purchasePrice for Admin",
            admin_p_item is not None
            and isinstance(admin_p_item.get("details"), dict)
            and "purchasePrice" in admin_p_item["details"]
        )

        staff_prod = client.get("/search", params={"q": "Alpha Widget"}, headers=headers_staff).json()
        staff_p_item = next((r for r in staff_prod["results"] if r["type"] == "product"), None)
        checks.check(
            "product result hides purchasePrice from Staff",
            staff_p_item is not None
            and isinstance(staff_p_item.get("details"), dict)
            and "purchasePrice" not in staff_p_item["details"]
        )

        # Inventory transaction search
        inv_res = client.get("/search", params={"q": "Alpha restock"}, headers=headers_a).json()
        checks.check(
            "inventory transaction is searchable",
            any(r.get("type") == "inventory" for r in inv_res.get("results", []))
        )

        # Sales search: Admin sees both, Staff sees only own sale
        admin_sales = client.get("/search", params={"q": "Search Buyer"}, headers=headers_a).json()
        admin_sale_titles = result_titles(admin_sales, "sale")
        checks.check(
            "Admin finds all business sales invoices",
            "INV-SEARCH-ADMIN" in admin_sale_titles and "INV-SEARCH-STAFF" in admin_sale_titles
        )

        staff_sales = client.get("/search", params={"q": "Search Buyer"}, headers=headers_staff).json()
        staff_sale_titles = result_titles(staff_sales, "sale")
        checks.check(
            "Staff sees only own sales invoices in global search",
            "INV-SEARCH-STAFF" in staff_sale_titles and "INV-SEARCH-ADMIN" not in staff_sale_titles
        )

        # Team member search: Admin finds Staff without passwordHash, Staff gets zero user results
        admin_users = client.get("/search", params={"q": "Staff Search Member"}, headers=headers_a).json()
        user_item = next((r for r in admin_users["results"] if r["type"] == "user"), None)
        checks.check(
            "Admin finds team member and never receives passwordHash",
            user_item is not None
            and user_item["details"].get("email") == staff_email
            and "passwordHash" not in user_item["details"]
        )

        staff_users = client.get("/search", params={"q": "Staff Search Member"}, headers=headers_staff).json()
        checks.check(
            "Staff cannot search team members",
            len(result_titles(staff_users, "user")) == 0
        )

        # Business B cannot see Business A's sales, inventory, or team members
        b_cross = client.get("/search", params={"q": "Search Buyer"}, headers=headers_b).json()
        checks.check(
            "Business B cannot see Business A's sales invoices",
            len(result_titles(b_cross, "sale")) == 0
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
