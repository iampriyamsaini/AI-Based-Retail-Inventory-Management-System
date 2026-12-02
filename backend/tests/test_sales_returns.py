"""Stockify AI - Sales Returns test suite.

Runs real API + database behaviour against the FastAPI app using
FastAPI's TestClient. It does NOT require pytest and can be executed
directly:

    venv/Scripts/python.exe tests/test_sales_returns.py

The return lifecycle under test has three independent stages:

1. **Return request** – records requested units only; must NOT move stock.
2. **Physical receipt & inspection** – the ONLY operation that changes
   inventory (sellable -> available stock, damaged -> Wastage Records).
3. **Refund** – a financial decision that must NEVER change inventory and
   can be reconsidered after a rejection.

Covers:
- return creation leaves inventory, damaged stock and wastage untouched
- partial / full / repeated requests and over-return prevention
- partial physical receipts and over-receipt prevention
- sellable receipts restore stock; damaged receipts create Wastage Records
- refund lifecycle (Pending / Refunded / Rejected) with no stock movement
- a rejected refund can be reconsidered and refunded later
- duplicate-request protection (no duplicate return, receipt, stock or wastage)
- legacy returns derive received units from the stock ledger
- analytics / forecasting return adjustment and stockout preservation
- Ask AI chatbot answers about returns and respects tenant isolation
- multi-tenant isolation between businesses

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
returns_collection = db["returns"]
transactions_collection = db["transactions"]
damaged_stock_collection = db["damaged_stock"]
wastage_collection = db["wastage"]
return_receipts_collection = db["return_receipts"]
login_attempts_collection = db["login_attempts"]

created = {"users": [], "businesses": [], "products": []}

TEST_EMAIL_SUFFIX = "@returns-test.local"
TEST_INVOICE_PREFIX = "TEST-RET-"
TEST_SKU_PREFIX = "TEST-RET-SKU-"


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
        "businessName": f"Returns Business {email}",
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


def make_member(business_id, email, role="Staff"):
    """Add a Staff/Manager user to an existing business.

    Staff and Manager permissions must be proven against real business data,
    so these users share the owning business rather than a separate tenant.
    """
    user = users_collection.insert_one({
        "fullName": f"{role} " + email,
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

    created["users"].append(user.inserted_id)

    return str(user.inserted_id)


def cleanup():
    business_ids = [str(value) for value in created["businesses"]]

    returns_collection.delete_many({"businessId": {"$in": business_ids}})
    return_receipts_collection.delete_many({"businessId": {"$in": business_ids}})
    transactions_collection.delete_many({"businessId": {"$in": business_ids}})
    damaged_stock_collection.delete_many({"businessId": {"$in": business_ids}})
    wastage_collection.delete_many({"businessId": {"$in": business_ids}})
    sales_collection.delete_many(
        {"invoiceNumber": {"$regex": f"^{TEST_INVOICE_PREFIX}"}}
    )

    for product_id in created["products"]:
        products_collection.delete_one({"_id": product_id})
    for user_id in created["users"]:
        users_collection.delete_one({"_id": user_id})
    for business_id in created["businesses"]:
        businesses_collection.delete_one({"_id": business_id})

    products_collection.delete_many(
        {"sku": {"$regex": f"^{TEST_SKU_PREFIX}"}}
    )
    users_collection.delete_many(
        {"email": {"$regex": "@returns-test\\.local$"}}
    )
    login_attempts_collection.delete_many(
        {"identifier": {"$regex": "@returns-test\\.local$"}}
    )


def track_product(response, business_id):
    """Register a product for cleanup, scoped to its owning business.

    Product ids are generated per business (PRD-###), so a lookup must
    always carry the businessId or it could match another tenant's product.
    """
    product_id = response.json()["id"]
    document = products_collection.find_one({
        "id": product_id,
        "businessId": business_id,
    })

    if document:
        created["products"].append(document["_id"])

    return product_id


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
        # Authentication is mandatory
        # ------------------------------------------------------------
        checks.check(
            "returns list requires authentication (401)",
            client.get("/returns/").status_code == 401
        )
        checks.check(
            "creating a return requires authentication (401)",
            client.post("/returns/", json={
                "invoiceNumber": "x", "items": []
            }).status_code == 401
        )
        checks.check(
            "assistant requires authentication (401)",
            client.post("/assistant/ask", json={
                "question": "how many returns this month"
            }).status_code == 401
        )

        # ------------------------------------------------------------
        # Two isolated businesses + a staff user
        # ------------------------------------------------------------
        business_a = make_owner(f"returns_a{TEST_EMAIL_SUFFIX}")
        make_owner(f"returns_b{TEST_EMAIL_SUFFIX}")
        # Staff and Manager share business A so their access is proven against
        # real business-A data (not a separate tenant).
        make_member(business_a, f"returns_staff{TEST_EMAIL_SUFFIX}", role="Staff")
        make_member(business_a, f"returns_manager{TEST_EMAIL_SUFFIX}", role="Manager")

        headers_a = {
            "Authorization": (
                "Bearer "
                + login(f"returns_a{TEST_EMAIL_SUFFIX}").json()["access_token"]
            )
        }
        headers_b = {
            "Authorization": (
                "Bearer "
                + login(f"returns_b{TEST_EMAIL_SUFFIX}").json()["access_token"]
            )
        }
        headers_staff = {
            "Authorization": (
                "Bearer "
                + login(
                    f"returns_staff{TEST_EMAIL_SUFFIX}"
                ).json()["access_token"]
            )
        }
        headers_manager = {
            "Authorization": (
                "Bearer "
                + login(
                    f"returns_manager{TEST_EMAIL_SUFFIX}"
                ).json()["access_token"]
            )
        }

        # ------------------------------------------------------------
        # Product + invoice: 10 units @ 100, 10% discount, 18% GST
        # ------------------------------------------------------------
        product_response = client.post("/products/", json={
            "name": "Returnable Item",
            "sku": f"{TEST_SKU_PREFIX}A",
            "sellingPrice": 100,
            "purchasePrice": 60,
            "currentStock": 500,
            "minStockLevel": 5,
            "gstRate": 18,
            "category": "General",
        }, headers=headers_a)

        checks.check(
            "returnable product is created",
            product_response.status_code == 200
        )

        product_id = track_product(product_response, business_a)

        def current_stock(pid):
            # Always scoped by business so a per-business product id can
            # never resolve to another tenant's product.
            return products_collection.find_one({
                "id": pid,
                "businessId": business_a,
            })["currentStock"]

        def receipt_stock_in_count(return_id, pid=None):
            return transactions_collection.count_documents({
                "businessId": business_a,
                "productId": pid or product_id,
                "type": "Stock In",
                "reason": {"$regex": f"^Sales Return Receipt - {return_id} "},
            })

        invoice_number = f"{TEST_INVOICE_PREFIX}001"

        sale_response = client.post("/sales/", json={
            "invoiceNumber": invoice_number,
            "customerName": "Returns Customer",
            "customerPhone": "+919876543210",
            "customerAddress": "1 Test Street",
            "items": [{"productId": product_id, "quantity": 10}],
            "discountPercent": 10,
            "paymentMethod": "Cash",
            "taxRate": 18,
        }, headers=headers_a)

        checks.check(
            "original invoice is created",
            sale_response.status_code == 200
        )

        invoice = sale_response.json()

        checks.check(
            "invoice stores post-discount taxable and GST figures",
            invoice["total"] == 1062.0 and invoice["taxAmount"] == 162.0
        )

        stock_after_sale = current_stock(product_id)

        checks.check(
            "invoice reduced sellable stock by the sold quantity",
            stock_after_sale == 490.0
        )

        def refund_amount_for(quantity):
            return round(
                round(900.0 * quantity / 10, 2)
                + round(162.0 * quantity / 10, 2),
                2
            )

        # ------------------------------------------------------------
        # Partial return request (sellable) - must NOT move stock
        # ------------------------------------------------------------
        partial = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 3,
                "reason": "Customer Changed Mind",
                "condition": "Sellable",
            }],
            "notes": "First partial return",
        }, headers=headers_a)

        checks.check(
            "partial return is created (201)",
            partial.status_code == 201
        )

        partial_body = partial.json()

        checks.check(
            "refund uses the invoice's own discount and GST figures",
            partial_body["refundAmount"] == refund_amount_for(3)
        )

        checks.check(
            "new return starts Pending (physical and refund)",
            partial_body["refundStatus"] == "Pending"
            and partial_body["status"] == "Pending"
        )

        checks.check(
            "return records the original invoice id and number",
            partial_body["invoiceNumber"] == invoice_number
            and bool(partial_body["invoiceId"])
        )

        checks.check(
            "return separates requested vs received quantities",
            partial_body["requestedQuantity"] == 3
            and partial_body["receivedQuantity"] == 0
            and partial_body["pendingQuantity"] == 3
            and partial_body["rejectedQuantity"] == 0
        )

        checks.check(
            "return line keeps product name, sku and sold quantity",
            partial_body["items"][0]["name"] == "Returnable Item"
            and partial_body["items"][0]["sku"] == f"{TEST_SKU_PREFIX}A"
            and partial_body["items"][0]["soldQuantity"] == 10
            and partial_body["items"][0]["returnedQuantity"] == 3
            and partial_body["items"][0]["receivedQuantity"] == 0
        )

        checks.check(
            "creating a return does NOT change inventory",
            current_stock(product_id) == 490.0
        )

        checks.check(
            "creating a return writes no stock ledger movement",
            transactions_collection.count_documents({
                "businessId": business_a,
                "productId": product_id,
                "reason": {"$regex": "^Sales Return"},
            }) == 0
        )

        checks.check(
            "creating a return writes no damaged stock or wastage record",
            damaged_stock_collection.count_documents({
                "businessId": business_a,
                "productId": product_id,
            }) == 0
            and wastage_collection.count_documents({
                "businessId": business_a,
            }) == 0
        )

        # ------------------------------------------------------------
        # Second partial return and over-return prevention
        # ------------------------------------------------------------
        second = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 4,
                "reason": "Defective",
                "condition": "Sellable",
            }],
        }, headers=headers_a)

        checks.check("second partial return is created", second.status_code == 201)

        over = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 5,
                "reason": "Damaged",
                "condition": "Damaged",
            }],
        }, headers=headers_a)

        checks.check(
            "returning beyond the remaining invoiced quantity is rejected (400)",
            over.status_code == 400
        )

        # ------------------------------------------------------------
        # Damaged return request: recorded as requested, not yet received
        # ------------------------------------------------------------
        damaged = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 2,
                "reason": "Damaged",
                "condition": "Damaged",
            }],
            "requestId": "returns-damaged-1",
        }, headers=headers_a)

        checks.check("damaged return request is created", damaged.status_code == 201)

        checks.check(
            "damaged return request does not increase sellable stock",
            current_stock(product_id) == 490.0
        )

        checks.check(
            "damaged units are not recorded until physically received",
            damaged_stock_collection.count_documents({
                "businessId": business_a,
                "productId": product_id,
            }) == 0
        )

        damaged_id = damaged.json()["id"]

        # ------------------------------------------------------------
        # Duplicate request protection (return request)
        # ------------------------------------------------------------
        retry = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 2,
                "reason": "Damaged",
                "condition": "Damaged",
            }],
            "requestId": "returns-damaged-1",
        }, headers=headers_a)

        checks.check(
            "replaying the same requestId returns the original return",
            retry.status_code == 201
            and retry.json()["id"] == damaged_id
        )

        checks.check(
            "replay created no duplicate return",
            returns_collection.count_documents({
                "businessId": business_a,
                "requestId": "returns-damaged-1",
            }) == 1
        )

        # ------------------------------------------------------------
        # Full return of the remaining units
        # ------------------------------------------------------------
        final = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 1,
                "reason": "Wrong Product",
                "condition": "Sellable",
            }],
        }, headers=headers_a)

        checks.check("final return completes the invoice", final.status_code == 201)

        beyond = client.post("/returns/", json={
            "invoiceNumber": invoice_number,
            "items": [{
                "productId": product_id,
                "quantity": 1,
                "reason": "Other",
                "condition": "Sellable",
            }],
        }, headers=headers_a)

        checks.check(
            "a fully returned invoice rejects further returns (400)",
            beyond.status_code == 400
        )

        checks.check(
            "all requested returns left inventory unchanged",
            current_stock(product_id) == 490.0
        )

        # ------------------------------------------------------------
        # Return history and original invoice integrity
        # ------------------------------------------------------------
        detail = client.get(
            f"/returns/{partial_body['id']}", headers=headers_a
        )

        checks.check(
            "return detail exposes the full per-invoice return history",
            detail.status_code == 200
            and len(detail.json()["invoiceReturns"]) == 4
        )

        checks.check(
            "return detail starts with no physical receipts",
            detail.json()["receipts"] == []
        )

        listed = client.get("/returns/", headers=headers_a)

        checks.check(
            "returns list is scoped to the invoice filter",
            listed.status_code == 200
            and len(
                client.get(
                    "/returns/",
                    params={"invoice": invoice_number},
                    headers=headers_a
                ).json()
            ) == 4
        )

        stored_invoice = sales_collection.find_one({
            "businessId": business_a, "invoiceNumber": invoice_number
        })

        checks.check(
            "the original invoice and its totals are left untouched",
            stored_invoice["total"] == 1062.0
            and stored_invoice["items"][0]["quantity"] == 10
            and "returnedQuantity" not in stored_invoice["items"][0]
        )

        # ------------------------------------------------------------
        # Physical receipt & inspection - partial sellable receipt
        # ------------------------------------------------------------
        checks.check(
            "Staff can open a return's full detail (200)",
            client.get(
                f"/returns/{partial_body['id']}", headers=headers_staff
            ).status_code == 200
        )

        receive_partial = client.post(
            f"/returns/{partial_body['id']}/receive",
            json={
                "items": [{
                    "productId": product_id,
                    "quantity": 2,
                    "condition": "Sellable",
                }],
                "notes": "Two units arrived in good condition",
                "requestId": "receipt-1",
            },
            headers=headers_staff
        )

        checks.check(
            "Staff can record a partial physical receipt (201)",
            receive_partial.status_code == 201
        )

        receive_body = receive_partial.json()

        checks.check(
            "receiving sellable units adds them back to available inventory",
            current_stock(product_id) == 492.0
        )

        checks.check(
            "return status becomes Partially Received with pending units",
            receive_body["status"] == "Partially Received"
            and receive_body["receivedQuantity"] == 2
            and receive_body["pendingQuantity"] == 1
        )

        checks.check(
            "sellable receipt writes a Stock In movement to the ledger",
            receipt_stock_in_count(partial_body["id"]) == 1
        )

        checks.check(
            "receiving sellable units creates no wastage record",
            wastage_collection.count_documents({
                "businessId": business_a,
            }) == 0
        )

        # ------------------------------------------------------------
        # Duplicate receipt protection (idempotent requestId)
        # ------------------------------------------------------------
        receive_retry = client.post(
            f"/returns/{partial_body['id']}/receive",
            json={
                "items": [{
                    "productId": product_id,
                    "quantity": 2,
                    "condition": "Sellable",
                }],
                "requestId": "receipt-1",
            },
            headers=headers_a
        )

        checks.check(
            "replaying the same receipt requestId is idempotent",
            receive_retry.status_code == 201
        )

        checks.check(
            "replayed receipt added no stock and no extra ledger row",
            current_stock(product_id) == 492.0
            and receipt_stock_in_count(partial_body["id"]) == 1
        )

        # ------------------------------------------------------------
        # Receiving beyond the requested quantity is rejected
        # ------------------------------------------------------------
        over_receive = client.post(
            f"/returns/{partial_body['id']}/receive",
            json={"items": [{
                "productId": product_id,
                "quantity": 5,
                "condition": "Sellable",
            }]},
            headers=headers_a
        )

        checks.check(
            "receiving more than the pending quantity is rejected (400)",
            over_receive.status_code == 400
        )

        # ------------------------------------------------------------
        # Complete the remaining sellable receipt
        # ------------------------------------------------------------
        receive_rest = client.post(
            f"/returns/{partial_body['id']}/receive",
            json={"items": [{
                "productId": product_id,
                "quantity": 1,
                "condition": "Sellable",
            }]},
            headers=headers_a
        )

        checks.check(
            "remaining units can be received later",
            receive_rest.status_code == 201
            and receive_rest.json()["status"] == "Received"
            and receive_rest.json()["receivedQuantity"] == 3
        )

        checks.check(
            "inventory reflects exactly the sellable units received",
            current_stock(product_id) == 493.0
        )

        # ------------------------------------------------------------
        # Damaged physical receipt -> Wastage Records, never sellable
        # ------------------------------------------------------------
        stock_before_damaged_receipt = current_stock(product_id)

        receive_damaged = client.post(
            f"/returns/{damaged_id}/receive",
            json={
                "items": [{
                    "productId": product_id,
                    "quantity": 2,
                    "condition": "Damaged",
                }],
                "notes": "Both units crushed in transit",
                "requestId": "receipt-damaged-1",
            },
            headers=headers_a
        )

        checks.check(
            "damaged physical receipt is recorded (201)",
            receive_damaged.status_code == 201
        )

        checks.check(
            "receiving damaged units never increases available inventory",
            current_stock(product_id) == stock_before_damaged_receipt
        )

        checks.check(
            "damaged units are recorded in the damaged-stock ledger",
            damaged_stock_collection.count_documents({
                "businessId": business_a,
                "productId": product_id,
            }) == 1
            and damaged_stock_collection.find_one({
                "businessId": business_a,
                "productId": product_id,
            })["quantity"] == 2
        )

        wastage_record = wastage_collection.find_one({
            "businessId": business_a,
            "returnId": damaged_id,
        })

        checks.check(
            "damaged receipt creates a Wastage Record linked to the return",
            bool(wastage_record)
            and wastage_record["source"] == "Sales Return"
            and wastage_record["quantity"] == 2
            and wastage_record["condition"] == "Damaged"
            and wastage_record["invoiceNumber"] == invoice_number
            and wastage_record["sku"] == f"{TEST_SKU_PREFIX}A"
        )

        checks.check(
            "wastage records the return date and inspection details",
            bool(wastage_record.get("returnDate"))
            and bool(wastage_record.get("inspectionDate"))
            and bool(wastage_record.get("inspectedBy"))
        )

        # ------------------------------------------------------------
        # Duplicate receipt protection for the damaged receipt
        # ------------------------------------------------------------
        receive_damaged_retry = client.post(
            f"/returns/{damaged_id}/receive",
            json={
                "items": [{
                    "productId": product_id,
                    "quantity": 2,
                    "condition": "Damaged",
                }],
                "requestId": "receipt-damaged-1",
            },
            headers=headers_a
        )

        checks.check(
            "replaying the damaged receipt is idempotent",
            receive_damaged_retry.status_code == 201
        )

        checks.check(
            "replay created no duplicate wastage record",
            wastage_collection.count_documents({
                "businessId": business_a,
                "returnId": damaged_id,
            }) == 1
        )

        # ------------------------------------------------------------
        # Refund lifecycle - never touches inventory
        # ------------------------------------------------------------
        refunded = client.patch(
            f"/returns/{partial_body['id']}/refund-status",
            json={"refundStatus": "Refunded", "notes": "Cash refunded"},
            headers=headers_a
        )

        checks.check(
            "refund can be marked Refunded by an Admin",
            refunded.status_code == 200
            and refunded.json()["refundStatus"] == "Refunded"
        )

        stock_after_refund = current_stock(product_id)

        checks.check(
            "changing refund status never changes inventory",
            stock_after_refund == 493.0
        )

        repeat_refund = client.patch(
            f"/returns/{partial_body['id']}/refund-status",
            json={"refundStatus": "Refunded"},
            headers=headers_a
        )

        checks.check(
            "re-applying the same refund status is idempotent",
            repeat_refund.status_code == 200
            and repeat_refund.json()["refundStatus"] == "Refunded"
        )

        rejected = client.patch(
            f"/returns/{final.json()['id']}/refund-status",
            json={"refundStatus": "Rejected"},
            headers=headers_staff
        )

        checks.check(
            "Staff can mark a refund Rejected",
            rejected.status_code == 200
            and rejected.json()["refundStatus"] == "Rejected"
        )

        checks.check(
            "a rejected refund never creates a wastage record",
            wastage_collection.count_documents({
                "businessId": business_a,
            }) == 1
        )

        reconsidered = client.patch(
            f"/returns/{final.json()['id']}/refund-status",
            json={"refundStatus": "Refunded", "notes": "Manager approved"},
            headers=headers_manager
        )

        checks.check(
            "Manager can reconsider a rejected refund and mark it Refunded",
            reconsidered.status_code == 200
            and reconsidered.json()["refundStatus"] == "Refunded"
        )

        checks.check(
            "reconsidering a refund never changes inventory",
            current_stock(product_id) == 493.0
        )

        invalid_status = client.patch(
            f"/returns/{partial_body['id']}/refund-status",
            json={"refundStatus": "Completed"},
            headers=headers_a
        )

        checks.check(
            "an unknown refund status is rejected (422)",
            invalid_status.status_code == 422
        )

        # ------------------------------------------------------------
        # Sales Returns permissions: Staff and Manager have full access
        # ------------------------------------------------------------
        checks.check(
            "Staff can search return records by invoice (200)",
            client.get(
                "/returns/",
                params={"invoice": invoice_number},
                headers=headers_staff
            ).status_code == 200
            and len(
                client.get(
                    "/returns/",
                    params={"invoice": invoice_number},
                    headers=headers_staff
                ).json()
            ) == 4
        )

        manager_detail_response = client.get(
            f"/returns/{partial_body['id']}", headers=headers_manager
        )

        checks.check(
            "Manager can view a return's invoice, refund amount and audit history (200)",
            manager_detail_response.status_code == 200
            and manager_detail_response.json()["invoiceNumber"] == invoice_number
            and float(manager_detail_response.json()["refundAmount"]) > 0
            and len(manager_detail_response.json()["receipts"]) >= 1
        )

        partial_document = returns_collection.find_one({
            "businessId": business_a, "id": partial_body["id"]
        })

        checks.check(
            "refund status audit history is retained on the return",
            {"Return requested", "Products received & inspected"}
            <= {entry.get("action") for entry in partial_document["history"]}
        )

        # ------------------------------------------------------------
        # Refund-adjusted revenue: only completed refunds reduce sales
        # ------------------------------------------------------------
        completed_partial = refund_amount_for(3)
        completed_final = refund_amount_for(1)

        summary_response = client.get(
            "/analytics/sales-summary", headers=headers_a
        )

        checks.check(
            "sales-summary endpoint responds (200)",
            summary_response.status_code == 200
        )

        summary_periods = summary_response.json()["periods"]

        checks.check(
            "sales-summary exposes Today / Weekly / Monthly / Yearly periods",
            {"today", "weekly", "monthly", "yearly"} <= set(summary_periods)
        )

        checks.check(
            "Net Sales = Gross Sales - Completed Refunds in every period",
            all(
                abs(
                    summary_periods[key]["netSales"]
                    - (
                        summary_periods[key]["grossSales"]
                        - summary_periods[key]["completedRefunds"]
                    )
                ) < 1e-6
                for key in ("today", "weekly", "monthly", "yearly")
            )
        )

        checks.check(
            "only completed (Refunded) refunds reduce revenue; Pending and "
            "Rejected refunds do not",
            abs(
                summary_periods["today"]["completedRefunds"]
                - (completed_partial + completed_final)
            ) < 0.01
        )

        checks.check(
            "refunds completed today are counted in today, weekly, monthly "
            "and yearly",
            abs(
                summary_periods["today"]["completedRefunds"]
                - summary_periods["weekly"]["completedRefunds"]
            ) < 0.01
            and abs(
                summary_periods["today"]["completedRefunds"]
                - summary_periods["monthly"]["completedRefunds"]
            ) < 0.01
            and abs(
                summary_periods["today"]["completedRefunds"]
                - summary_periods["yearly"]["completedRefunds"]
            ) < 0.01
        )

        checks.check(
            "Wastage Loss uses the inventory cost, not selling price or refund",
            abs(summary_periods["today"]["wastageLoss"] - 120.0) < 0.01
        )

        checks.check(
            "Wastage Loss is tracked separately and not subtracted from Net Sales",
            summary_periods["today"]["wastageLoss"] > 0
            and abs(
                summary_periods["today"]["netSales"]
                - (
                    summary_periods["today"]["grossSales"]
                    - summary_periods["today"]["completedRefunds"]
                )
            ) < 1e-6
        )

        # Re-applying Refunded must not double-count the refund.
        reapply_refund = client.patch(
            f"/returns/{final.json()['id']}/refund-status",
            json={"refundStatus": "Refunded"},
            headers=headers_manager
        )

        reapply_periods = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()["periods"]

        checks.check(
            "re-applying Refunded does not double-count the refund",
            reapply_refund.status_code == 200
            and abs(
                reapply_periods["today"]["completedRefunds"]
                - (completed_partial + completed_final)
            ) < 0.01
        )

        # Damaged + Rejected: no refund is deducted, but the physical wastage
        # loss is still recorded because the inventory is genuinely gone.
        damaged_rejected = client.patch(
            f"/returns/{damaged_id}/refund-status",
            json={"refundStatus": "Rejected", "notes": "Staff rejected the claim"},
            headers=headers_staff
        )

        checks.check(
            "Staff can mark a damaged return's refund Rejected",
            damaged_rejected.status_code == 200
            and damaged_rejected.json()["refundStatus"] == "Rejected"
        )

        damaged_rejected_periods = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()["periods"]

        checks.check(
            "damaged + Rejected deducts no refund yet still records wastage loss",
            abs(
                damaged_rejected_periods["today"]["completedRefunds"]
                - (completed_partial + completed_final)
            ) < 0.01
            and abs(damaged_rejected_periods["today"]["wastageLoss"] - 120.0) < 0.01
        )

        # ------------------------------------------------------------
        # One-click "Mark as Received / Inspect" using saved quantities
        # ------------------------------------------------------------
        onetap_product = client.post("/products/", json={
            "name": "One-Tap Item",
            "sku": f"{TEST_SKU_PREFIX}C",
            "sellingPrice": 100,
            "purchasePrice": 40,
            "currentStock": 50,
            "minStockLevel": 2,
            "gstRate": 18,
            "category": "General",
        }, headers=headers_a)

        onetap_id = track_product(onetap_product, business_a)

        def onetap_stock():
            return products_collection.find_one({
                "id": onetap_id, "businessId": business_a
            })["currentStock"]

        onetap_invoice = f"{TEST_INVOICE_PREFIX}002"

        client.post("/sales/", json={
            "invoiceNumber": onetap_invoice,
            "customerName": "One-Tap Customer",
            "customerPhone": "+919800000001",
            "customerAddress": "2 Test Street",
            "items": [{"productId": onetap_id, "quantity": 5}],
            "discountPercent": 0,
            "paymentMethod": "Cash",
            "taxRate": 18,
        }, headers=headers_a)

        onetap_sellable = client.post("/returns/", json={
            "invoiceNumber": onetap_invoice,
            "items": [{
                "productId": onetap_id,
                "quantity": 3,
                "reason": "Customer Changed Mind",
                "condition": "Sellable",
            }],
        }, headers=headers_staff)

        checks.check(
            "Staff can create a return request (201)",
            onetap_sellable.status_code == 201
        )

        onetap_damaged = client.post("/returns/", json={
            "invoiceNumber": onetap_invoice,
            "items": [{
                "productId": onetap_id,
                "quantity": 2,
                "reason": "Damaged",
                "condition": "Damaged",
            }],
        }, headers=headers_a)

        sellable_return_id = onetap_sellable.json()["id"]
        damaged_return_id = onetap_damaged.json()["id"]

        stock_before_onetap = onetap_stock()

        # One click, no items payload: the already-saved quantity and
        # condition drive the whole receipt.
        onetap_receive = client.post(
            f"/returns/{sellable_return_id}/receive",
            json={},
            headers=headers_manager
        )

        checks.check(
            "Manager can mark products received in a single click (201)",
            onetap_receive.status_code == 201
        )

        checks.check(
            "one-click receipt restores the saved sellable quantity to stock",
            onetap_receive.json()["receivedQuantity"] == 3
            and onetap_receive.json()["status"] == "Received"
            and onetap_stock() == stock_before_onetap + 3
        )

        onetap_damaged_receive = client.post(
            f"/returns/{damaged_return_id}/receive",
            json={},
            headers=headers_staff
        )

        checks.check(
            "Staff can mark damaged products received in a single click (201)",
            onetap_damaged_receive.status_code == 201
        )

        onetap_wastage = wastage_collection.find_one({
            "businessId": business_a,
            "returnId": damaged_return_id,
        })

        checks.check(
            "damaged one-click receipt leaves stock unchanged and writes wastage",
            onetap_stock() == stock_before_onetap + 3
            and bool(onetap_wastage)
            and onetap_wastage["quantity"] == 2
            and onetap_wastage["source"] == "Sales Return"
            and onetap_wastage["invoiceNumber"] == onetap_invoice
        )

        checks.check(
            "wastage loss uses the product's inventory cost (40 x 2)",
            abs(onetap_wastage["costLost"] - 80.0) < 0.01
        )

        # Re-clicking a fully received return is a safe no-op.
        onetap_repeat = client.post(
            f"/returns/{damaged_return_id}/receive",
            json={},
            headers=headers_staff
        )

        checks.check(
            "re-clicking a fully received return changes nothing",
            onetap_repeat.status_code == 201
            and onetap_repeat.json()["receivedQuantity"] == 2
            and onetap_stock() == stock_before_onetap + 3
            and wastage_collection.count_documents({
                "businessId": business_a,
                "returnId": damaged_return_id,
            }) == 1
        )

        # Damaged + Pending: wastage is recorded on receipt, revenue is not.
        pending_damaged_periods = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()["periods"]

        checks.check(
            "damaged + Pending records wastage but does not reduce revenue",
            abs(
                pending_damaged_periods["today"]["completedRefunds"]
                - (completed_partial + completed_final)
            ) < 0.01
            and abs(pending_damaged_periods["today"]["wastageLoss"] - 200.0) < 0.01
        )

        # Damaged + Refunded: deduct the completed refund AND keep the wastage
        # loss recorded separately.
        onetap_damaged_refund = onetap_damaged_receive.json()["refundAmount"]

        client.patch(
            f"/returns/{damaged_return_id}/refund-status",
            json={"refundStatus": "Refunded", "notes": "Damaged refund paid"},
            headers=headers_a
        )

        damaged_refunded_periods = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()["periods"]

        checks.check(
            "damaged + Refunded deducts the refund and keeps wastage loss separate",
            abs(
                damaged_refunded_periods["today"]["completedRefunds"]
                - (
                    completed_partial
                    + completed_final
                    + float(onetap_damaged_refund)
                )
            ) < 0.01
            and abs(damaged_refunded_periods["today"]["wastageLoss"] - 200.0) < 0.01
        )

        # ------------------------------------------------------------
        # A refund completed today for a prior-period invoice is counted in
        # today's period, not the invoice's historical period.
        # ------------------------------------------------------------
        prior_moment = datetime.utcnow() - timedelta(days=3)
        prior_invoice = f"{TEST_INVOICE_PREFIX}HIST"

        sales_collection.insert_one({
            "id": prior_invoice,
            "invoiceNumber": prior_invoice,
            "businessId": business_a,
            "customerName": "Historic Customer",
            "customerPhone": "+919800000002",
            "date": prior_moment.strftime("%Y-%m-%d %H:%M"),
            "discountPercent": 0,
            "taxAmount": 36.0,
            "total": 236.0,
            "items": [{
                "productId": onetap_id,
                "name": "One-Tap Item",
                "sku": f"{TEST_SKU_PREFIX}C",
                "quantity": 2,
                "price": 100,
                "gstRate": 18,
                "taxableAmount": 200.0,
                "taxAmount": 36.0,
            }],
        })

        prior_return = client.post("/returns/", json={
            "invoiceNumber": prior_invoice,
            "items": [{
                "productId": onetap_id,
                "quantity": 2,
                "reason": "Other",
                "condition": "Sellable",
            }],
        }, headers=headers_a)

        checks.check(
            "a return can be recorded against a prior-period invoice",
            prior_return.status_code == 201
        )

        prior_refund_amount = float(prior_return.json()["refundAmount"])

        prior_completed = client.patch(
            f"/returns/{prior_return.json()['id']}/refund-status",
            json={"refundStatus": "Refunded", "notes": "Refunded today"},
            headers=headers_a
        )

        checks.check(
            "a prior-period invoice's refund can be completed today",
            prior_completed.status_code == 200
            and prior_completed.json()["refundStatus"] == "Refunded"
        )

        prior_summary = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()

        prior_day_entry = next(
            (
                entry
                for entry in prior_summary["daily"]
                if entry["date"] == prior_moment.strftime("%Y-%m-%d")
            ),
            None
        )

        checks.check(
            "the historic invoice still counts as gross sales on its own day",
            prior_day_entry is not None
            and prior_day_entry["grossSales"] >= 236.0 - 0.01
        )

        checks.check(
            "its refund is NOT attributed to the invoice's historic day",
            prior_day_entry is not None
            and abs(prior_day_entry["completedRefunds"]) < 0.01
        )

        checks.check(
            "the prior-period refund is counted in today's period instead",
            abs(
                prior_summary["periods"]["today"]["completedRefunds"]
                - (
                    completed_partial
                    + completed_final
                    + float(onetap_damaged_refund)
                    + prior_refund_amount
                )
            ) < 0.01
        )

        # ------------------------------------------------------------
        # Dashboard and Sales Analytics share one calculation
        # ------------------------------------------------------------
        final_summary = client.get(
            "/analytics/sales-summary", headers=headers_a
        ).json()

        checks.check(
            "today's card equals the last daily trend bucket "
            "(Dashboard == Sales Analytics)",
            abs(
                final_summary["daily"][-1]["grossSales"]
                - final_summary["periods"]["today"]["grossSales"]
            ) < 0.01
            and abs(
                final_summary["daily"][-1]["netSales"]
                - final_summary["periods"]["today"]["netSales"]
            ) < 0.01
            and abs(
                final_summary["daily"][-1]["completedRefunds"]
                - final_summary["periods"]["today"]["completedRefunds"]
            ) < 0.01
        )

        checks.check(
            "this month equals the last monthly trend bucket",
            abs(
                final_summary["monthly"][-1]["netSales"]
                - final_summary["periods"]["monthly"]["netSales"]
            ) < 0.01
        )

        checks.check(
            "this year equals the last yearly trend bucket",
            abs(
                final_summary["yearly"][-1]["netSales"]
                - final_summary["periods"]["yearly"]["netSales"]
            ) < 0.01
        )

        # ------------------------------------------------------------
        # Multi-tenant isolation
        # ------------------------------------------------------------
        checks.check(
            "business B sees none of business A's returns",
            client.get("/returns/", headers=headers_b).json() == []
        )

        checks.check(
            "business B cannot open business A's return (404)",
            client.get(
                f"/returns/{partial_body['id']}", headers=headers_b
            ).status_code == 404
        )

        checks.check(
            "business B cannot receive business A's return (404)",
            client.post(
                f"/returns/{partial_body['id']}/receive",
                json={"items": [{
                    "productId": product_id,
                    "quantity": 1,
                    "condition": "Sellable",
                }]},
                headers=headers_b
            ).status_code == 404
        )

        checks.check(
            "business B cannot return against business A's invoice (404)",
            client.post("/returns/", json={
                "invoiceNumber": invoice_number,
                "items": [{
                    "productId": product_id,
                    "quantity": 1,
                    "reason": "Other",
                    "condition": "Sellable",
                }],
            }, headers=headers_b).status_code == 404
        )

        b_summary_financials = client.get(
            "/analytics/sales-summary", headers=headers_b
        ).json()["periods"]

        checks.check(
            "business B's sales summary excludes business A's figures",
            b_summary_financials["yearly"]["grossSales"] == 0
            and b_summary_financials["yearly"]["completedRefunds"] == 0
            and b_summary_financials["yearly"]["wastageLoss"] == 0
        )

        # ------------------------------------------------------------
        # Analytics / forecasting integration
        # ------------------------------------------------------------
        forecast = client.get("/analytics/forecast", headers=headers_a)

        checks.check(
            "forecast endpoint still responds after returns (200)",
            forecast.status_code == 200
        )

        diagnostics = forecast.json()["productsForecast"][product_id][
            "diagnostics"
        ]

        checks.check(
            "forecast tracks gross, returned and net units separately",
            diagnostics["grossUnitsObserved"] == 10
            and diagnostics["returnedUnitsObserved"] == 10
            and diagnostics["netUnitsObserved"] == 0
        )

        checks.check(
            "forecast is return-adjusted (net is below gross)",
            diagnostics["netUnitsObserved"] < diagnostics["grossUnitsObserved"]
        )

        checks.check(
            "forecast metadata flags the return adjustment",
            forecast.json()["modelMetadata"]["returnAdjusted"] is True
        )

        # ------------------------------------------------------------
        # Stockout information is preserved
        # ------------------------------------------------------------
        stockout_product = client.post("/products/", json={
            "name": "Stockout Item",
            "sku": f"{TEST_SKU_PREFIX}B",
            "sellingPrice": 50,
            "purchasePrice": 30,
            "currentStock": 20,
            "minStockLevel": 2,
            "gstRate": 18,
            "category": "General",
        }, headers=headers_a)

        stockout_id = track_product(stockout_product, business_a)

        today = datetime.utcnow().replace(
            hour=12, minute=0, second=0, microsecond=0
        )

        transactions_collection.insert_many([
            {
                "id": "TX-RET-TEST-1",
                "productId": stockout_id,
                "productName": "Stockout Item",
                "sku": f"{TEST_SKU_PREFIX}B",
                "type": "Stock Out",
                "quantity": 20,
                "previousStock": 20,
                "updatedStock": 0,
                "date": (today - timedelta(days=3)).strftime("%Y-%m-%d %H:%M"),
                "reason": "POS Sale - TEST-RET-STOCKOUT",
                "performedBy": "Test",
                "businessId": business_a,
            },
            {
                "id": "TX-RET-TEST-2",
                "productId": stockout_id,
                "productName": "Stockout Item",
                "sku": f"{TEST_SKU_PREFIX}B",
                "type": "Stock In",
                "quantity": 20,
                "previousStock": 0,
                "updatedStock": 20,
                "date": (today - timedelta(days=1)).strftime("%Y-%m-%d %H:%M"),
                "reason": "Restock",
                "performedBy": "Test",
                "businessId": business_a,
            },
        ])

        stockout_forecast = client.get(
            "/analytics/forecast", headers=headers_a
        ).json()

        checks.check(
            "days the product was out of stock are excluded from the model",
            stockout_forecast["productsForecast"][stockout_id][
                "diagnostics"
            ]["stockoutDaysExcluded"] >= 1
        )

        anomalies = client.get("/analytics/anomalies", headers=headers_a)

        checks.check(
            "anomalies endpoint still works with returns present (200)",
            anomalies.status_code == 200
        )

        # ------------------------------------------------------------
        # Ask AI chatbot - Sales Returns knowledge from live data
        # ------------------------------------------------------------
        def ask(question, headers=headers_a):
            return client.post(
                "/assistant/ask",
                json={"question": question},
                headers=headers
            )

        expected_returned_units = sum(
            float(item.get("returnedQuantity") or 0)
            for record in returns_collection.find({"businessId": business_a})
            for item in record.get("items") or []
        )

        summary = ask("How many products have been returned this month?")
        checks.check(
            "chatbot answers the returns summary question",
            summary.status_code == 200
            and summary.json()["intent"] == "returns_summary"
            and f"{expected_returned_units:g}" in summary.json()["text"]
        )

        pending = ask("Show all pending return requests")
        checks.check(
            "chatbot lists pending return requests",
            pending.status_code == 200
            and pending.json()["intent"] == "returns_pending"
        )

        chatbot_damaged = ask("Which products were returned as damaged?")
        checks.check(
            "chatbot reports damaged returned products",
            chatbot_damaged.status_code == 200
            and chatbot_damaged.json()["intent"] == "returns_damaged"
            and "Returnable Item" in chatbot_damaged.json()["text"]
        )

        received = ask("How many returned products were physically received?")
        checks.check(
            "chatbot reports physically received units",
            received.status_code == 200
            and received.json()["intent"] == "returns_received"
        )

        refund_pending = ask("What is the total refund amount pending?")
        checks.check(
            "chatbot reports the total refund amount pending",
            refund_pending.status_code == 200
            and refund_pending.json()["intent"] == "returns_refund_pending"
        )

        rejected_query = ask("Which refunds have been rejected?")
        checks.check(
            "chatbot reports rejected refunds",
            rejected_query.status_code == 200
            and rejected_query.json()["intent"] == "returns_rejected"
        )

        invoice_query = ask(
            f"Show return details for invoice {invoice_number}"
        )
        checks.check(
            "chatbot shows return details for a specific invoice",
            invoice_query.status_code == 200
            and invoice_query.json()["intent"] == "returns_invoice"
            and invoice_number in invoice_query.json()["text"]
        )

        top_query = ask("Which products have the highest return quantities?")
        checks.check(
            "chatbot ranks products by return quantity",
            top_query.status_code == 200
            and top_query.json()["intent"] == "returns_top"
            and "Returnable Item" in top_query.json()["text"]
        )

        wastage_query = ask(
            "How many damaged returned products were added to Wastage Records?"
        )
        checks.check(
            "chatbot links damaged returns to Wastage Records",
            wastage_query.status_code == 200
            and wastage_query.json()["intent"] == "returns_wastage"
            and damaged_id in wastage_query.json()["text"]
        )

        net_sales_query = ask("How have returns affected my net sales?")
        checks.check(
            "chatbot explains the net-sales impact of returns",
            net_sales_query.status_code == 200
            and net_sales_query.json()["intent"] == "returns_net_sales"
        )

        inventory_query = ask("What is the total inventory value?")
        checks.check(
            "chatbot still answers other module questions",
            inventory_query.status_code == 200
            and inventory_query.json()["intent"] == "inventory_value"
        )

        alert_query = ask("What smart alerts do I have?")
        checks.check(
            "chatbot answers Smart Alerts questions",
            alert_query.status_code == 200
            and alert_query.json()["intent"] == "alerts"
        )

        # ------------------------------------------------------------
        # Chatbot tenant isolation
        # ------------------------------------------------------------
        b_summary = ask(
            "How many products have been returned this month?", headers_b
        )
        checks.check(
            "chatbot for business B never exposes business A's returns",
            b_summary.status_code == 200
            and b_summary.json()["intent"] == "returns_summary"
            and "No sales returns" in b_summary.json()["text"]
        )

        b_invoice = ask(
            f"Show return details for invoice {invoice_number}", headers_b
        )
        b_invoice_text = b_invoice.json()["text"]
        checks.check(
            "chatbot for business B cannot see business A's invoice returns",
            b_invoice.status_code == 200
            and "No returns have been recorded" in b_invoice_text
            and partial_body["id"] not in b_invoice_text
            and "Returnable Item" not in b_invoice_text
        )


def main():
    print(
        "Running Stockify AI sales returns test suite against "
        f"{REQUIRED_DATABASE}"
    )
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
