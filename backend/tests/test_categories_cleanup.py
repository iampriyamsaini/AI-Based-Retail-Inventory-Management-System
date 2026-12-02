"""Stockify AI - Custom Category Cleanup test suite (Issue 10).

Exercises product deletion and category lifecycle against the real FastAPI app
and stockify-ai database:
- Deleting the only product in a custom category automatically removes it.
- Deleting one of multiple products in a custom category preserves it.
- Predefined/system categories are NEVER automatically deleted.
- Cross-business isolation: identical custom category names in another
  business remain untouched.
- Concurrent product deletions handle cleanup safely without errors.
- Historical sales records are preserved.
- Staff cannot delete products (403).
- Moving a product to a different category (PUT) cleans up the old custom
  category when it becomes unused.
- Shared category: moving one of two products preserves the category.
- CSV import (migrate) cleans up an orphaned custom category when a product's
  category is changed via import.
- Predefined categories are never removed by PUT or CSV import.
- Cross-business isolation is preserved during PUT and CSV import.

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated test records and cleans them up in a finally block.
"""

import sys
from concurrent.futures import ThreadPoolExecutor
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
categories_collection = db["categories"]
products_collection = db["products"]
sales_collection = db["sales"]
store_settings_collection = db["store_settings"]

created = {"users": [], "businesses": []}


def check(condition, label, detail=""):
    if condition:
        print(f"  PASS  {label}")
        return True
    print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))
    return False


def make_business(name):
    res = businesses_collection.insert_one({
        "businessName": name,
        "status": "active",
        "createdAt": datetime.utcnow(),
    })
    bid = str(res.inserted_id)
    created["businesses"].append(res.inserted_id)
    store_settings_collection.update_one(
        {"_id": bid},
        {"$set": {"name": name, "currency": "₹", "taxRate": 5}},
        upsert=True,
    )
    return bid


def make_user(full_name, email, password, role, business_id):
    res = users_collection.insert_one({
        "fullName": full_name,
        "email": email,
        "passwordHash": hash_password(password),
        "role": role,
        "businessId": business_id,
        "isActive": True,
        "emailVerified": True,
        "tokenVersion": 0,
        "createdAt": datetime.utcnow(),
    })
    created["users"].append(res.inserted_id)
    return str(res.inserted_id)


