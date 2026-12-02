"""Stockify AI - Ask AI Assistant test suite (Issue 8).

Exercises POST /assistant/ask against the real FastAPI app and
stockify-ai database, verifying:
- Authentication is required (401).
- Answers reflect actual seeded sales, inventory, suppliers, POs, expiry,
  and wastage records (no fabricated numbers).
- Date ranges and period comparisons work accurately.
- Role-based access: Staff cannot see cost-basis valuations and only sees
  their own recorded sales.
- Business isolation: Business B never sees Business A's data.

Safety:
- Refuses to run against any database other than stockify-ai.
- Creates isolated test records and cleans them up in a finally block.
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
sales_collection = db["sales"]
suppliers_collection = db["suppliers"]
purchase_orders_collection = db["purchase_orders"]
wastage_collection = db["wastage"]
store_settings_collection = db["store_settings"]

created = {
    "users": [],
    "businesses": [],
    "products": [],
    "sales": [],
    "suppliers": [],
    "purchase_orders": [],
    "wastage": [],
}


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
    uid = str(res.inserted_id)
    created["users"].append(res.inserted_id)
    return uid


def login(client, email, password):
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, f"Login failed for {email}: {resp.text}"
    return resp.json()["access_token"]


def ask(client, token, question):
    return client.post(
        "/assistant/ask",
        json={"question": question},
        headers={"Authorization": f"Bearer {token}"},
    )


def run_tests():
    db_name = verify_effective_database()
    if db_name != REQUIRED_DATABASE:
        raise RuntimeError(f"Wrong DB: {db_name}")

    print(f"Running Ask AI Assistant test suite against {db_name}")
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

    now = datetime.utcnow()
    today_str = now.strftime("%Y-%m-%d %H:%M")
    last_week_str = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
    past_date = (now - timedelta(days=10)).strftime("%Y-%m-%d")
    near_date = (now + timedelta(days=5)).strftime("%Y-%m-%d")
    overdue_date = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    future_date = (now + timedelta(days=4)).strftime("%Y-%m-%d")

    biz_a = make_business("Assistant Test Store A")
    biz_b = make_business("Assistant Test Store B")

    admin_email = f"ai_admin_{int(now.timestamp())}@assistant-test.local"
    staff_email = f"ai_staff_{int(now.timestamp())}@assistant-test.local"
    b_admin_email = f"ai_b_admin_{int(now.timestamp())}@assistant-test.local"

    admin_id = make_user("AI Admin", admin_email, "Pass1234!", "Admin", biz_a)
    staff_id = make_user("AI Staff", staff_email, "Pass1234!", "Staff", biz_a)
    make_user("AI Admin B", b_admin_email, "Pass1234!", "Admin", biz_b)

    # Seed products for Business A
    products_a = [
        {
            "id": "AI-P1",
            "name": "Artisan Espresso Beans",
            "sku": "ESP-100",
            "category": "Beverages",
            "currentStock": 50,
            "minStockLevel": 10,
            "purchasePrice": 200,
            "sellingPrice": 400,
            "supplierName": "RoastMaster Co",
            "expiryDate": near_date,
            "businessId": biz_a,
        },
        {
            "id": "AI-P2",
            "name": "Organic Almond Milk",
            "sku": "ALM-200",
            "category": "Dairy",
            "currentStock": 4,
            "minStockLevel": 15,
            "purchasePrice": 80,
            "sellingPrice": 150,
            "supplierName": "GreenValley Farms",
            "expiryDate": past_date,
            "businessId": biz_a,
        },
        {
            "id": "AI-P3",
            "name": "Matcha Green Powder",
            "sku": "MAT-300",
            "category": "Beverages",
            "currentStock": 0,
            "minStockLevel": 8,
            "purchasePrice": 300,
            "sellingPrice": 550,
            "supplierName": "RoastMaster Co",
            "businessId": biz_a,
        },
    ]
    for p in products_a:
        res = products_collection.insert_one(p)
        created["products"].append(res.inserted_id)

    # Seed product for Business B
    res_pb = products_collection.insert_one({
        "id": "AI-PB1",
        "name": "Secret Rival Widget",
        "sku": "RIV-999",
        "category": "General",
        "currentStock": 99,
        "minStockLevel": 5,
        "purchasePrice": 10,
        "sellingPrice": 25,
        "businessId": biz_b,
    })
    created["products"].append(res_pb.inserted_id)

    # Suppliers for A
    for sup in [
        {"id": "AI-SUP1", "name": "RoastMaster Co", "contactPerson": "Rohan", "phone": "9876543210", "leadTime": 3, "businessId": biz_a},
        {"id": "AI-SUP2", "name": "GreenValley Farms", "contactPerson": "Meera", "phone": "9123456780", "leadTime": 5, "businessId": biz_a},
    ]:
        res = suppliers_collection.insert_one(sup)
        created["suppliers"].append(res.inserted_id)

    # Purchase Orders for A
    for po in [
        {"id": "AI-PO1", "poNumber": "PO-AI-101", "supplierName": "RoastMaster Co", "status": "Pending", "totalAmount": 6000, "expectedDelivery": overdue_date, "items": [{"productId": "AI-P3", "name": "Matcha Green Powder", "quantity": 20}], "businessId": biz_a},
        {"id": "AI-PO2", "poNumber": "PO-AI-102", "supplierName": "GreenValley Farms", "status": "Approved", "totalAmount": 2400, "expectedDelivery": future_date, "items": [{"productId": "AI-P2", "name": "Organic Almond Milk", "quantity": 30}], "businessId": biz_a},
    ]:
        res = purchase_orders_collection.insert_one(po)
        created["purchase_orders"].append(res.inserted_id)

    # Sales for A: Admin sold 10x Espresso today (4000), Staff sold 2x Almond Milk today (300), Admin sold 5x Espresso last week (2000)
    for sale in [
        {"id": "AI-S1", "invoiceNumber": "INV-AI-1", "date": today_str, "cashierId": admin_id, "cashier": "AI Admin", "total": 4000, "items": [{"productId": "AI-P1", "name": "Artisan Espresso Beans", "quantity": 10, "price": 400, "lineTotal": 4000}], "businessId": biz_a},
        {"id": "AI-S2", "invoiceNumber": "INV-AI-2", "date": today_str, "cashierId": staff_id, "cashier": "AI Staff", "total": 300, "items": [{"productId": "AI-P2", "name": "Organic Almond Milk", "quantity": 2, "price": 150, "lineTotal": 300}], "businessId": biz_a},
        {"id": "AI-S3", "invoiceNumber": "INV-AI-3", "date": last_week_str, "cashierId": admin_id, "cashier": "AI Admin", "total": 2000, "items": [{"productId": "AI-P1", "name": "Artisan Espresso Beans", "quantity": 5, "price": 400, "lineTotal": 2000}], "businessId": biz_a},
    ]:
        res = sales_collection.insert_one(sale)
        created["sales"].append(res.inserted_id)

    # Wastage for A
    res_w = wastage_collection.insert_one({
        "id": "AI-W1",
        "productId": "AI-P2",
        "productName": "Organic Almond Milk",
        "quantity": 3,
        "costLost": 240,
        "reason": "Expired batch",
        "date": today_str,
        "businessId": biz_a,
    })
    created["wastage"].append(res_w.inserted_id)

    try:
        # 1. Auth required
        unauth = client.post("/assistant/ask", json={"question": "What are my top-selling products?"})
        record(unauth.status_code == 401, "unauthenticated request is rejected (401)", unauth.status_code)

        admin_tok = login(client, admin_email, "Pass1234!")
        staff_tok = login(client, staff_email, "Pass1234!")
        b_tok = login(client, b_admin_email, "Pass1234!")

        # 2. Top selling
        r = ask(client, admin_tok, "What are my top-selling products?")
        record(r.status_code == 200 and "Artisan Espresso Beans" in r.json()["text"] and "15 units" in r.json()["text"], "top-selling products reports exact 15 units")

        # 3. Low stock & out of stock
        r = ask(client, admin_tok, "Which products are low in stock?")
        record(r.status_code == 200 and "Organic Almond Milk" in r.json()["text"], "low stock lists Organic Almond Milk")

        r = ask(client, admin_tok, "Which products are out of stock?")
        record(r.status_code == 200 and "Matcha Green Powder" in r.json()["text"], "out of stock lists Matcha Green Powder")

        # 4. Inventory value (Admin sees cost & retail; Staff does NOT see cost)
        r_admin_val = ask(client, admin_tok, "What is the total inventory value?")
        record(r_admin_val.status_code == 200 and "10,320.00" in r_admin_val.json()["text"], "Admin sees exact cost inventory value (₹10,320.00)", r_admin_val.json()["text"])

        r_staff_val = ask(client, staff_tok, "What is the total inventory value?")
        record(r_staff_val.status_code == 200 and "10,320.00" not in r_staff_val.json()["text"] and "Restricted" in r_staff_val.json()["text"], "Staff does not see cost-basis valuation")

        # 5. Sales today & Staff scoping
        r_sales_today = ask(client, admin_tok, "What were my sales today?")
        record(r_sales_today.status_code == 200 and "4,300.00" in r_sales_today.json()["text"], "Admin sees full today's sales (₹4,300.00)")

        r_staff_sales = ask(client, staff_tok, "What were my sales today?")
        record(r_staff_sales.status_code == 200 and "300.00" in r_staff_sales.json()["text"] and "4,300.00" not in r_staff_sales.json()["text"], "Staff sees only own POS sales (₹300.00)")

        # 6. Sales comparison
        r_cmp = ask(client, admin_tok, "Compare sales this week vs last week")
        record(r_cmp.status_code == 200 and "This Week" in r_cmp.json()["text"] and "Last Week" in r_cmp.json()["text"], "sales comparison returns both periods")

        # 7. Suppliers & product-specific supplier
        r_sup = ask(client, admin_tok, "Which suppliers do I have?")
        record(r_sup.status_code == 200 and "RoastMaster Co" in r_sup.json()["text"] and "GreenValley Farms" in r_sup.json()["text"], "suppliers list returns real vendors")

        r_sup_prod = ask(client, admin_tok, "Which suppliers supply Matcha Green Powder?")
        record(r_sup_prod.status_code == 200 and "RoastMaster Co" in r_sup_prod.json()["text"], "product-specific supplier lookup works")

        # 8. Pending & overdue POs & purchase value
        r_po_pend = ask(client, admin_tok, "Show pending purchase orders")
        record(r_po_pend.status_code == 200 and "PO-AI-101" in r_po_pend.json()["text"] and "PO-AI-102" in r_po_pend.json()["text"], "pending POs lists both open orders")

        r_po_over = ask(client, admin_tok, "Which purchase orders are overdue?")
        record(r_po_over.status_code == 200 and "PO-AI-101" in r_po_over.json()["text"] and "PO-AI-102" not in r_po_over.json()["text"], "overdue POs lists only PO-AI-101")

        r_po_val = ask(client, admin_tok, "What is my total purchase value?")
        record(r_po_val.status_code == 200 and "8,400.00" in r_po_val.json()["text"], "total purchase value sums to ₹8,400.00")

        # 9. Expiry & wastage
        r_exp = ask(client, admin_tok, "Which products are approaching expiry?")
        record(r_exp.status_code == 200 and "Artisan Espresso Beans" in r_exp.json()["text"], "expiry check finds near-expiry product")

        r_wst = ask(client, admin_tok, "What is the total wastage value?")
        record(r_wst.status_code == 200 and "240.00" in r_wst.json()["text"], "wastage summary reports ₹240.00 loss")

        # 10. Business overview
        r_ov = ask(client, admin_tok, "Give me a business performance summary")
        record(r_ov.status_code == 200 and "Assistant Test Store A" in r_ov.json()["text"] and "4,300.00" in r_ov.json()["text"], "business overview summarizes store metrics")

        # 11. Cross-business isolation
        r_b = ask(client, b_tok, "What are my top-selling products?")
        record(r_b.status_code == 200 and "Artisan Espresso Beans" not in r_b.json()["text"], "Business B cannot see Business A's sales")

        r_b_inv = ask(client, b_tok, "Which products are low in stock?")
        record(r_b_inv.status_code == 200 and "Organic Almond Milk" not in r_b_inv.json()["text"], "Business B cannot see Business A's inventory")

    finally:
        for col, key in [
            (users_collection, "users"),
            (businesses_collection, "businesses"),
            (products_collection, "products"),
            (sales_collection, "sales"),
            (suppliers_collection, "suppliers"),
            (purchase_orders_collection, "purchase_orders"),
            (wastage_collection, "wastage"),
        ]:
            if created[key]:
                col.delete_many({"_id": {"$in": created[key]}})
        store_settings_collection.delete_many({"_id": {"$in": [str(b) for b in created["businesses"]]}})

    print("=" * 64)
    print(f"Checks passed: {passed} | failed: {failed}")
    if failed:
        sys.exit(1)
    print("RESULT: ALL CHECKS PASSED")


if __name__ == "__main__":
    run_tests()
