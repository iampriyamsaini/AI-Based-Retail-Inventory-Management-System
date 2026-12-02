import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Modal } from './Modal';
import { Badge } from './Badge';
import { UserAvatar } from './UserAvatar';
import { useApp } from '../../context/AppContext';
import { useAuth } from '../../context/AuthContext';
import { formatCurrency, formatDate } from '../../utils/formatters';
import { resolveAssetUrl } from '../../utils/media';
import {
  Package,
  Boxes,
  Truck,
  ClipboardList,
  Receipt,
  Users,
  Edit2,
  ExternalLink,
  PackageOpen
} from 'lucide-react';

const TYPE_META = {
  product: { label: 'Product', icon: Package, color: 'text-blue-600 bg-blue-50 dark:bg-blue-950/60 dark:text-blue-300' },
  inventory: { label: 'Inventory Record', icon: Boxes, color: 'text-indigo-600 bg-indigo-50 dark:bg-indigo-950/60 dark:text-indigo-300' },
  supplier: { label: 'Supplier', icon: Truck, color: 'text-emerald-600 bg-emerald-50 dark:bg-emerald-950/60 dark:text-emerald-300' },
  purchase_order: { label: 'Purchase Order', icon: ClipboardList, color: 'text-amber-600 bg-amber-50 dark:bg-amber-950/60 dark:text-amber-300' },
  sale: { label: 'Sales Invoice', icon: Receipt, color: 'text-purple-600 bg-purple-50 dark:bg-purple-950/60 dark:text-purple-300' },
  user: { label: 'Team Member', icon: Users, color: 'text-teal-600 bg-teal-50 dark:bg-teal-950/60 dark:text-teal-300' }
};

