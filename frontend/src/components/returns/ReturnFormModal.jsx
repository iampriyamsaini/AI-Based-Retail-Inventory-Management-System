import React, { useEffect, useMemo, useState } from 'react';
import { useApp } from '../../context/AppContext';
import { Modal } from '../common/Modal';
import { formatCurrency, formatDateTime } from '../../utils/formatters';
import { RotateCcw, AlertTriangle } from 'lucide-react';

const RETURN_REASONS = [
  'Damaged',
  'Defective',
  'Wrong Product',
  'Customer Changed Mind',
  'Other'
];

const PRODUCT_CONDITIONS = ['Sellable', 'Damaged'];

// Client-generated idempotency key. Replaying the exact same key (e.g. a
// double submit or a retry) returns the original return instead of creating
// a duplicate return, refund or stock adjustment.
const makeRequestId = () => {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
  } catch {
    // Fall through to the timestamped key below.
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2)}`;
};

export const ReturnFormModal = ({ isOpen, onClose, invoice = null, onCreated }) => {
  const { sales, returns, createReturn, settings } = useApp();

  const [selectedInvoice, setSelectedInvoice] = useState(invoice);
  const [lines, setLines] = useState({});
  const [notes, setNotes] = useState('');
  const [invoiceFilter, setInvoiceFilter] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [requestId, setRequestId] = useState(makeRequestId);

  // Reset the form every time it is (re)opened so a previous attempt never
  // leaks into a new return.
  useEffect(() => {
    if (isOpen) {
      setSelectedInvoice(invoice || null);
      setLines({});
      setNotes('');
      setInvoiceFilter('');
      setError('');
      setSubmitting(false);
      setRequestId(makeRequestId());
    }
  }, [isOpen, invoice]);

  // Units already returned for the selected invoice, per product.
  const returnedByProduct = useMemo(() => {
    const map = {};

    if (!selectedInvoice) return map;

    returns
      .filter(r => r.invoiceNumber === selectedInvoice.invoiceNumber)
      .forEach(r => {
        (r.items || []).forEach(item => {
          map[item.productId] = (map[item.productId] || 0) + Number(item.returnedQuantity || 0);
        });
      });

    return map;
  }, [returns, selectedInvoice]);

  const invoiceOptions = useMemo(() => {
    const needle = invoiceFilter.trim().toLowerCase();

    return sales.filter(s => {
      if (!needle) return true;
      return (
        String(s.invoiceNumber || '').toLowerCase().includes(needle) ||
        String(s.customerName || '').toLowerCase().includes(needle)
      );
    });
  }, [sales, invoiceFilter]);

  const invoiceLines = selectedInvoice?.items || [];

  const remainingFor = (item) =>
    Number(item.quantity || 0) - (returnedByProduct[item.productId] || 0);

  // Mirrors the backend refund maths: an exact proportional slice of the
  // invoice line's own post-discount taxable value and tax.
  const estimateLine = (item, quantity) => {
    const sold = Number(item.quantity || 0);
    if (!sold || quantity <= 0) return 0;

    const proportion = quantity / sold;
    const taxable = Number(item.taxableAmount ?? 0) * proportion;
    const tax = Number(item.taxAmount ?? 0) * proportion;

    return taxable + tax;
  };

  const updateLine = (productId, patch) => {
    setLines(prev => ({
      ...prev,
      [productId]: {
        quantity: '',
        reason: 'Other',
        condition: 'Sellable',
        ...prev[productId],
        ...patch
      }
    }));
  };

  const selectedLines = Object.entries(lines)
    .map(([productId, value]) => ({
      productId,
      quantity: Number(value.quantity) || 0,
      reason: value.reason || 'Other',
      condition: value.condition || 'Sellable'
    }))
    .filter(line => line.quantity > 0);

  const estimatedRefund = useMemo(() => {
    if (!selectedInvoice) return 0;

    return selectedLines.reduce((acc, line) => {
      const item = invoiceLines.find(i => i.productId === line.productId);
      return acc + (item ? estimateLine(item, line.quantity) : 0);
    }, 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lines, selectedInvoice]);

  const handleSubmit = async () => {
    setError('');

    if (!selectedInvoice) {
      setError('Select the original invoice this return belongs to.');
      return;
    }

    if (selectedLines.length === 0) {
      setError('Enter a returned quantity for at least one product.');
      return;
    }

    for (const line of selectedLines) {
      const item = invoiceLines.find(i => i.productId === line.productId);
      const remaining = item ? remainingFor(item) : 0;

      if (line.quantity > remaining + 1e-9) {
        setError(
          `Cannot return ${line.quantity} of ${item?.name || line.productId}: ` +
          `only ${remaining} unit(s) still returnable.`
        );
        return;
      }
    }

    setSubmitting(true);

    try {
      const created = await createReturn({
        invoiceNumber: selectedInvoice.invoiceNumber,
        items: selectedLines,
        notes: notes.trim(),
        requestId
      });

      if (onCreated) onCreated(created);
      onClose();
    } catch {
      // The toast has already surfaced the failure; keep the form open so the
      // user can correct it. The requestId is preserved so a retry is safe.
      setSubmitting(false);
    }
  };

  const currency = settings?.store?.currency;

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Create Sales Return"
      subtitle={
        selectedInvoice
          ? `Against invoice ${selectedInvoice.invoiceNumber}`
          : 'Link the return to the original invoice'
      }
      maxWidth="max-w-3xl"
    >
      <div className="space-y-5">
        {/* Invoice selection (only when no invoice was pre-linked) */}
        {!invoice && (
          <div className="space-y-2">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Original Invoice
            </label>
            {selectedInvoice ? (
              <div className="flex items-center justify-between gap-3 px-3 py-2 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl">
                <div className="min-w-0">
                  <span className="font-mono font-bold text-blue-600 dark:text-blue-400 text-xs">
                    {selectedInvoice.invoiceNumber}
                  </span>
                  <span className="text-[11px] text-slate-500 dark:text-slate-400 ml-2">
                    {selectedInvoice.customerName}
                  </span>
                </div>
                <button
                  onClick={() => { setSelectedInvoice(null); setLines({}); }}
                  className="text-[11px] font-semibold text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
                >
                  Change
                </button>
              </div>
            ) : (
              <>
                <input
                  type="text"
                  placeholder="Filter invoices by number or customer..."
                  value={invoiceFilter}
                  onChange={(e) => setInvoiceFilter(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500"
                />
                <select
                  value=""
                  onChange={(e) => {
                    const found = sales.find(s => s.id === e.target.value);
                    if (found) setSelectedInvoice(found);
                  }}
                  className="w-full bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
                >
                  <option value="">Select an invoice...</option>
                  {invoiceOptions.map(s => (
                    <option key={s.id} value={s.id}>
                      {s.invoiceNumber} — {s.customerName} ({formatDateTime(s.date)})
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
        )}

        {/* Return line items */}
        {selectedInvoice && (
          <div className="border border-slate-200 dark:border-slate-800 rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50/80 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">
                    <th className="py-2.5 px-3">Product</th>
                    <th className="py-2.5 px-3 text-center">Sold</th>
                    <th className="py-2.5 px-3 text-center">Returned</th>
                    <th className="py-2.5 px-3 text-center">Return Qty</th>
                    <th className="py-2.5 px-3">Reason</th>
                    <th className="py-2.5 px-3">Condition</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800 text-slate-700 dark:text-slate-300">
                  {invoiceLines.map((item) => {
                    const already = returnedByProduct[item.productId] || 0;
                    const remaining = remainingFor(item);
                    const line = lines[item.productId] || {};
                    const fullyReturned = remaining <= 1e-9;

                    return (
                      <tr key={item.productId} className={fullyReturned ? 'opacity-50' : ''}>
                        <td className="py-2.5 px-3">
                          <span className="font-semibold text-slate-900 dark:text-white block">
                            {item.name}
                          </span>
                          <span className="text-[10px] text-slate-400 font-mono">
                            {item.sku || item.productId}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-center font-bold">{item.quantity}</td>
                        <td className="py-2.5 px-3 text-center text-slate-500">{already}</td>
                        <td className="py-2.5 px-3 text-center">
                          <input
                            type="number"
                            min="0"
                            max={remaining}
                            step="1"
                            disabled={fullyReturned}
                            value={line.quantity ?? ''}
                            onChange={(e) => updateLine(item.productId, { quantity: e.target.value })}
                            className="w-20 text-center bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2 py-1 text-xs text-slate-900 dark:text-white focus:outline-none focus:border-blue-500 disabled:cursor-not-allowed"
                            placeholder="0"
                          />
                          <span className="block text-[10px] text-slate-400 mt-0.5">
                            max {remaining}
                          </span>
                        </td>
                        <td className="py-2.5 px-3">
                          <select
                            disabled={fullyReturned}
                            value={line.reason || 'Other'}
                            onChange={(e) => updateLine(item.productId, { reason: e.target.value })}
                            className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-lg px-2 py-1 focus:outline-none focus:border-blue-500 disabled:cursor-not-allowed"
                          >
                            {RETURN_REASONS.map(r => <option key={r} value={r}>{r}</option>)}
                          </select>
                        </td>
                        <td className="py-2.5 px-3">
                          <select
                            disabled={fullyReturned}
                            value={line.condition || 'Sellable'}
                            onChange={(e) => updateLine(item.productId, { condition: e.target.value })}
                            className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-lg px-2 py-1 focus:outline-none focus:border-blue-500 disabled:cursor-not-allowed"
                          >
                            {PRODUCT_CONDITIONS.map(c => <option key={c} value={c}>{c}</option>)}
                          </select>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Notes */}
        {selectedInvoice && (
          <div className="space-y-2">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Notes (optional)
            </label>
            <textarea
              rows={2}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Any additional context for this return..."
              className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500 resize-none"
            />
          </div>
        )}

        {error && (
          <div className="flex items-start gap-2 px-3 py-2 bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900 rounded-xl">
            <AlertTriangle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0 mt-0.5" />
            <span className="text-xs text-rose-700 dark:text-rose-300">{error}</span>
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 pt-3 border-t border-slate-100 dark:border-slate-800">
          <div className="text-xs">
            <span className="text-slate-400">Estimated refund: </span>
            <span className="font-bold text-slate-900 dark:text-white">
              {formatCurrency(estimatedRefund, currency)}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={onClose}
              className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl"
            >
              Cancel
            </button>
            <button
              onClick={handleSubmit}
              disabled={submitting || !selectedInvoice || selectedLines.length === 0}
              className="flex items-center gap-1.5 px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              {submitting ? 'Processing...' : 'Create Return'}
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
};