def login(client, email, password):
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, f"Login failed for {email}: {resp.text}"
    return resp.json()["access_token"]


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def run_tests():
    db_name = verify_effective_database()
    if db_name != REQUIRED_DATABASE:
        raise RuntimeError(f"Wrong DB: {db_name}")

    print(f"Running Category Cleanup test suite against {db_name}")
    print("=" * 64)

    passed = 0
    failed = 0

    def record(cond, label, detail=""):
        nonlocal passed, failed
        if check(cond, label, detail):
            passed += 1
        else:
            failed += 1

    client = TestClient(app)
    ts = int(datetime.utcnow().timestamp())

    biz_a = make_business("Category Cleanup Biz A")
    biz_b = make_business("Category Cleanup Biz B")

    admin_a_email = f"cat_admin_a_{ts}@cat-test.local"
    staff_a_email = f"cat_staff_a_{ts}@cat-test.local"
    admin_b_email = f"cat_admin_b_{ts}@cat-test.local"

    make_user("Cat Admin A", admin_a_email, "Pass1234!", "Admin", biz_a)
    make_user("Cat Staff A", staff_a_email, "Pass1234!", "Staff", biz_a)
    make_user("Cat Admin B", admin_b_email, "Pass1234!", "Admin", biz_b)

    try:
        tok_a = login(client, admin_a_email, "Pass1234!")
        tok_staff = login(client, staff_a_email, "Pass1234!")
        tok_b = login(client, admin_b_email, "Pass1234!")

        # Provision default categories for both
        cats_a = client.get("/categories/", headers=headers(tok_a))
        cats_b = client.get("/categories/", headers=headers(tok_b))
        record(cats_a.status_code == 200 and len(cats_a.json()) >= 6, "default categories provisioned for Business A")
        record(cats_b.status_code == 200 and len(cats_b.json()) >= 6, "default categories provisioned for Business B")

        # 1. Create custom category "testing" in A & B, plus "seasonal" in A
        r1 = client.post("/categories/", json={"name": "testing"}, headers=headers(tok_a))
        r2 = client.post("/categories/", json={"name": "testing"}, headers=headers(tok_b))
        r3 = client.post("/categories/", json={"name": "seasonal"}, headers=headers(tok_a))
        r4 = client.post("/categories/", json={"name": "concurrent-cat"}, headers=headers(tok_a))
        record(all(r.status_code == 201 for r in (r1, r2, r3, r4)), "custom categories created")

        # Create products
        def create_prod(tok, pid, name, sku, cat):
            return client.post(
                "/products/",
                json={
                    "id": pid,
                    "name": name,
                    "sku": sku,
                    "category": cat,
                    "currentStock": 10,
                    "minStockLevel": 2,
                    "purchasePrice": 10,
                    "sellingPrice": 20,
                },
                headers=headers(tok),
            )

        p_test_a = create_prod(tok_a, f"CAT-P1-{ts}", "test-product", f"SKU-T1-{ts}", "testing")
        p_test_b = create_prod(tok_b, f"CAT-PB-{ts}", "b-test-product", f"SKU-TB-{ts}", "testing")
        p_seas_1 = create_prod(tok_a, f"CAT-S1-{ts}", "seasonal-1", f"SKU-S1-{ts}", "seasonal")
        p_seas_2 = create_prod(tok_a, f"CAT-S2-{ts}", "seasonal-2", f"SKU-S2-{ts}", "seasonal")
        p_def = create_prod(tok_a, f"CAT-D1-{ts}", "default-cat-prod", f"SKU-D1-{ts}", "Dairy & Beverages")
        p_conc_1 = create_prod(tok_a, f"CAT-C1-{ts}", "conc-1", f"SKU-C1-{ts}", "concurrent-cat")
        p_conc_2 = create_prod(tok_a, f"CAT-C2-{ts}", "conc-2", f"SKU-C2-{ts}", "concurrent-cat")
        record(all(r.status_code in (200, 201) for r in (p_test_a, p_test_b, p_seas_1, p_seas_2, p_def, p_conc_1, p_conc_2)), "test products created")

        id_test_a = p_test_a.json()["id"]
        id_seas_1 = p_seas_1.json()["id"]
        id_seas_2 = p_seas_2.json()["id"]
        id_def = p_def.json()["id"]
        id_conc_1 = p_conc_1.json()["id"]
        id_conc_2 = p_conc_2.json()["id"]

        # Insert historical sale referencing test-product
        sales_collection.insert_one({
            "id": f"CAT-SALE-{ts}",
            "invoiceNumber": f"INV-CAT-{ts}",
            "date": datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
            "total": 20,
            "items": [{"productId": id_test_a, "name": "test-product", "quantity": 1, "price": 20}],
            "businessId": biz_a,
        })

        # 2. Staff cannot delete product
        staff_del = client.delete(f"/products/{id_test_a}", headers=headers(tok_staff))
        record(staff_del.status_code == 403, "Staff cannot delete products (403)")

        # 3. Delete only product in "testing" for A -> removes "testing" in A, preserves "testing" in B
        del_test_a = client.delete(f"/products/{id_test_a}", headers=headers(tok_a))
        record(del_test_a.status_code == 200 and del_test_a.json().get("removedCategory") == "testing", "deleting only product in 'testing' removes category")

        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        names_b = [c["name"] for c in client.get("/categories/", headers=headers(tok_b)).json()]
        record("testing" not in names_a, "'testing' no longer in Business A categories")
        record("testing" in names_b, "'testing' preserved in Business B categories (cross-business isolation)")

        # Historical sale still intact
        sale_still = sales_collection.find_one({"id": f"CAT-SALE-{ts}", "businessId": biz_a})
        record(sale_still is not None, "historical sale preserved after category cleanup")

        # 4. Delete 1 of 2 products in "seasonal" -> preserved; delete 2nd -> removed
        del_s1 = client.delete(f"/products/{id_seas_1}", headers=headers(tok_a))
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(del_s1.status_code == 200 and del_s1.json().get("removedCategory") is None and "seasonal" in names_a, "deleting 1 of 2 products preserves 'seasonal'")

        del_s2 = client.delete(f"/products/{id_seas_2}", headers=headers(tok_a))
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(del_s2.status_code == 200 and del_s2.json().get("removedCategory") == "seasonal" and "seasonal" not in names_a, "deleting last product removes 'seasonal'")

        # 5. Delete only product in predefined "Dairy & Beverages" -> NEVER removed
        del_def = client.delete(f"/products/{id_def}", headers=headers(tok_a))
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(del_def.status_code == 200 and del_def.json().get("removedCategory") is None and "Dairy & Beverages" in names_a, "predefined 'Dairy & Beverages' is NEVER auto-deleted")

        # 6. Concurrent deletion of both products in "concurrent-cat"
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(client.delete, f"/products/{id_conc_1}", headers=headers(tok_a))
            f2 = pool.submit(client.delete, f"/products/{id_conc_2}", headers=headers(tok_a))
            res1, res2 = f1.result(), f2.result()

        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(res1.status_code == 200 and res2.status_code == 200 and "concurrent-cat" not in names_a, "concurrent product deletions safely remove 'concurrent-cat'")

        # ----------------------------------------------------------------
        # 7. Category cleanup via PUT (product update / category movement)
        # ----------------------------------------------------------------
        # Create a custom category "move-src" and two products inside it.
        client.post("/categories/", json={"name": "move-src"}, headers=headers(tok_a))
        client.post("/categories/", json={"name": "move-shared"}, headers=headers(tok_a))

        p_move_only = client.post(
            "/products/",
            json={"name": "MoveOnly", "sku": f"SKU-MO-{ts}", "category": "move-src",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_move_shared_1 = client.post(
            "/products/",
            json={"name": "MoveShared1", "sku": f"SKU-MS1-{ts}", "category": "move-shared",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_move_shared_2 = client.post(
            "/products/",
            json={"name": "MoveShared2", "sku": f"SKU-MS2-{ts}", "category": "move-shared",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        # Also create a product in "Dairy & Beverages" (predefined) for PUT test
        p_move_def = client.post(
            "/products/",
            json={"name": "MoveDef", "sku": f"SKU-MD-{ts}", "category": "Dairy & Beverages",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        record(
            all(r.status_code in (200, 201) for r in (p_move_only, p_move_shared_1, p_move_shared_2, p_move_def)),
            "PUT-test products created"
        )

        id_move_only   = p_move_only.json()["id"]
        id_move_sh1    = p_move_shared_1.json()["id"]
        id_move_sh2    = p_move_shared_2.json()["id"]
        id_move_def    = p_move_def.json()["id"]

        # 7a. Move the only product in "move-src" to another category ->
        #     "move-src" should be cleaned up.
        put_7a = client.put(
            f"/products/{id_move_only}",
            json={"category": "Groceries & Staples"},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            put_7a.status_code == 200 and "move-src" not in names_a,
            "PUT: moving only product out of custom category removes it"
        )

        # 7b. Move ONE of the two products in "move-shared" ->
        #     "move-shared" must be preserved (the other product still uses it).
        put_7b = client.put(
            f"/products/{id_move_sh1}",
            json={"category": "Groceries & Staples"},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            put_7b.status_code == 200 and "move-shared" in names_a,
            "PUT: moving one of two products preserves shared category"
        )

        # 7c. Move the last product in "move-shared" -> now it should be cleaned.
        put_7c = client.put(
            f"/products/{id_move_sh2}",
            json={"category": "Groceries & Staples"},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            put_7c.status_code == 200 and "move-shared" not in names_a,
            "PUT: moving last product out of shared category removes it"
        )

        # 7d. Move a product OUT OF a predefined category ->
        #     predefined category must NEVER be removed.
        put_7d = client.put(
            f"/products/{id_move_def}",
            json={"category": "Groceries & Staples"},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            put_7d.status_code == 200 and "Dairy & Beverages" in names_a,
            "PUT: moving product out of predefined category never removes it"
        )

        # 7e. Cross-business isolation: Business B creates the same category name
        #     and a product. When Business A's PUT triggers cleanup in its own
        #     scope, Business B's category must remain untouched.
        client.post("/categories/", json={"name": "cross-put-cat"}, headers=headers(tok_a))
        client.post("/categories/", json={"name": "cross-put-cat"}, headers=headers(tok_b))
        p_cross_a = client.post(
            "/products/",
            json={"name": "CrossA", "sku": f"SKU-CPA-{ts}", "category": "cross-put-cat",
                  "sellingPrice": 5, "currentStock": 1, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_cross_b = client.post(
            "/products/",
            json={"name": "CrossB", "sku": f"SKU-CPB-{ts}", "category": "cross-put-cat",
                  "sellingPrice": 5, "currentStock": 1, "minStockLevel": 1},
            headers=headers(tok_b),
        )
        id_cross_a = p_cross_a.json()["id"]

        client.put(
            f"/products/{id_cross_a}",
            json={"category": "Groceries & Staples"},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        names_b = [c["name"] for c in client.get("/categories/", headers=headers(tok_b)).json()]
        record(
            "cross-put-cat" not in names_a and "cross-put-cat" in names_b,
            "PUT: cross-business isolation preserved — B's category untouched"
        )

        # ----------------------------------------------------------------
        # 8. Category cleanup via CSV import (POST /products/migrate)
        # ----------------------------------------------------------------
        # Create category "csv-old" with one product, then migrate it to
        # another category to simulate a CSV import that changes the category.
        client.post("/categories/", json={"name": "csv-old"}, headers=headers(tok_a))
        client.post("/categories/", json={"name": "csv-shared-import"}, headers=headers(tok_a))

        p_csv_only = client.post(
            "/products/",
            json={"name": "CsvOnly", "sku": f"SKU-CO-{ts}", "category": "csv-old",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_csv_sh1 = client.post(
            "/products/",
            json={"name": "CsvShared1", "sku": f"SKU-CSH1-{ts}", "category": "csv-shared-import",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_csv_sh2 = client.post(
            "/products/",
            json={"name": "CsvShared2", "sku": f"SKU-CSH2-{ts}", "category": "csv-shared-import",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        p_csv_def = client.post(
            "/products/",
            json={"name": "CsvDef", "sku": f"SKU-CD-{ts}", "category": "Snacks & Packaged Food",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        record(
            all(r.status_code in (200, 201) for r in (p_csv_only, p_csv_sh1, p_csv_sh2, p_csv_def)),
            "CSV-import test products created"
        )

        id_csv_only = p_csv_only.json()["id"]
        id_csv_sh1  = p_csv_sh1.json()["id"]
        id_csv_sh2  = p_csv_sh2.json()["id"]
        id_csv_def  = p_csv_def.json()["id"]

        # 8a. Import a single product whose category changes from "csv-old"
        #     to another -> "csv-old" should be removed.
        mig_8a = client.post(
            "/products/migrate",
            json=[{"id": id_csv_only, "name": "CsvOnly", "sku": f"SKU-CO-{ts}",
                   "category": "Groceries & Staples", "sellingPrice": 10,
                   "currentStock": 5, "minStockLevel": 1}],
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            mig_8a.status_code == 200 and "csv-old" not in names_a,
            "CSV import: changing only product's category removes orphaned custom category"
        )

        # 8b. Import one of the shared-import products to a new category ->
        #     "csv-shared-import" must be preserved.
        mig_8b = client.post(
            "/products/migrate",
            json=[{"id": id_csv_sh1, "name": "CsvShared1", "sku": f"SKU-CSH1-{ts}",
                   "category": "Groceries & Staples", "sellingPrice": 10,
                   "currentStock": 5, "minStockLevel": 1}],
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            mig_8b.status_code == 200 and "csv-shared-import" in names_a,
            "CSV import: moving one of two shared products preserves category"
        )

        # 8c. Import the last shared product to new category ->
        #     "csv-shared-import" should now be removed.
        mig_8c = client.post(
            "/products/migrate",
            json=[{"id": id_csv_sh2, "name": "CsvShared2", "sku": f"SKU-CSH2-{ts}",
                   "category": "Groceries & Staples", "sellingPrice": 10,
                   "currentStock": 5, "minStockLevel": 1}],
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            mig_8c.status_code == 200 and "csv-shared-import" not in names_a,
            "CSV import: moving last shared product removes category"
        )

        # 8d. Import a product out of a predefined category ->
        #     predefined category must NEVER be removed.
        mig_8d = client.post(
            "/products/migrate",
            json=[{"id": id_csv_def, "name": "CsvDef", "sku": f"SKU-CD-{ts}",
                   "category": "Groceries & Staples", "sellingPrice": 10,
                   "currentStock": 5, "minStockLevel": 1}],
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            mig_8d.status_code == 200 and "Snacks & Packaged Food" in names_a,
            "CSV import: predefined category never removed"
        )

        # ----------------------------------------------------------------
        # 9. Auto-registration & deduplication of imported/created categories
        # ----------------------------------------------------------------
        # Creating a product with a brand-new category registers it cleanly
        p_auto = client.post(
            "/products/",
            json={"name": "AutoCatProd", "sku": f"SKU-AC-{ts}", "category": "  Organic   Spices ",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        record(
            p_auto.status_code in (200, 201)
            and p_auto.json().get("category") == "Organic Spices"
            and "Organic Spices" in names_a,
            "creating product auto-registers trimmed category in GET /categories/"
        )

        # Case-insensitive duplicate category on another product does not create a duplicate
        p_auto_dup = client.post(
            "/products/",
            json={"name": "AutoCatDup", "sku": f"SKU-ACD-{ts}", "category": "organic spices",
                  "sellingPrice": 10, "currentStock": 5, "minStockLevel": 1},
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        spices_count = sum(1 for n in names_a if n.lower() == "organic spices")
        record(
            p_auto_dup.status_code in (200, 201)
            and p_auto_dup.json().get("category") == "Organic Spices"
            and spices_count == 1,
            "case-insensitive duplicate category reuses canonical name without duplicates"
        )

        # CSV migrate with a new category registers it in GET /categories/
        mig_new_cat = client.post(
            "/products/migrate",
            json=[{"id": f"CSV-NEWCAT-{ts}", "name": "CsvNewCatItem", "sku": f"SKU-CNC-{ts}",
                   "category": "Imported Bakery", "sellingPrice": 15,
                   "currentStock": 8, "minStockLevel": 2}],
            headers=headers(tok_a),
        )
        names_a = [c["name"] for c in client.get("/categories/", headers=headers(tok_a)).json()]
        names_b = [c["name"] for c in client.get("/categories/", headers=headers(tok_b)).json()]
        record(
            mig_new_cat.status_code == 200
            and "Imported Bakery" in names_a
            and "Imported Bakery" not in names_b,
            "CSV import registers new category for Business A only (isolated from B)"
        )

        # ----------------------------------------------------------------
        # 10. Restore missing categories from EXISTING products (backfill)
        # ----------------------------------------------------------------
        # Simulate legacy / imported products whose category value was never
        # registered in the shared category list (inserted directly, bypassing
        # the API path that auto-registers categories).
        def insert_legacy(biz, pid, sku, name, category):
            products_collection.insert_one({
                "id": pid,
                "name": name,
                "sku": sku,
                "category": category,
                "currentStock": 5,
                "minStockLevel": 1,
                "purchasePrice": 10,
                "sellingPrice": 20,
                "businessId": biz,
                "createdAt": datetime.utcnow().isoformat(),
            })

        insert_legacy(biz_a, f"LEGACY-1-{ts}", f"SKU-L1-{ts}", "Legacy Product 1", "Legacy Imported Cat")
        # Whitespace-padded variant of a brand-new category name (must be trimmed).
        insert_legacy(biz_a, f"LEGACY-2-{ts}", f"SKU-L2-{ts}", "Legacy Product 2", "  Wholesale   Snacks  ")
        # Cross-business product: Business B has the same category spelling.
        insert_legacy(biz_b, f"LEGACY-B-{ts}", f"SKU-LB-{ts}", "Legacy B Product", "Legacy Imported Cat")

        # Precondition: prove these categories are genuinely missing right now.
        missing_before = categories_collection.find_one({
            "businessId": biz_a,
            "name": {"$regex": "^Legacy Imported Cat$", "$options": "i"},
        })
        record(missing_before is None, "precondition: 'Legacy Imported Cat' is missing from storage before restore")

        # A manually created category that a legacy product references with
        # different casing - the existing record (and its spelling) must win.
        client.post("/categories/", json={"name": "Bulk Groceries"}, headers=headers(tok_a))
        insert_legacy(biz_a, f"LEGACY-3-{ts}", f"SKU-L3-{ts}", "Legacy Product 3", "bulk groceries")

        # Trigger the self-healing restore via the normal categories endpoint.
        restored_a = client.get("/categories/", headers=headers(tok_a)).json()
        names_a = [c["name"] for c in restored_a]

        # 10a. Missing categories from existing products are restored.
        record("Legacy Imported Cat" in names_a, "restore: missing product category restored")
        # 10b. Original spelling is preserved (no case/whitespace mangling).
        record(
            names_a.count("Legacy Imported Cat") == 1,
            "restore: original spelling preserved exactly once",
            f"names_a={names_a}",
        )
        # 10c. Whitespace around an imported category value is trimmed.
        record(
            "Wholesale Snacks" in names_a
            and not any(n == "  Wholesale   Snacks  " for n in names_a),
            "restore: whitespace-padded category is trimmed",
        )
        # 10d. Case-insensitive duplicate reuses the existing record's spelling.
        bulk = [n for n in names_a if n.lower() == "bulk groceries"]
        record(
            bulk == ["Bulk Groceries"],
            "restore: case-variant reuses existing category without duplicate",
            f"bulk={bulk}",
        )
        # 10e. No duplicates anywhere (case-insensitive).
        lowered = [n.strip().lower() for n in names_a]
        record(len(lowered) == len(set(lowered)), "restore: no duplicate categories after restore")

        # 10f. Cross-business isolation: A's restore never leaks into B (and vice versa).
        names_b = [c["name"] for c in client.get("/categories/", headers=headers(tok_b)).json()]
        record(
            "Legacy Imported Cat" in names_b and "Wholesale Snacks" not in names_b,
            "restore: cross-business isolation preserved (B restores only its own)",
        )

        # 10g. Product records are untouched by the restore.
        legacy_doc = products_collection.find_one({"id": f"LEGACY-2-{ts}", "businessId": biz_a})
        record(
            legacy_doc is not None
            and legacy_doc.get("category") == "  Wholesale   Snacks  "
            and legacy_doc.get("sellingPrice") == 20,
            "restore: existing product records are not modified",
        )

        # 10h. Idempotent: a second call changes nothing.
        second_a = client.get("/categories/", headers=headers(tok_a)).json()
        record(
            len(second_a) == len(restored_a)
            and sorted(c["name"] for c in second_a) == sorted(names_a),
            "restore: operation is idempotent (no change on re-run)",
        )

    finally:
        biz_ids = [str(b) for b in created["businesses"]]
        if created["users"]:
            users_collection.delete_many({"_id": {"$in": created["users"]}})
        if created["businesses"]:
            businesses_collection.delete_many({"_id": {"$in": created["businesses"]}})
        if biz_ids:
            categories_collection.delete_many({"businessId": {"$in": biz_ids}})
            products_collection.delete_many({"businessId": {"$in": biz_ids}})
            sales_collection.delete_many({"businessId": {"$in": biz_ids}})
            store_settings_collection.delete_many({"_id": {"$in": biz_ids}})

    print("=" * 64)
    print(f"Checks passed: {passed} | failed: {failed}")
    if failed:
        sys.exit(1)
    print("RESULT: ALL CHECKS PASSED")


if __name__ == "__main__":
    run_tests()
