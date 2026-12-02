"""Invoice verification helpers.

Stockify prints a verification QR code on every invoice. The QR encodes a
signed verification URL that resolves to the *actual* stored invoice through
the public ``GET /sales/verify`` endpoint.

Security model
--------------
* The URL carries an HMAC-SHA256 signature bound to ``(businessId,
  invoiceNumber)``. Without the server secret a valid link cannot be forged
  or enumerated, so one business can never reach another business's invoice
  even if it knows the invoice number.
* The signature is domain-separated from auth tokens, so a verification
  signature can never be replayed as a login/session credential.
* The public payload deliberately masks customer contact details.

This is a Stockify verification QR code. It is **not** a GSTN-signed
e-invoice QR code and no IRN is generated or faked; if GST e-invoicing
applies, the genuine IRP-issued QR must be used instead.
"""

import base64
import hashlib
import hmac
import io
import os
import re
from urllib.parse import quote

import segno

from app.security import JWT_SECRET_KEY

# Domain-separated key derived from the application secret. Used only to
# sign invoice verification links, never for authentication.
_VERIFY_KEY = hmac.new(
    JWT_SECRET_KEY.encode("utf-8"),
    b"stockify-invoice-verification-v1",
    hashlib.sha256,
).digest()

# 32 hex chars (128 bits) is more than enough to make links unguessable.
_SIGNATURE_LENGTH = 32

# Public origin the QR should open. Configurable for real deployments; the
# local Vite dev server is used by default.
DEFAULT_PUBLIC_WEB_ORIGIN = "http://localhost:5173"

VERIFY_PAGE_PATH = "/verify-invoice"


def build_invoice_signature(business_id: str, invoice_number: str) -> str:
    """Return the HMAC signature that authorises this invoice's verify link."""
    message = f"{business_id}:{invoice_number}".encode("utf-8")

    return hmac.new(
        _VERIFY_KEY,
        message,
        hashlib.sha256,
    ).hexdigest()[:_SIGNATURE_LENGTH]


def verify_invoice_signature(
    business_id: str,
    invoice_number: str,
    signature: str,
) -> bool:
    """Constant-time check that ``signature`` belongs to this invoice."""
    if not business_id or not invoice_number or not signature:
        return False

    if not isinstance(signature, str):
        return False

    expected = build_invoice_signature(business_id, invoice_number)

    return hmac.compare_digest(expected, signature)


def build_verification_url(business_id: str, invoice_number: str) -> str:
    """Build the signed URL that the invoice QR code points at."""
    origin = (
        os.getenv("PUBLIC_WEB_ORIGIN", DEFAULT_PUBLIC_WEB_ORIGIN) or
        DEFAULT_PUBLIC_WEB_ORIGIN
    ).rstrip("/")

    signature = build_invoice_signature(business_id, invoice_number)

    return (
        f"{origin}{VERIFY_PAGE_PATH}"
        f"?business={quote(str(business_id))}"
        f"&invoice={quote(str(invoice_number))}"
        f"&sig={signature}"
    )


def build_qr_data_uri(url: str, scale: int = 4) -> str:
    """Render ``url`` as a PNG data URI so it embeds in preview/PDF/print."""
    qr = segno.make(url, error="m")

    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=scale, border=2)

    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

    return f"data:image/png;base64,{encoded}"


def attach_invoice_verification(sale: dict, include_qr: bool = True) -> dict:
    """Add ``verifyUrl`` (and, when requested, ``qrDataUri``) to a sale dict."""
    if not isinstance(sale, dict):
        return sale

    business_id = sale.get("businessId")
    invoice_number = sale.get("invoiceNumber") or sale.get("id")

    if not business_id or not invoice_number:
        return sale

    url = build_verification_url(business_id, invoice_number)
    sale["verifyUrl"] = url

    if include_qr:
        try:
            sale["qrDataUri"] = build_qr_data_uri(url)
        except Exception:
            # A QR rendering failure must never break a sale or invoice view.
            sale["qrDataUri"] = ""

    return sale


def _mask_phone(phone: str) -> str:
    """Keep only the last four digits of a phone number."""
    digits = re.sub(r"\D", "", str(phone or ""))

    if not digits:
        return ""

    if len(digits) <= 4:
        return "*" * len(digits)

    return ("*" * (len(digits) - 4)) + digits[-4:]


def _mask_address(address: str) -> str:
    """Expose only the first line of the customer address."""
    lines = [line.strip() for line in str(address or "").splitlines() if line.strip()]

    return lines[0] if lines else ""


def build_public_invoice_payload(sale: dict) -> dict:
    """Privacy-filtered, read-only invoice view for the public QR page.

    Business identity is public (it is printed on the invoice) but customer
    contact details are masked so an unsecured public endpoint never leaks
    sensitive data.
    """
    business = sale.get("businessProfile") or {}

    items = []
    for item in sale.get("items") or []:
        items.append({
            "name": item.get("name", ""),
            "sku": item.get("sku", ""),
            "quantity": item.get("quantity"),
            "unitPrice": item.get("price"),
            "gstRate": item.get("gstRate"),
            "taxableAmount": item.get("taxableAmount"),
            "taxAmount": item.get("taxAmount"),
            "total": item.get("total"),
        })

    tax_breakup = []
    for group in sale.get("taxBreakup") or []:
        tax_breakup.append({
            "rate": group.get("rate"),
            "taxableAmount": group.get("taxableAmount"),
            "taxAmount": group.get("taxAmount"),
        })

    subtotal = sale.get("subtotal")
    discount_amount = sale.get("discountAmount")

    return {
        "verified": True,
        "issuer": {
            "name": business.get("name", ""),
            "gstin": business.get("gstNumber", ""),
            "address": business.get("address", ""),
            "phone": business.get("phone", ""),
            "email": business.get("email", ""),
        },
        "invoice": {
            "number": sale.get("invoiceNumber") or sale.get("id", ""),
            "date": sale.get("date", ""),
            "paymentMethod": sale.get("paymentMethod", ""),
            "status": sale.get("status", "Completed"),
        },
        "customer": {
            "name": sale.get("customerName", ""),
            "phone": _mask_phone(sale.get("customerPhone")),
            "address": _mask_address(sale.get("customerAddress")),
        },
        "items": items,
        "totals": {
            "subtotal": subtotal,
            "discountAmount": discount_amount,
            "taxableAmount": sale.get("taxableAmount"),
            "taxAmount": sale.get("taxAmount"),
            "taxBreakup": tax_breakup,
            "grandTotal": sale.get("total"),
        },
        "privacy": {
            "phoneMasked": True,
            "addressTruncated": True,
        },
        "verificationNotice": (
            "Stockify invoice verification code. This is not a GSTN-signed "
            "e-invoice QR code."
        ),
    }
