import React, { useEffect, useMemo, useState } from 'react';
import { useApp } from '../context/AppContext';
import { returnsService } from '../services/api';
import { formatCurrency, formatDateTime, exportToCSV } from '../utils/formatters';
import { Modal } from '../components/common/Modal';
import { Badge } from '../components/common/Badge';
import { EmptyState } from '../components/common/EmptyState';
import { ReturnFormModal } from '../components/returns/ReturnFormModal';
import {
  Search,
  Filter,
  Eye,
  Download,
  Plus,
  RotateCcw,
  Clock,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  PackageCheck
} from 'lucide-react';

const REFUND_STATUS_OPTIONS = ['All', 'Pending', 'Refunded', 'Rejected'];
const RETURN_STATUS_OPTIONS = ['All', 'Pending', 'Partially Received', 'Received'];
const CONDITION_OPTIONS = ['All', 'Sellable', 'Damaged'];

const refundBadgeVariant = (status) => {
  if (status === 'Refunded') return 'success';
  if (status === 'Rejected') return 'danger';
  return 'warning';
};

const returnBadgeVariant = (status) => {
  if (status === 'Received') return 'success';
  if (status === 'Partially Received') return 'warning';
  return 'primary';
};

export const SalesReturns = () => {
  const { returns, settings, currentRole, updateRefundStatus, receiveReturn, globalSearchQuery, addToast } = useApp();

  const [search, setSearch] = useState('');
  const [selectedRefundStatus, setSelectedRefundStatus] = useState('All');
  const [selectedReturnStatus, setSelectedReturnStatus] = useState('All');
  const [selectedCondition, setSelectedCondition] = useState('All');
  const [isFormOpen, setIsFormOpen] = useState(false);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailRefreshKey, setDetailRefreshKey] = useState(0);
  const [updatingStatus, setUpdatingStatus] = useState(false);
  const [receivingId, setReceivingId] = useState(null);

  // Staff and Manager both have full access to the Sales Returns module; the
  // backend enforces the same rule so hiding a button is never the only guard.
  const canManageReturns = ['Admin', 'Manager', 'Staff'].includes(currentRole);

  const effectiveSearch = (search || globalSearchQuery).toLowerCase();

  const filteredReturns = useMemo(() => {
    return returns.filter((r) => {
      const matchSearch =
        String(r.id || '').toLowerCase().includes(effectiveSearch) ||
        String(r.invoiceNumber || '').toLowerCase().includes(effectiveSearch) ||
        String(r.customerName || '').toLowerCase().includes(effectiveSearch) ||
        String(r.customerPhone || '').includes(effectiveSearch);

      const matchRefundStatus =
        selectedRefundStatus === 'All' ||
        (r.refundStatus || 'Pending') === selectedRefundStatus;

      const matchReturnStatus =
        selectedReturnStatus === 'All' ||
        (r.status || 'Pending') === selectedReturnStatus;

      const matchCondition =
        selectedCondition === 'All' ||
        (r.items || []).some(item => item.condition === selectedCondition);

      return matchSearch && matchRefundStatus && matchReturnStatus && matchCondition;
    });
  }, [returns, effectiveSearch, selectedRefundStatus, selectedReturnStatus, selectedCondition]);

  // Summary metrics — gross returns stay separate from refunded amounts so a
  // pending refund is never counted as completed. Requested, received and
  // rejected (damaged) quantities are tracked independently.
  const summary = useMemo(() => {
    const totalRefund = returns.reduce((acc, r) => acc + Number(r.refundAmount || 0), 0);
    const pending = returns.filter(r => (r.refundStatus || 'Pending') === 'Pending');
    const refundedAmount = returns
      .filter(r => r.refundStatus === 'Refunded')
      .reduce((acc, r) => acc + Number(r.refundAmount || 0), 0);

    const sumItems = (predicate) => returns.reduce(
      (acc, r) => acc + (r.items || []).reduce((s, i) => s + (predicate(i) || 0), 0),
      0
    );

    const requestedUnits = sumItems(i => Number(i.returnedQuantity || 0));
    const receivedUnits = sumItems(i => Number(i.receivedQuantity || 0));
    const rejectedUnits = sumItems(i => Number(i.damagedQuantity || 0));

    return {
      count: returns.length,
      totalRefund,
      pendingCount: pending.length,
      pendingAmount: pending.reduce((acc, r) => acc + Number(r.refundAmount || 0), 0),
      refundedAmount,
      requestedUnits,
      receivedUnits,
      rejectedUnits
    };
  }, [returns]);

  // Refund Summary figures taken from the original invoice's stored financial
  // data. Selling/cost prices are per-unit values scaled to the returned
  // quantity, and the discount is the proportional slice already reflected in
  // the refund's taxable value (so the maths stay consistent with the refund).
  const refundBreakdown = useMemo(() => {
    const items = detail?.items || [];

    const returnedQty = (item) =>
      Number(item.returnedQuantity ?? item.soldQuantity ?? 0) || 0;

    const sellingTotal = items.reduce(
      (acc, item) =>
        acc + Number(item.sellingPrice ?? item.price ?? 0) * returnedQty(item),
      0
    );
    const costTotal = items.reduce(
      (acc, item) => acc + Number(item.costPrice ?? 0) * returnedQty(item),
      0
    );

    const taxable = Number(detail?.refundTaxable || 0);
    const discountAmount = Math.max(0, sellingTotal - taxable);

    return {
      sellingTotal: Number(sellingTotal.toFixed(2)),
      costTotal: Number(costTotal.toFixed(2)),
      discountAmount: Number(discountAmount.toFixed(2)),
      discountPercent: Number(detail?.discountPercent || 0)
    };
  }, [detail]);

  const handleExportCSV = () => {
    const exportData = returns.map(r => ({
      'Return ID': r.id,
      'Original Invoice': r.invoiceNumber,
      'Customer': r.customerName,
      'Return Date': r.date,
      'Products': (r.items || [])
        .map(i => `${i.name} (req ${i.returnedQuantity}, recv ${i.receivedQuantity || 0})`)
        .join('; '),
      'Requested Qty': r.requestedQuantity,
      'Received Qty': r.receivedQuantity,
      'Rejected Qty': r.rejectedQuantity,
      'Return Status': r.status || 'Pending',
      'Refund Taxable': r.refundTaxable,
      'Refund GST': r.refundTax,
      'Refund Amount': r.refundAmount,
      'Refund Status': r.refundStatus || 'Pending'
    }));
    exportToCSV('Stockify_Sales_Returns', exportData);
  };

  // Load the full detail (including the per-invoice return history).
  useEffect(() => {
    if (!isDetailOpen || !detail?.id) return;

    let isActive = true;

    const loadDetail = async () => {
      setDetailLoading(true);

      try {
        const response = await returnsService.getById(detail.id);
        if (isActive) setDetail(response.data);
      } catch {
        if (isActive) addToast('Unable to load return details.', 'error');
      } finally {
        if (isActive) setDetailLoading(false);
      }
    };

    loadDetail();

    return () => {
      isActive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isDetailOpen, detail?.id, detailRefreshKey]);

  const openDetail = (record) => {
    setDetail(record);
    setIsDetailOpen(true);
  };

  // One-click receipt: process the quantities and conditions already saved on
  // the return request. No second form is shown — the backend derives every
  // still-pending line from the original request, restores sellable stock and
  // files damaged units in Wastage Records. Repeating the click is a safe
  // no-op once nothing is left pending.
  const handleReceive = async (record) => {
    if (!record || receivingId) return;

    setReceivingId(record.id);

    try {
      const updated = await receiveReturn(record.id, {});

      // Re-pull the open detail so the new receipt event and statuses appear.
      if (updated && detail && updated.id === detail.id) {
        setDetailRefreshKey(k => k + 1);
      }
    } catch {
      // Toast already shown by the context action.
    } finally {
      setReceivingId(null);
    }
  };

  const handleRefundStatus = async (status) => {
    if (!detail) return;

    setUpdatingStatus(true);

    try {
      const updated = await updateRefundStatus(detail.id, status);
      setDetail(prev => ({ ...prev, ...updated }));
    } catch {
      // Toast already shown by the context action.
    } finally {
      setUpdatingStatus(false);
    }
  };

  const currency = settings?.store?.currency;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">Sales Returns</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Track customer returns, refunds and restocked inventory against original invoices
          </p>
        </div>

        <div className="flex items-center gap-2 self-start sm:self-auto">
          <button
            onClick={handleExportCSV}
            className="flex items-center gap-2 px-3.5 py-2 text-xs font-bold text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl hover:bg-slate-50 shadow-xs"
          >
            <Download className="w-3.5 h-3.5" />
            Export CSV
          </button>
          <button
            onClick={() => setIsFormOpen(true)}
            className="flex items-center gap-2 px-3.5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-sm"
          >
            <Plus className="w-3.5 h-3.5" />
            New Return
          </button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">Total Returns</span>
          <span className="text-xl font-bold text-slate-900 dark:text-white mt-1 block">{summary.count} Records</span>
        </div>
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">Total Refund Value</span>
          <span className="text-xl font-bold text-rose-600 dark:text-rose-400 mt-1 block">
            {formatCurrency(summary.totalRefund, currency)}
          </span>
        </div>
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">Pending Refunds</span>
          <span className="text-xl font-bold text-amber-600 dark:text-amber-400 mt-1 block">
            {summary.pendingCount} · {formatCurrency(summary.pendingAmount, currency)}
          </span>
        </div>
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">Units Received</span>
          <span className="text-xl font-bold text-slate-900 dark:text-white mt-1 block">
            {summary.receivedUnits} of {summary.requestedUnits} requested
          </span>
          <span className="text-[10px] text-rose-500 mt-0.5 block">{summary.rejectedUnits} rejected / damaged</span>
        </div>
      </div>

      {/* Search & Filters */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft flex flex-col md:flex-row gap-3 items-stretch md:items-center justify-between">
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="Search by return ID, invoice number or customer..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-9 pr-4 py-2 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <Filter className="w-3.5 h-3.5 text-slate-400" />
            <select
              value={selectedReturnStatus}
              onChange={(e) => setSelectedReturnStatus(e.target.value)}
              className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
            >
              {RETURN_STATUS_OPTIONS.map(s => (
                <option key={s} value={s}>{s === 'All' ? 'All Return Statuses' : s}</option>
              ))}
            </select>
          </div>

          <select
            value={selectedRefundStatus}
            onChange={(e) => setSelectedRefundStatus(e.target.value)}
            className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
          >
            {REFUND_STATUS_OPTIONS.map(s => (
              <option key={s} value={s}>{s === 'All' ? 'All Refund Statuses' : s}</option>
            ))}
          </select>

          <select
            value={selectedCondition}
            onChange={(e) => setSelectedCondition(e.target.value)}
            className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
          >
            {CONDITION_OPTIONS.map(c => (
              <option key={c} value={c}>{c === 'All' ? 'All Conditions' : c}</option>
            ))}
          </select>
        </div>
      </div>

      {/* Returns Table */}
      {filteredReturns.length === 0 ? (
        <EmptyState
          icon={RotateCcw}
          title="No sales returns found"
          description="Returns created from an invoice's detail view, or via the New Return button, will appear here."
          actionLabel="Create Return"
          onAction={() => setIsFormOpen(true)}
        />
      ) : (
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-slate-50/80 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">
                  <th className="py-3.5 px-4">Return ID</th>
                  <th className="py-3.5 px-4">Original Invoice</th>
                  <th className="py-3.5 px-4">Customer</th>
                  <th className="py-3.5 px-4">Return Date</th>
                  <th className="py-3.5 px-4">Returned Products</th>
                  <th className="py-3.5 px-4 text-right">Refund Amount</th>
                  <th className="py-3.5 px-4">Return Status</th>
                  <th className="py-3.5 px-4">Refund Status</th>
                  <th className="py-3.5 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800 text-slate-700 dark:text-slate-300">
                {filteredReturns.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50/60 dark:hover:bg-slate-800/40 transition-colors">
                    <td className="py-3 px-4 font-mono font-bold text-blue-600 dark:text-blue-400">
                      {r.id}
                    </td>
                    <td className="py-3 px-4 font-mono text-slate-500">{r.invoiceNumber}</td>
                    <td className="py-3 px-4">
                      <span className="font-semibold text-slate-900 dark:text-white block">
                        {r.customerName || 'Walk-in Customer'}
                      </span>
                      <span className="text-[10px] text-slate-400">{r.customerPhone}</span>
                    </td>
                    <td className="py-3 px-4 font-mono text-slate-500">{formatDateTime(r.date)}</td>
                    <td className="py-3 px-4">
                      <div className="flex flex-col gap-0.5">
                        {(r.items || []).map((item, idx) => (
                          <span key={`${item.productId}-${idx}`} className="text-[11px]">
                            {item.name}
                            <span className="text-slate-400">
                              {' '}· recv {item.receivedQuantity || 0}/{item.returnedQuantity}
                            </span>
                            {Number(item.damagedQuantity || 0) > 0 && (
                              <span className="ml-1 text-[9px] font-bold text-rose-500 uppercase">
                                {item.damagedQuantity} damaged
                              </span>
                            )}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="py-3 px-4 text-right font-extrabold text-slate-900 dark:text-white">
                      {formatCurrency(r.refundAmount, currency)}
                    </td>
                    <td className="py-3 px-4">
                      <Badge size="sm" variant={returnBadgeVariant(r.status)}>
                        {r.status || 'Pending'}
                      </Badge>
                    </td>
                    <td className="py-3 px-4">
                      <Badge size="sm" variant={refundBadgeVariant(r.refundStatus)}>
                        {r.refundStatus || 'Pending'}
                      </Badge>
                    </td>
                    <td className="py-3 px-4 text-right">
                      <div className="flex items-center justify-end gap-1">
                        {canManageReturns && Number(r.pendingQuantity || 0) > 1e-9 && (
                          <button
                            onClick={() => handleReceive(r)}
                            disabled={receivingId === r.id}
                            className="p-1.5 text-emerald-600 hover:bg-emerald-50 dark:hover:bg-emerald-950/60 rounded-lg transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                            title="Mark as Received / Inspect — processes the saved quantities and conditions"
                          >
                            <PackageCheck className="w-4 h-4" />
                          </button>
                        )}
                        <button
                          onClick={() => openDetail(r)}
                          className="p-1.5 text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-950/60 rounded-lg transition-colors"
                          title="View return details"
                        >
                          <Eye className="w-4 h-4" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Create Return Form */}
      <ReturnFormModal
        isOpen={isFormOpen}
        onClose={() => setIsFormOpen(false)}
      />

      {/* Return Detail Modal */}
      {detail && (
        <Modal
          isOpen={isDetailOpen}
          onClose={() => setIsDetailOpen(false)}
          title={`Return ${detail.id}`}
          subtitle={`Original invoice ${detail.invoiceNumber}`}
          maxWidth="max-w-4xl"
        >
          <div className="space-y-5">
            {/* Header summary */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Invoice ID</span>
                <span className="text-xs font-mono font-semibold text-slate-900 dark:text-white">{detail.invoiceId}</span>
              </div>
              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Invoice Number</span>
                <span className="text-xs font-mono font-semibold text-blue-600 dark:text-blue-400">{detail.invoiceNumber}</span>
              </div>
              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Customer</span>
                <span className="text-xs font-semibold text-slate-900 dark:text-white">{detail.customerName || 'Walk-in Customer'}</span>
              </div>
              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Return Date</span>
                <span className="text-xs font-mono font-semibold text-slate-900 dark:text-white">{formatDateTime(detail.date)}</span>
              </div>
            </div>

            {/* Status strip — physical return status and refund status are
                tracked independently and never conflated. */}
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 px-3 py-2.5 bg-slate-50 dark:bg-slate-800/60 rounded-xl text-xs">
              <div className="flex items-center gap-2">
                <span className="text-slate-400 font-bold uppercase tracking-wider text-[10px]">Return Status</span>
                <Badge size="sm" variant={returnBadgeVariant(detail.status)}>
                  {detail.status || 'Pending'}
                </Badge>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-slate-400 font-bold uppercase tracking-wider text-[10px]">Refund Status</span>
                <Badge size="sm" variant={refundBadgeVariant(detail.refundStatus)}>
                  {detail.refundStatus || 'Pending'}
                </Badge>
              </div>
              <div className="flex items-center gap-3 ml-auto">
                <span className="text-slate-500 dark:text-slate-400">
                  Requested <b className="text-slate-900 dark:text-white">{detail.requestedQuantity ?? 0}</b>
                </span>
                <span className="text-slate-500 dark:text-slate-400">
                  Received <b className="text-emerald-600 dark:text-emerald-400">{detail.receivedQuantity ?? 0}</b>
                </span>
                <span className="text-slate-500 dark:text-slate-400">
                  Rejected <b className="text-rose-600 dark:text-rose-400">{detail.rejectedQuantity ?? 0}</b>
                </span>
              </div>
            </div>

            {/* Returned products */}
            <div className="border border-slate-200 dark:border-slate-800 rounded-xl overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50/80 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">
                      <th className="py-2.5 px-3">Product</th>
                      <th className="py-2.5 px-3">SKU</th>
                      <th className="py-2.5 px-3 text-center">Sold</th>
                      <th className="py-2.5 px-3 text-center">Requested</th>
                      <th className="py-2.5 px-3 text-center">Received</th>
                      <th className="py-2.5 px-3 text-center">Rejected</th>
                      <th className="py-2.5 px-3">Reason</th>
                      <th className="py-2.5 px-3">Condition</th>
                      <th className="py-2.5 px-3 text-right">Refund</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800 text-slate-700 dark:text-slate-300">
                    {(detail.items || []).map((item, idx) => (
                      <tr key={`${item.productId}-${idx}`}>
                        <td className="py-2.5 px-3 font-semibold text-slate-900 dark:text-white">{item.name}</td>
                        <td className="py-2.5 px-3 font-mono text-slate-500">{item.sku || item.productId}</td>
                        <td className="py-2.5 px-3 text-center">{item.soldQuantity}</td>
                        <td className="py-2.5 px-3 text-center">{item.returnedQuantity}</td>
                        <td className="py-2.5 px-3 text-center font-bold text-emerald-600 dark:text-emerald-400">
                          {item.receivedQuantity || 0}
                          {item.receivedFromLegacyLedger && (
                            <span className="block text-[9px] font-normal text-slate-400">from ledger</span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 text-center font-bold text-rose-600 dark:text-rose-400">
                          {item.damagedQuantity || 0}
                        </td>
                        <td className="py-2.5 px-3">{item.reason}</td>
                        <td className="py-2.5 px-3">
                          <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${item.condition === 'Damaged'
                            ? 'bg-rose-50 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300'
                            : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300'
                            }`}>
                            {item.condition}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-right font-bold">
                          {formatCurrency(item.refundTotal, currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Refund breakdown */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-4 space-y-2 text-xs">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Refund Summary</span>


                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">Selling Price</span>
                  <span className="font-semibold text-slate-900 dark:text-white">{formatCurrency(refundBreakdown.sellingTotal, currency)}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">
                    Discount ({refundBreakdown.discountPercent}%)
                  </span>
                  <span className="font-semibold text-slate-900 dark:text-white">
                    {formatCurrency(refundBreakdown.discountAmount, currency)}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">Taxable Value</span>
                  <span className="font-semibold text-slate-900 dark:text-white">{formatCurrency(detail.refundTaxable, currency)}</span>
                </div>
                <div className="flex items-center justify-between">
                  {/* <span className="text-slate-500 dark:text-slate-400">GST</span> */}
                  <span className="text-slate-500 dark:text-slate-400">
                    GST ({Number(detail.refundTaxable) > 0
                      ? ((Number(detail.refundTax || 0) / Number(detail.refundTaxable)) * 100).toFixed(2)
                      : '0'}%)
                  </span>
                  <span className="font-semibold text-slate-900 dark:text-white">{formatCurrency(detail.refundTax, currency)}</span>
                </div>
                <div className="flex items-center justify-between pt-2 border-t border-slate-200 dark:border-slate-700">
                  <span className="font-bold text-slate-700 dark:text-slate-200">Total Refund</span>
                  <span className="font-extrabold text-rose-600 dark:text-rose-400">{formatCurrency(detail.refundAmount, currency)}</span>
                </div>
              </div>

              <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-4 space-y-3 text-xs">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Refund Status</span>
                <div className="flex items-center gap-2">
                  <Badge size="md" variant={refundBadgeVariant(detail.refundStatus)}>
                    {detail.refundStatus || 'Pending'}
                  </Badge>
                  {detail.refundUpdatedBy && (
                    <span className="text-[10px] text-slate-400">
                      by {detail.refundUpdatedBy}
                    </span>
                  )}
                </div>

                {detail.refundStatus === 'Refunded' && detail.refundCompletedAt && (
                  <p className="text-[10px] text-emerald-600 dark:text-emerald-400 font-semibold">
                    Refund completed {formatDateTime(detail.refundCompletedAt)} — deducted
                    from the sales figures for that date.
                  </p>
                )}

                {canManageReturns ? (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      onClick={() => handleRefundStatus('Refunded')}
                      disabled={updatingStatus || detail.refundStatus === 'Refunded'}
                      className="flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold text-white bg-emerald-600 hover:bg-emerald-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Mark Refunded
                    </button>
                    <button
                      onClick={() => handleRefundStatus('Rejected')}
                      disabled={updatingStatus || detail.refundStatus === 'Rejected'}
                      className="flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold text-white bg-rose-600 hover:bg-rose-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <XCircle className="w-3.5 h-3.5" />
                      Reject
                    </button>
                    <button
                      onClick={() => handleRefundStatus('Pending')}
                      disabled={updatingStatus || detail.refundStatus === 'Pending'}
                      className="flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <Clock className="w-3.5 h-3.5" />
                      Pending
                    </button>
                  </div>
                ) : (
                  <p className="text-[11px] text-slate-400">
                    You do not have permission to update the refund status.
                  </p>
                )}
                <p className="text-[10px] text-slate-400">
                  Refund status is independent of physical receipt and never changes
                  inventory. Revenue is only reduced once the refund is marked
                  Refunded. A rejected refund can be reconsidered later.
                </p>
              </div>
            </div>

            {/* Physical receipt & inspection */}
            <div className="bg-slate-50 dark:bg-slate-800/60 rounded-xl p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">
                  Physical Receipt &amp; Inspection
                </span>
                {canManageReturns && Number(detail.pendingQuantity || 0) > 1e-9 && (
                  <button
                    onClick={() => handleReceive(detail)}
                    disabled={receivingId === detail.id}
                    className="flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <PackageCheck className="w-3.5 h-3.5" />
                    Mark as Received / Inspect
                  </button>
                )}
              </div>

              {(detail.receipts || []).length === 0 ? (
                <p className="text-[11px] text-slate-400">
                  No products have been physically received yet. Inventory only
                  changes once a receipt is recorded here.
                </p>
              ) : (
                <div className="space-y-2">
                  {detail.receipts.map((receipt) => (
                    <div
                      key={receipt.id}
                      className="border border-slate-200 dark:border-slate-700 rounded-xl p-3 space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold text-slate-700 dark:text-slate-200">
                          {receipt.id}
                        </span>
                        <span className="text-[10px] text-slate-400">
                          {formatDateTime(receipt.date)} · by {receipt.receivedBy}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-x-4 gap-y-1">
                        {(receipt.items || []).map((item, idx) => (
                          <span key={`${item.productId}-${idx}`} className="text-[11px]">
                            {item.name}
                            <span className="text-slate-400"> × {item.quantity}</span>
                            <span className={`ml-1 text-[9px] font-bold uppercase ${item.condition === 'Damaged' ? 'text-rose-500' : 'text-emerald-600'
                              }`}>
                              {item.condition}
                            </span>
                          </span>
                        ))}
                      </div>
                      {receipt.notes && (
                        <p className="text-[10px] text-slate-400 italic">"{receipt.notes}"</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Notes */}
            {detail.notes && (
              <div className="bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-900 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-amber-600 dark:text-amber-400 block mb-1">Notes</span>
                <p className="text-xs text-amber-800 dark:text-amber-200">{detail.notes}</p>
              </div>
            )}

            {/* Return history for the invoice */}
            <div>
              <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 block mb-2">
                Return History for {detail.invoiceNumber}
              </span>
              {detailLoading ? (
                <p className="text-xs text-slate-400">Loading history...</p>
              ) : (
                <div className="space-y-2">
                  {(detail.invoiceReturns || []).map((entry, idx) => (
                    <div
                      key={`${entry.id}-${idx}`}
                      className={`flex items-center justify-between px-3 py-2 rounded-xl border text-xs ${entry.id === detail.id
                        ? 'border-blue-200 dark:border-blue-800 bg-blue-50/60 dark:bg-blue-950/30'
                        : 'border-slate-200 dark:border-slate-800'
                        }`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-slate-700 dark:text-slate-200">{entry.id}</span>
                        <span className="text-slate-400">{formatDateTime(entry.date)}</span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="font-bold text-slate-900 dark:text-white">
                          {formatCurrency(entry.refundAmount, currency)}
                        </span>
                        <Badge size="sm" variant={refundBadgeVariant(entry.refundStatus)}>
                          {entry.refundStatus}
                        </Badge>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Audit trail */}
            {(detail.history || []).length > 0 && (
              <div>
                <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 block mb-2">
                  Audit Trail
                </span>
                <div className="space-y-1.5">
                  {detail.history.map((entry, idx) => (
                    <div key={idx} className="flex items-start gap-2 text-[11px] text-slate-500 dark:text-slate-400">
                      <AlertTriangle className="w-3 h-3 mt-0.5 shrink-0 text-slate-300 dark:text-slate-600" />
                      <span>
                        <span className="font-semibold text-slate-700 dark:text-slate-200">{entry.action}</span>
                        {' '}by {entry.by}
                        {entry.at ? ` · ${formatDateTime(entry.at)}` : ''}
                        {entry.notes ? ` — "${entry.notes}"` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Footer */}
            <div className="flex items-center justify-end pt-3 border-t border-slate-100 dark:border-slate-800">
              <button
                onClick={() => setIsDetailOpen(false)}
                className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl"
              >
                Close
              </button>
            </div>
          </div>
        </Modal>
      )}

    </div>
  );
};
