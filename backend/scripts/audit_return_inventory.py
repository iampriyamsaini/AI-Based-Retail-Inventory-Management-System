"""Read-only audit of Sales Returns vs. the stock-transaction ledger.

The returns workflow was reworked so that creating a return no longer
changes inventory: stock only moves once products are physically received
and inspected. This script inspects the *existing* data and reports any
inconsistency that would need a human decision before it is corrected.

It performs **no writes**. Nothing is deleted, updated or inserted.

Run with the isolated backend virtualenv:

    backend/.venv/Scripts/python.exe scripts/audit_return_inventory.py

Output categories:
- legacy_stock_adjustment: return lines that already increased sellable
  stock (created before the workflow change) and therefore must NOT be
  received again.
- damaged_stock_without_receipt: damaged units recorded against a return
  but with no physical-receipt record.
- orphan_transactions: "Sales Return" ledger rows that reference a return
  which no longer exists.
"""

import sys
from collections import defaultdict
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.database import db, verify_effective_database  # noqa: E402


returns_collection = db["returns"]
transactions_collection = db["transactions"]
damaged_stock_collection = db["damaged_stock"]


def _ledger_received_by_return(business_id, return_id):
    """Sellable units already added to stock for a return (legacy only)."""
    total = defaultdict(float)

    for tx in transactions_collection.find({
        "businessId": business_id,
        "reason": {"$regex": f"^Sales Return - {return_id} "},
    }):
        total[tx.get("productId")] += float(tx.get("quantity") or 0)

    return total


def audit():
    effective = verify_effective_database()
    print(f"Auditing database: {effective}")
    print("=" * 72)

    returns = list(returns_collection.find({}))
    print(f"Total returns records: {len(returns)}")

    legacy = []
    inconsistent = []

    for record in returns:
        business_id = record.get("businessId")
        return_id = record.get("id")
        receipt_events = record.get("receipts") or []
        ledger = _ledger_received_by_return(business_id, return_id)

        for item in record.get("items") or []:
            product_id = item.get("productId")
            requested = float(item.get("returnedQuantity") or 0)
            received = float(item.get("receivedQuantity") or 0)
            ledger_qty = float(ledger.get(product_id, 0))

            has_receipt_record = bool(receipt_events)

            # A legacy return already pushed sellable stock via the ledger
            # but has no receipt event and no receivedQuantity.
            if ledger_qty > 0 and not has_receipt_record and received == 0:
                legacy.append({
                    "returnId": return_id,
                    "invoiceNumber": record.get("invoiceNumber"),
                    "productId": product_id,
                    "requested": requested,
                    "ledgerStockIn": ledger_qty,
                })

            # Received before the workflow change but no receipt audit trail.
            if received > 0 and not has_receipt_record:
                inconsistent.append({
                    "returnId": return_id,
                    "issue": "receivedQuantity set with no receipt events",
                    "productId": product_id,
                    "received": received,
                })

            if received > requested + 1e-9:
                inconsistent.append({
                    "returnId": return_id,
                    "issue": "receivedQuantity exceeds requested quantity",
                    "productId": product_id,
                    "requested": requested,
                    "received": received,
                })

    # Orphan "Sales Return" ledger rows (return no longer present).
    return_ids = {r.get("id") for r in returns}
    orphans = []
    for tx in transactions_collection.find({
        "reason": {"$regex": "^Sales Return - RET-"},
    }):
        reason = str(tx.get("reason") or "")
        # Extract the RET-... token from the reason string.
        token = reason.split("Sales Return - ", 1)[-1].split(" ", 1)[0]
        if token and token not in return_ids:
            orphans.append({
                "transactionId": tx.get("id"),
                "businessId": tx.get("businessId"),
                "returnId": token,
                "quantity": tx.get("quantity"),
            })

    damaged_without_receipt = []
    for record in returns:
        if record.get("receipts"):
            continue
        for entry in damaged_stock_collection.find(
            {"businessId": record.get("businessId")}
        ):
            damaged_without_receipt.append({
                "returnId": record.get("id"),
                "productId": entry.get("productId"),
                "quantity": entry.get("quantity"),
            })

    def _dump(title, rows, formatter):
        print()
        print(f"-- {title} ({len(rows)}) --")
        if not rows:
            print("   none")
            return
        for row in rows[:50]:
            print("   " + formatter(row))
        if len(rows) > 50:
            print(f"   ... and {len(rows) - 50} more")

    print()
    print("SUMMARY")
    print("-" * 72)
    print(f"Legacy returns with stock already added : {len(legacy)}")
    print(f"Inconsistent receipts                   : {len(inconsistent)}")
    print(f"Orphan ledger transactions              : {len(orphans)}")
    print(f"Damaged stock without receipt record    : {len(damaged_without_receipt)}")

    _dump(
        "Legacy returns (do NOT receive again)",
        legacy,
        lambda r: (
            f"{r['returnId']} | invoice {r['invoiceNumber']} | "
            f"product {r['productId']} | requested {r['requested']} | "
            f"already in stock {r['ledgerStockIn']}"
        ),
    )
    _dump(
        "Inconsistencies requiring manual review",
        inconsistent,
        lambda r: f"{r['returnId']} | {r['issue']} | {r}",
    )
    _dump(
        "Orphan ledger transactions",
        orphans,
        lambda r: f"{r['transactionId']} -> {r['returnId']} (qty {r['quantity']})",
    )
    _dump(
        "Damaged stock without receipt record",
        damaged_without_receipt,
        lambda r: f"{r['returnId']} | product {r['productId']} | qty {r['quantity']}",
    )

    print()
    print("=" * 72)
    print("No changes were written. This was a read-only audit.")


if __name__ == "__main__":
    audit()
