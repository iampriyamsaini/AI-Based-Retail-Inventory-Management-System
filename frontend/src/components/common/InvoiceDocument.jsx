import React from 'react';
import { formatCurrency, formatDateDDMMYYYY } from '../../utils/formatters';
import { resolveAssetUrl } from '../../utils/media';

const displayValue = (value) => value || '—';

// Code 128 (subset B) bar patterns, indexed by symbol value 0-106.
// Each pattern lists alternating bar/space widths (in modules) and always
// starts with a bar. This is the standard encoding table, not sample data.
const CODE128_PATTERNS = [
  '212222', '222122', '222221', '121223', '121322', '131222', '122213',
  '122312', '132212', '221213', '221312', '231212', '112232', '122132',
  '122231', '113222', '123122', '123221', '223211', '221132', '221231',
  '213212', '223112', '312131', '311222', '321122', '321221', '312212',
  '322112', '322211', '212123', '212321', '232121', '111323', '131123',
  '131321', '112313', '132113', '132311', '211313', '231113', '231311',
  '112133', '112331', '132131', '113123', '113321', '133121', '313121',
  '211331', '231131', '213113', '213311', '213131', '311123', '311321',
  '331121', '312113', '312311', '332111', '314111', '221411', '431111',
  '111224', '111422', '121124', '121421', '141122', '141221', '112214',
  '112412', '122114', '122411', '142112', '142211', '241211', '221114',
  '413111', '241112', '134111', '111242', '121142', '121241', '114212',
  '124112', '124211', '411212', '421112', '421211', '212141', '214121',
  '412121', '111143', '111341', '131141', '114113', '114311', '411113',
  '411311', '113141', '114131', '311141', '411131', '211412', '211214',
  '211232', '2331112'
];

const START_CODE_B = 104;
const STOP_CODE = 106;
// const QUIET_ZONE_MODULES = 10;
const LEFT_QUIET_ZONE_MODULES = 10;
const RIGHT_QUIET_ZONE_MODULES = 1; // Right edge ko 'Invoice Number' ke 'r' ke saath align karne ke liye

// Encode a printable ASCII value as Code 128B bars (positions in modules).
const encodeCode128B = (value) => {
  const text = String(value ?? '').replace(/[^\x20-\x7E]/g, '');

  if (!text) {
    return null;
  }

  const dataCodes = [...text].map((char) => char.charCodeAt(0) - 32);

  let checksum = START_CODE_B;
  dataCodes.forEach((code, index) => {
    checksum += code * (index + 1);
  });

  const sequence = [START_CODE_B, ...dataCodes, checksum % 103, STOP_CODE]
    .map((code) => CODE128_PATTERNS[code])
    .join('');

  const bars = [];
  let x = LEFT_QUIET_ZONE_MODULES;
  let isBar = true;

  for (const widthChar of sequence) {
    const width = Number(widthChar);
    if (isBar) {
      bars.push({ x, width });
    }
    x += width;
    isBar = !isBar;
  }

  return { bars, totalModules: x + RIGHT_QUIET_ZONE_MODULES };
};

// Renders a scannable Code 128 barcode as inline SVG (prints/downloads as
// vector, so it stays crisp in PDFs instead of relying on a raster image).
const Barcode = ({ value, height = 44, moduleWidth = 1 }) => {
  const encoded = encodeCode128B(value);

  if (!encoded) {
    return null;
  }

  const width = encoded.totalModules * moduleWidth;

  return (
    <svg
      className="invoice-barcode"
      role="img"
      aria-label={`Barcode ${value}`}
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
    >
      <rect x="0" y="0" width={width} height={height} fill="#ffffff" />
      {encoded.bars.map((bar, index) => (
        <rect
          key={index}
          x={bar.x * moduleWidth}
          y="0"
          width={bar.width * moduleWidth}
          height={height}
          fill="#000000"
        />
      ))}
    </svg>
  );
};

const PartyDetails = ({ title, invoice }) => (
  <div>
    <h3>{title}</h3>
    <strong>{displayValue(invoice?.customerName)}</strong>
    <p>{displayValue(invoice?.customerPhone)}</p>
    <p className="invoice-party-address">
      {displayValue(invoice?.customerAddress)}
    </p>
  </div>
);

// First of the three horizontal invoice information sections.
const OrderDetails = ({ invoice, invoiceNumber }) => (
  <div>
    <h3>ORDER ID / ORDER NUMBER</h3>
    <strong>{displayValue(invoiceNumber)}</strong>
    <p>
      <span className="invoice-order-label" style={{ color: '#000' }} >Order Date:</span>{' '}
      {formatDateDDMMYYYY(invoice?.date)}
    </p>
  </div>
);