export const GlobalSearchDetailModal = ({ result, onClose }) => {
  const navigate = useNavigate();
  const { settings } = useApp();
  const { user } = useAuth();

  if (!result) return null;

  const meta = TYPE_META[result.type] || TYPE_META.product;
  const Icon = meta.icon;
  const d = result.details || {};
  const currency = settings?.store?.currency || '₹';
  const role = user?.role;
  const canManage = role === 'Admin' || role === 'Manager';

  const handleOpenModule = () => {
    const targetRoute = result.route || '/';
    onClose();
    navigate(targetRoute, {
      state: {
        highlightId: result.id,
        searchQuery: result.title
      }
    });
  };

  const handleEdit = () => {
    onClose();
    if (result.type === 'product') {
      navigate('/products', { state: { editProductId: d.id || result.id } });
    } else if (result.type === 'supplier') {
      navigate('/suppliers', { state: { editSupplierId: d.id || result.id } });
    } else if (result.type === 'user') {
      navigate('/users', { state: { highlightId: d.id || result.id } });
    } else {
      navigate(result.route || '/');
    }
  };

  const supportsEdit =
    (result.type === 'product' && canManage) ||
    (result.type === 'supplier' && canManage);

  return (
    <Modal
      isOpen={!!result}
      onClose={onClose}
      title={result.title || meta.label}
      subtitle={`${meta.label} • ${result.section || ''}`}
      maxWidth="max-w-lg"
    >
      <div className="space-y-4 text-xs">
        {/* Header Badge */}
        <div className="flex items-center justify-between">
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg font-bold ${meta.color}`}>
            <Icon className="w-3.5 h-3.5" />
            {meta.label}
          </span>
          {d.status && <Badge size="sm">{d.status}</Badge>}
        </div>

        {/* PRODUCT DETAILS */}
        {result.type === 'product' && (
          <div className="space-y-3">
            <div className="h-36 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800 flex items-center justify-center">
              {d.image ? (
                <img
                  src={resolveAssetUrl(d.image)}
                  alt={d.name || 'Product'}
                  className="w-full h-full object-contain"
                />
              ) : (
                <PackageOpen className="w-8 h-8 text-slate-300 dark:text-slate-600" />
              )}
            </div>
            {d.description && (
              <p className="text-slate-500 dark:text-slate-400">{d.description}</p>
            )}
            <div className="grid grid-cols-2 gap-2.5">
              <DetailCell label="SKU" value={d.sku || '—'} mono />
              <DetailCell label="Category" value={d.category || '—'} />
              <DetailCell label="Selling Price" value={formatCurrency(d.sellingPrice, currency)} />
              {canManage && d.purchasePrice !== undefined && (
                <DetailCell label="Purchase Price" value={formatCurrency(d.purchasePrice, currency)} />
              )}
              <DetailCell label="Available Stock" value={`${d.currentStock ?? 0} units`} />
              <DetailCell label="Min Stock Level" value={`${d.minStockLevel ?? 0} units`} />
              <DetailCell label="GST Rate" value={`${d.gstRate ?? settings?.store?.taxRate ?? 5}%`} />
              <DetailCell label="Supplier" value={d.supplierName || 'Direct Supplier'} />
              {d.expiryDate && <DetailCell label="Expiry Date" value={formatDate(d.expiryDate)} />}
              {d.barcode && <DetailCell label="Barcode" value={d.barcode} mono />}
            </div>
          </div>
        )}

        {/* INVENTORY TRANSACTION DETAILS */}
        {result.type === 'inventory' && (
          <div className="grid grid-cols-2 gap-2.5">
            <DetailCell label="Transaction ID" value={d.id || '—'} mono />
            <DetailCell label="Type" value={d.type || '—'} />
            <DetailCell label="Product" value={d.productName || '—'} />
            <DetailCell label="SKU" value={d.sku || '—'} mono />
            <DetailCell label="Quantity Change" value={String(d.quantity ?? '—')} />
            <DetailCell label="Stock Path" value={`${d.previousStock ?? '—'} → ${d.updatedStock ?? '—'}`} mono />
            <DetailCell label="Date" value={d.date || '—'} />
            <DetailCell label="Performed By" value={d.performedBy || '—'} />
            <div className="col-span-2">
              <DetailCell label="Reason / Reference" value={d.reason || '—'} />
            </div>
          </div>
        )}

        {/* SUPPLIER DETAILS */}
        {result.type === 'supplier' && (
          <div className="grid grid-cols-2 gap-2.5">
            <DetailCell label="Supplier ID" value={d.id || '—'} mono />
            <DetailCell label="Contact Person" value={d.contactPerson || '—'} />
            <DetailCell label="Phone" value={d.phone || '—'} />
            <DetailCell label="Email" value={d.email || '—'} />
            <DetailCell label="Lead Time" value={d.leadTime ? `${d.leadTime} days` : '—'} />
            <DetailCell label="Rating" value={d.rating ? `${d.rating} / 5` : '—'} />
            {d.address && (
              <div className="col-span-2">
                <DetailCell label="Address" value={d.address} />
              </div>
            )}
            {Array.isArray(d.suppliedCategories) && d.suppliedCategories.length > 0 && (
              <div className="col-span-2">
                <DetailCell label="Supplied Categories" value={d.suppliedCategories.join(', ')} />
              </div>
            )}
          </div>
        )}

        {/* PURCHASE ORDER DETAILS */}
        {result.type === 'purchase_order' && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2.5">
              <DetailCell label="PO Number" value={d.poNumber || d.id || '—'} mono />
              <DetailCell label="Supplier" value={d.supplierName || '—'} />
              <DetailCell label="Expected Delivery" value={formatDate(d.expectedDelivery)} />
              {canManage && d.totalAmount !== undefined && (
                <DetailCell label="Total Amount" value={formatCurrency(d.totalAmount, currency)} />
              )}
            </div>
            {Array.isArray(d.items) && d.items.length > 0 && (
              <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 space-y-1.5">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">
                  Order Items ({d.items.length})
                </span>
                {d.items.map((it, idx) => (
                  <div key={idx} className="flex items-center justify-between text-[11px] text-slate-700 dark:text-slate-300">
                    <span className="truncate pr-2">{it.name || it.productId}</span>
                    <span className="font-semibold shrink-0">
                      Qty: {it.quantity} (Recv: {it.receivedQuantity || 0})
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* SALES INVOICE DETAILS */}
        {result.type === 'sale' && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2.5">
              <DetailCell label="Invoice Number" value={d.invoiceNumber || d.id || '—'} mono />
              <DetailCell label="Date" value={d.date || '—'} />
              <DetailCell label="Customer" value={d.customerName || '—'} />
              <DetailCell label="Phone" value={d.customerPhone || '—'} />
              <DetailCell label="Payment Method" value={d.paymentMethod || '—'} />
              <DetailCell label="Grand Total" value={formatCurrency(d.total, currency)} />
              <DetailCell label="Tax (GST)" value={formatCurrency(d.taxAmount, currency)} />
              <DetailCell label="Cashier" value={d.cashier || '—'} />
            </div>
            {Array.isArray(d.items) && d.items.length > 0 && (
              <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 space-y-1.5">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">
                  Billed Items ({d.items.length})
                </span>
                {d.items.map((it, idx) => (
                  <div key={idx} className="flex items-center justify-between text-[11px] text-slate-700 dark:text-slate-300">
                    <span className="truncate pr-2">{it.name}</span>
                    <span className="font-semibold shrink-0">
                      {it.quantity} x {formatCurrency(it.price, currency)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* TEAM MEMBER DETAILS */}
        {result.type === 'user' && (
          <div className="space-y-3">
            <div className="flex items-center gap-3 p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60">
              <UserAvatar name={d.fullName} avatarUrl={d.avatarUrl} sizeClass="w-11 h-11" textClass="text-sm" />
              <div className="min-w-0">
                <div className="font-bold text-sm text-slate-900 dark:text-white truncate">{d.fullName}</div>
                <div className="text-[11px] text-slate-500 truncate">{d.email}</div>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <DetailCell label="Role" value={d.role || '—'} />
              <DetailCell label="Account Status" value={d.isActive ? 'Active' : 'Inactive'} />
              <DetailCell label="Phone" value={d.phone || '—'} />
              <DetailCell label="Designation" value={d.jobDesignation || '—'} />
              <DetailCell label="Department" value={d.department || '—'} />
            </div>
          </div>
        )}

        {/* Action Buttons */}
        <div className="flex flex-wrap items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
          <button
            type="button"
            onClick={onClose}
            className="px-3.5 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl transition-colors"
          >
            Close
          </button>
          {supportsEdit && (
            <button
              type="button"
              onClick={handleEdit}
              className="flex items-center gap-1.5 px-3.5 py-2 text-xs font-bold text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/60 hover:bg-amber-100 rounded-xl transition-colors"
            >
              <Edit2 className="w-3.5 h-3.5" />
              Edit
            </button>
          )}
          <button
            type="button"
            onClick={handleOpenModule}
            className="flex items-center gap-1.5 px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-sm transition-colors"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            Open in {result.section || 'Module'}
          </button>
        </div>
      </div>
    </Modal>
  );
};

const DetailCell = ({ label, value, mono = false }) => (
  <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
    <span className="text-[10px] font-bold text-slate-500 uppercase block">{label}</span>
    <span className={`font-semibold text-slate-900 dark:text-white break-words ${mono ? 'font-mono' : ''}`}>
      {value}
    </span>
  </div>
);
