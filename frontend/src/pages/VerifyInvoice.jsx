import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { CheckCircle2, XCircle, Loader2, ShieldCheck, Store } from 'lucide-react';
import { salesService } from '../services/api';
import { formatCurrency } from '../utils/formatters';

// Public page reached by scanning the QR code printed on a Stockify invoice.
// It renders the privacy-filtered invoice summary returned by the backend
// verification endpoint. No authentication is required, but only a validly
// signed link exposes an invoice and customer details are masked.
export const VerifyInvoice = () => {
  const [searchParams] = useSearchParams();

  const business = searchParams.get('business') || '';
  const invoice = searchParams.get('invoice') || '';
  const sig = searchParams.get('sig') || '';

  const [status, setStatus] = useState('loading');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let isMounted = true;

    const run = async () => {
      if (!business || !invoice || !sig) {
        setError('This verification link is incomplete or has been altered.');
        setStatus('error');
        return;
      }

      try {
        const response = await salesService.verifyInvoice({ business, invoice, sig });

        if (isMounted) {
          setData(response.data);
          setStatus('verified');
        }
      } catch (err) {
        const detail = err.response?.data?.detail;

        if (isMounted) {
          setError(
            typeof detail === 'string'
              ? detail
              : 'This invoice could not be verified.'
          );
          setStatus('error');
        }
      }
    };

    run();

    return () => {
      isMounted = false;
    };
  }, [business, invoice, sig]);

  const currency = '₹';

  return (
    <div className="min-h-screen bg-slate-100 py-8 px-4">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-center justify-center gap-2 mb-5">
          <Store className="w-5 h-5 text-blue-600" />
          <span className="font-bold text-slate-800">Stockify AI</span>
        </div>

        {status === 'loading' && (
          <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center">
            <Loader2 className="w-7 h-7 text-blue-600 animate-spin mx-auto mb-3" />
            <p className="text-sm text-slate-500">Verifying invoice…</p>
          </div>
        )}

        {status === 'error' && (
          <div className="bg-white rounded-2xl border border-rose-200 p-8 text-center">
            <XCircle className="w-9 h-9 text-rose-500 mx-auto mb-3" />
            <h1 className="text-lg font-bold text-slate-900 mb-1">
              Invoice not verified
            </h1>
            <p className="text-xs text-slate-500">{error}</p>
          </div>
        )}

        {status === 'verified' && data && (
          <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
            <div className="flex items-center gap-3 bg-emerald-50 px-6 py-4 border-b border-emerald-100">
              <CheckCircle2 className="w-6 h-6 text-emerald-600 shrink-0" />
              <div>
                <h1 className="text-sm font-bold text-emerald-800">
                  Verified Stockify invoice
                </h1>
                <p className="text-[11px] text-emerald-700">
                  This invoice exists in the issuer's Stockify records.
                </p>
              </div>
            </div>

            <div className="p-6 space-y-6">
              <section className="grid gap-4 sm:grid-cols-2">
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wide text-slate-400 mb-1">
                    Sold By
                  </p>
                  <p className="text-sm font-bold text-slate-900">
                    {data.issuer?.name || '—'}
                  </p>
                  {data.issuer?.gstin && (
                    <p className="text-xs text-slate-600">GSTIN: {data.issuer.gstin}</p>
                  )}
                  {data.issuer?.address && (
                    <p className="text-xs text-slate-600">{data.issuer.address}</p>
                  )}
                  <p className="text-xs text-slate-600">
                    {[data.issuer?.phone, data.issuer?.email].filter(Boolean).join(' · ')}
                  </p>
                </div>

                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wide text-slate-400 mb-1">
                    Invoice
                  </p>
                  <p className="text-sm font-bold text-slate-900">
                    {data.invoice?.number || '—'}
                  </p>
                  <p className="text-xs text-slate-600">Date: {data.invoice?.date || '—'}</p>
                  <p className="text-xs text-slate-600">
                    Status: {data.invoice?.status || 'Completed'}
                  </p>
                  <p className="text-xs text-slate-600">
                    Payment: {data.invoice?.paymentMethod || '—'}
                  </p>
                </div>
              </section>

              <section className="grid gap-4 sm:grid-cols-2">
                <div className="rounded-xl bg-slate-50 border border-slate-200 p-4">
                  <p className="text-[10px] font-bold uppercase tracking-wide text-slate-400 mb-1">
                    Bill To
                  </p>
                  <p className="text-sm font-semibold text-slate-900">
                    {data.customer?.name || '—'}
                  </p>
                  <p className="text-xs text-slate-600">{data.customer?.phone || '—'}</p>
                  <p className="text-xs text-slate-600">{data.customer?.address || '—'}</p>
                </div>
                <div className="rounded-xl bg-slate-50 border border-slate-200 p-4">
                  <p className="text-[10px] font-bold uppercase tracking-wide text-slate-400 mb-1">
                    Ship To
                  </p>
                  <p className="text-sm font-semibold text-slate-900">
                    {data.customer?.name || '—'}
                  </p>
                  <p className="text-xs text-slate-600">{data.customer?.phone || '—'}</p>
                  <p className="text-xs text-slate-600">{data.customer?.address || '—'}</p>
                </div>
              </section>

              <section>
                <p className="text-[10px] font-bold uppercase tracking-wide text-slate-400 mb-2">
                  Items
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs border-collapse">
                    <thead>
                      <tr className="text-slate-500 border-b border-slate-200">
                        <th className="text-left py-2 pr-3 font-semibold">Product</th>
                        <th className="text-right py-2 px-3 font-semibold">Qty</th>
                        <th className="text-right py-2 px-3 font-semibold">Unit Price</th>
                        <th className="text-right py-2 px-3 font-semibold">Taxable</th>
                        <th className="text-right py-2 px-3 font-semibold">GST</th>
                        <th className="text-right py-2 pl-3 font-semibold">Total</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.items || []).map((item, index) => (
                        <tr key={`${item.name}-${index}`} className="border-b border-slate-100">
                          <td className="text-left py-2 pr-3 text-slate-800">
                            {item.name}
                            {item.sku ? (
                              <span className="block text-[10px] text-slate-400">SKU: {item.sku}</span>
                            ) : null}
                          </td>
                          <td className="text-right py-2 px-3 text-slate-700">{item.quantity}</td>
                          <td className="text-right py-2 px-3 text-slate-700">
                            {formatCurrency(item.unitPrice, currency)}
                          </td>
                          <td className="text-right py-2 px-3 text-slate-700">
                            {formatCurrency(item.taxableAmount, currency)}
                          </td>
                          <td className="text-right py-2 px-3 text-slate-700">
                            {formatCurrency(item.taxAmount, currency)}
                            {item.gstRate !== undefined && item.gstRate !== null ? (
                              <span className="block text-[10px] text-slate-400">{item.gstRate}%</span>
                            ) : null}
                          </td>
                          <td className="text-right py-2 pl-3 font-semibold text-slate-900">
                            {formatCurrency(item.total, currency)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="flex justify-end">
                <div className="w-full max-w-xs space-y-1 text-xs">
                  <div className="flex justify-between">
                    <span className="text-slate-500">Subtotal</span>
                    <span className="font-medium">{formatCurrency(data.totals?.subtotal, currency)}</span>
                  </div>
                  {Number(data.totals?.discountAmount) > 0 && (
                    <div className="flex justify-between">
                      <span className="text-slate-500">Discount</span>
                      <span className="font-medium">
                        −{formatCurrency(data.totals.discountAmount, currency)}
                      </span>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <span className="text-slate-500">Taxable Amount</span>
                    <span className="font-medium">
                      {formatCurrency(data.totals?.taxableAmount, currency)}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Total GST</span>
                    <span className="font-medium">{formatCurrency(data.totals?.taxAmount, currency)}</span>
                  </div>

                  {(data.totals?.taxBreakup || []).length > 0 && (
                    <div className="pt-1 space-y-0.5 border-t border-slate-100 mt-1">
                      {data.totals.taxBreakup.map((group) => (
                        <div key={group.rate} className="flex justify-between text-[11px] text-slate-500">
                          <span>GST {group.rate}%</span>
                          <span>
                            {formatCurrency(group.taxableAmount, currency)} ·{' '}
                            {formatCurrency(group.taxAmount, currency)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="flex justify-between pt-2 mt-1 border-t border-slate-300 text-sm font-bold text-slate-900">
                    <span>Grand Total</span>
                    <span>{formatCurrency(data.totals?.grandTotal, currency)}</span>
                  </div>
                </div>
              </section>
            </div>

            <div className="flex items-start gap-2 bg-slate-50 px-6 py-4 border-t border-slate-200">
              <ShieldCheck className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
              <p className="text-[11px] text-slate-500">
                {data.verificationNotice ||
                  'Stockify invoice verification code. This is not a GSTN-signed e-invoice QR code.'}
                {' '}Customer phone and address are partially hidden for privacy.
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