export const InvoiceDocument = ({ invoice, storeProfile = {} }) => {
  const profile = invoice?.businessProfile || storeProfile;
  const items = Array.isArray(invoice?.items) ? invoice.items : [];
  const currency = storeProfile.currency || '₹';
  const invoiceNumber = invoice?.invoiceNumber || invoice?.id;

  return (
    <article className="invoice-print-root bg-white text-slate-900">
      <h1 className="invoice-title">Tax Invoice</h1>

      <header className="invoice-business-header">
        <div className="invoice-business-identity">
          <div className="invoice-sold-by-body">
            {profile.logoUrl && (
              <img
                className="invoice-business-logo"
                src={resolveAssetUrl(profile.logoUrl)}
                alt={`${profile.name || 'Business'} logo`}
                onError={(event) => {
                  event.currentTarget.hidden = true;
                }}
              />
            )}
            <div>
              <span className="invoice-sold-by">SOLD BY</span>
              <h2>{displayValue(profile.name)}</h2>
              {profile.address && <p>{profile.address}</p>}
              <p>
                {[profile.phone, profile.email].filter(Boolean).join(' · ') || 'Business contact details not provided'}
              </p>
              {profile.gstNumber && <p><strong>GSTIN:</strong> {profile.gstNumber}</p>}
            </div>
          </div>
        </div>



        <div className="invoice-number-box">
          <Barcode value={invoiceNumber} />
          <div className="invoice-details-row">
            <div className="invoice-number-group">
              <strong>Invoice Number:</strong>
              <span>{displayValue(invoiceNumber)}</span>
            </div>
            <div className="invoice-date-group">
              <strong className="invoice-date-label">Invoice Date</strong>
              <span>{formatDateDDMMYYYY(invoice?.date)}</span>
            </div>
          </div>
        </div>


      </header>

      <section className="invoice-parties">
        <OrderDetails invoice={invoice} invoiceNumber={invoiceNumber} />
        <PartyDetails title="BILL TO" invoice={invoice} />
        <PartyDetails title="SHIP TO" invoice={invoice} />
        {invoice?.qrDataUri && (
          <div className="invoice-qr-block">
            <img
              className="invoice-qr"
              src={invoice.qrDataUri}
              alt={`Verification QR code for invoice ${invoiceNumber}`}
            />
            <span className="invoice-qr-caption">Scan to verify</span>
          </div>
        )}
      </section>

      <section className="invoice-meta">
        <p><strong>Payment:</strong> {displayValue(invoice?.paymentMethod)}</p>
        <p><strong>Cashier:</strong> {displayValue(invoice?.cashier)}</p>
        <p><strong>Status:</strong> {displayValue(invoice?.status || 'Completed')}</p>
      </section>

      <p className="invoice-item-count">Total items: {items.length}</p>

      <div className="invoice-table-wrap">
        <table className="invoice-items-table">
          <thead>
            <tr>
              <th className="invoice-item-description">Product</th>
              <th>Qty</th>
              <th>Unit Price</th>
              <th>Gross</th>
              <th>Discount</th>
              <th>Taxable</th>
              <th>GST</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => {
              const quantity = Number(item.quantity) || 0;
              const gross = Number(item.total ?? (Number(item.price || 0) * quantity));
              const taxable = Number(
                item.taxableAmount ??
                gross * (1 - (Number(invoice?.discountPercent) || 0) / 100)
              );
              const discount = Math.max(0, gross - taxable);
              const tax = Number(item.taxAmount) || 0;

              return (
                <tr key={`${item.productId || item.name || 'item'}-${index}`}>
                  <td className="invoice-item-description">
                    <strong>{displayValue(item.name)}</strong>
                    {item.sku && <span className="invoice-item-reference">SKU: {item.sku}</span>}
                    {item.productId && !item.sku && (
                      <span className="invoice-item-reference">Product ID: {item.productId}</span>
                    )}
                  </td>
                  <td>{quantity}</td>
                  <td>{formatCurrency(item.price, currency)}</td>
                  <td>{formatCurrency(gross, currency)}</td>
                  <td>{discount ? `−${formatCurrency(discount, currency)}` : formatCurrency(0, currency)}</td>
                  <td>{formatCurrency(taxable, currency)}</td>
                  <td>
                    <span>{formatCurrency(tax, currency)}</span>
                    {item.gstRate !== undefined && (
                      <span className="invoice-item-reference">{item.gstRate}%</span>
                    )}
                  </td>
                  <td>{formatCurrency(taxable + tax, currency)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <section className="invoice-summary">
        <div className="invoice-tax-summary">
          <h3>Tax Summary</h3>
          {invoice?.taxBreakup?.length ? (
            <table>
              <thead>
                <tr><th>GST Rate</th><th>Taxable Value</th><th>GST Amount</th></tr>
              </thead>
              <tbody>
                {invoice.taxBreakup.map((group) => (
                  <tr key={group.rate}>
                    <td>{group.rate}%</td>
                    <td>{formatCurrency(group.taxableAmount, currency)}</td>
                    <td>{formatCurrency(group.taxAmount, currency)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p>Total GST: {formatCurrency(invoice?.taxAmount, currency)}</p>
          )}
        </div>
        <div className="invoice-totals">
          <p><span>Subtotal</span><strong>{formatCurrency(invoice?.subtotal, currency)}</strong></p>
          {Number(invoice?.discountAmount) > 0 && (
            <p><span>Discount</span><strong>−{formatCurrency(invoice.discountAmount, currency)}</strong></p>
          )}
          <p><span>Taxable Amount</span><strong>{formatCurrency(Number(invoice?.subtotal || 0) - Number(invoice?.discountAmount || 0), currency)}</strong></p>
          <p><span>Total GST</span><strong>{formatCurrency(invoice?.taxAmount, currency)}</strong></p>
          <p className="invoice-grand-total"><span>Grand Total</span><strong>{formatCurrency(invoice?.total, currency)}</strong></p>
        </div>
      </section>

      {(profile.receiptHeader || profile.receiptFooter) && (
        <section className="invoice-notes">
          {profile.receiptHeader && <p>{profile.receiptHeader}</p>}
          {profile.receiptFooter && <p>{profile.receiptFooter}</p>}
        </section>
      )}
      {/* {invoice?.verifyUrl && (
        <p className="invoice-verification-note">
          Scan the QR code to view and verify this invoice on the Stockify
          verification page. This is a Stockify verification code, not a
          GSTN-signed e-invoice QR code.
        </p>
      )} */}
      <footer className="invoice-powered-by">Powered by Stockify AI</footer>
    </article>
  );
};
