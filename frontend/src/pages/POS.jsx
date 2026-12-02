import React, { useState, useMemo, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { PhoneCountryInput, validatePhoneWithCountry } from '../components/common/PhoneCountryInput';
import { formatCurrency } from '../utils/formatters';
import { Modal } from '../components/common/Modal';
import { InvoiceDocument } from '../components/common/InvoiceDocument';
import {
  ShoppingCart,
  Plus,
  Minus,
  Trash2,
  Receipt,
  CreditCard,
  Banknote,
  Smartphone,
  Printer,
  AlertCircle,
  ScanBarcode,
  PackageOpen,
  ClipboardList
} from 'lucide-react';
import { resolveAssetUrl } from '../utils/media';
import { CartQuantityInput } from '../components/pos/CartQuantityInput';

export const POS = () => {
  const { products, cart, addToCart, updateCartQty, removeFromCart, clearCart, completeSale, settings, categories, sales, addToast } = useApp();
  const { user } = useAuth();
  const navigate = useNavigate();

  // Purchase price is cost-sensitive and only shown to roles permitted to see it.
  const canSeeCost = user?.role === 'Admin' || user?.role === 'Manager';
  const canCreatePO = user?.role === 'Admin' || user?.role === 'Manager';

  const [search, setSearch] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('All');
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');
  const [customerAddress, setCustomerAddress] = useState('');
  const [selectedCountry, setSelectedCountry] = useState('IN');
  const [customerErrors, setCustomerErrors] = useState({});
  const [detailsProduct, setDetailsProduct] = useState(null);
  const [discountPercent, setDiscountPercent] = useState(0);
  // 'item' taxes each line at its product's own GST slab; a numeric value
  // overrides every line with a single cashier-selected rate.
  const [taxMode, setTaxMode] = useState('item');

  const [paymentMethod, setPaymentMethod] = useState('UPI (Google Pay / PhonePe)');

  // Completed Invoice Modal state
  const [lastInvoice, setLastInvoice] = useState(null);
  const [isReceiptOpen, setIsReceiptOpen] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);

  // Filter products for POS Grid
  const availableProducts = useMemo(() => {
    return products.filter((p) => {
      const matchSearch =
        p.name.toLowerCase().includes(search.toLowerCase()) ||
        p.sku.toLowerCase().includes(search.toLowerCase()) ||
        (p.barcode && p.barcode.includes(search));
      const matchCat =
        selectedCategory === 'All' ||
        String(p.category || '').trim().toLowerCase() === String(selectedCategory).trim().toLowerCase();
      return matchSearch && matchCat;
    });
  }, [products, search, selectedCategory]);

  // Recent customers are derived from prior sales (newest first). Matching a
  // typed phone number to one of them lets the saved address be restored.
  const customerDirectory = useMemo(() => {
    const map = new Map();

    sales.forEach((sale) => {
      const phone = sale?.customerPhone;

      if (phone && !map.has(phone)) {
        map.set(phone, sale);
      }
    });

    return map;
  }, [sales]);

  // Auto-load the saved address for a returning customer. Only fills the
  // field while it is empty so an address the cashier already typed is kept.
  useEffect(() => {
    if (!customerPhone) return;

    const validation = validatePhoneWithCountry(customerPhone, selectedCountry);

    if (!validation.isValid) return;

    const match = customerDirectory.get(validation.e164);

    if (match?.customerAddress) {
      setCustomerAddress((prev) => (prev.trim() ? prev : match.customerAddress));
    }
  }, [customerPhone, selectedCountry, customerDirectory]);

  // Cart Calculations
  const subtotal = useMemo(() => {
    return cart.reduce((acc, item) => acc + item.sellingPrice * item.quantity, 0);
  }, [cart]);

  const discountAmount = useMemo(() => {
    return (subtotal * Number(discountPercent)) / 100;
  }, [subtotal, discountPercent]);

  // Per-rate GST breakup mirroring the server's per-line calculation.
  const taxGroups = useMemo(() => {
    const discountFactor = 1 - Number(discountPercent) / 100;
    const groups = {};

    cart.forEach((item) => {
      const lineTaxable = item.sellingPrice * item.quantity * discountFactor;
      const rate = taxMode === 'item'
        ? Number(item.gstRate ?? settings.store.taxRate ?? 5)
        : Number(taxMode);

      const group = groups[rate] || { rate, taxableAmount: 0, taxAmount: 0 };
      group.taxableAmount += lineTaxable;
      group.taxAmount += Math.round(lineTaxable * rate) / 100;
      groups[rate] = group;
    });

    return Object.values(groups)
      .map((group) => ({
        rate: group.rate,
        taxableAmount: Math.round(group.taxableAmount * 100) / 100,
        taxAmount: Math.round(group.taxAmount * 100) / 100
      }))
      .sort((a, b) => a.rate - b.rate);
  }, [cart, discountPercent, taxMode, settings.store.taxRate]);

  const taxableAmount = Math.max(0, subtotal - discountAmount);
  const taxAmount = taxGroups.reduce((acc, group) => acc + group.taxAmount, 0);
  const finalTotal = taxableAmount + taxAmount;

  // Per-item live stock validation (prevents overselling & handles restored cart items)
  const cartValidation = useMemo(() => {
    const itemErrors = {};
    let hasErrors = false;

    cart.forEach((item) => {
      const liveProduct = products.find((p) => p.id === item.productId);

      if (item.isUnavailable || (products.length > 0 && !liveProduct)) {
        itemErrors[item.productId] = 'Product is no longer available in catalog. Please remove it from the cart.';
        hasErrors = true;
        return;
      }

      const liveStock = liveProduct ? Number(liveProduct.currentStock ?? 0) : Number(item.availableStock ?? 0);

      if (!Number.isInteger(item.quantity) || item.quantity <= 0) {
        itemErrors[item.productId] = 'Quantity must be a whole number greater than 0.';
        hasErrors = true;
      } else if (item.quantity > liveStock) {
        itemErrors[item.productId] = `Requested quantity exceeds available stock (${liveStock}). Please enter a quantity equal to or less than the available stock.`;
        hasErrors = true;
      }
    });

    return { itemErrors, hasErrors };
  }, [cart, products]);

  // Details modal derived stock figures
  const detailsInCartQty = detailsProduct
    ? (cart.find(c => c.productId === detailsProduct.id)?.quantity || 0)
    : 0;
  const detailsOutOfStock = detailsProduct ? detailsProduct.currentStock <= 0 : false;
  const detailsCriticalOrOut = detailsProduct
    ? Number(detailsProduct.currentStock || 0) <= Number(detailsProduct.minStockLevel || 0)
    : false;
  const detailsMaxReached = detailsProduct
    ? detailsInCartQty >= detailsProduct.currentStock
    : false;

  const handleInitiatePOFromPOS = (product) => {
    if (!canCreatePO) {
      addToast('You do not have permission to create purchase orders. Only an Admin or Manager can perform this operation.', 'error');
      return;
    }
    setDetailsProduct(null);
    navigate('/purchase-orders', {
      state: {
        preselectProductId: product.id,
        preselectSupplierId: product.supplierId || ''
      }
    });
  };

  // Handle Checkout
  const handleCheckout = async () => {
    if (cart.length === 0) return;

    // Defense in depth: the inline per-item error already blocks checkout, and
    // the button is disabled. The backend independently revalidates stock.
    if (cartValidation.hasErrors) {
      return;
    }

    // Customer name, phone and address are all mandatory; validate before any
    // request so no incomplete sale or inventory change can be created.
    const trimmedName = customerName.trim();
    const trimmedAddress = customerAddress.trim();
    const phoneValidation = validatePhoneWithCountry(customerPhone, selectedCountry);
    const errors = {};

    if (!trimmedName) {
      errors.customerName = 'Customer name is required';
    }

    if (!phoneValidation.isValid) {
      errors.customerPhone = phoneValidation.error;
    }

    // At least one address line is required.
    if (!trimmedAddress) {
      errors.customerAddress = 'Customer address is required';
    }

    if (Object.keys(errors).length > 0) {
      setCustomerErrors(errors);
      return;
    }

    setCustomerErrors({});
    setIsProcessing(true);

    try {
      const invoiceNumber = `INV-${new Date().getFullYear()}-${Math.floor(1000 + Math.random() * 9000)}`;
      const salePayload = {
        invoiceNumber,
        customerName: trimmedName,
        customerPhone: phoneValidation.e164,
        customerAddress: trimmedAddress,
        items: cart.map(item => ({
          productId: item.productId,
          name: item.name,
          quantity: item.quantity,
          price: item.sellingPrice,
          total: item.quantity * item.sellingPrice
        })),
        subtotal,
        discountPercent: Number(discountPercent),
        discountAmount,
        taxAmount,
        total: finalTotal,
        paymentMethod
      };

      // A numeric selection sends an invoice-wide GST override; the default
      // 'item' mode leaves every line on its own product slab.
      if (taxMode !== 'item') {
        salePayload.taxRate = Number(taxMode);
      }

      const result = await completeSale(salePayload);
      setLastInvoice(result);
      setIsReceiptOpen(true);
      // Reset inputs
      setCustomerName('');
      setCustomerPhone('');
      setCustomerAddress('');
      setSelectedCountry('IN');
      setDiscountPercent(0);
    } catch (err) {
      console.error('Checkout error:', err);
    } finally {
      setIsProcessing(false);
    }
  };

  const handlePrint = () => {
    window.print();
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">Point of Sale (POS)</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Rapid retail billing register with real-time stock deduction and tax invoice generation
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-500 font-medium">Terminal:</span>
          <span className="px-2.5 py-1 rounded-lg bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 font-bold text-xs">
            {settings.store.storeCode} - Register #1
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left Column: Product Selection Catalog (7 cols) */}
        <div className="lg:col-span-7 space-y-4">
          {/* Search & Category Pills */}
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft space-y-3">
            <div className="relative">
              <ScanBarcode className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Scan barcode or type item name, SKU..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="w-full pl-9 pr-4 py-2.5 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500"
              />
            </div>

            {/* Category Pills */}
            <div className="flex items-center gap-1.5 overflow-x-auto pb-1 text-xs">
              <button
                onClick={() => setSelectedCategory('All')}
                className={`px-3 py-1.5 rounded-xl font-semibold whitespace-nowrap transition-colors ${selectedCategory === 'All'
                  ? 'bg-blue-600 text-white'
                  : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200'
                  }`}
              >
                All Items
              </button>
              {categories.map((cat) => (
                <button
                  key={cat.id}
                  onClick={() => setSelectedCategory(cat.name)}
                  className={`px-3 py-1.5 rounded-xl font-semibold whitespace-nowrap transition-colors ${selectedCategory === cat.name
                    ? 'bg-blue-600 text-white'
                    : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200'
                    }`}
                >
                  {cat.name}
                </button>
              ))}
            </div>
          </div>

          {/* Product Items Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 max-h-[600px] overflow-y-auto pr-1">
            {availableProducts.length === 0 ? (
              <div className="col-span-full py-12 text-center text-xs text-slate-400">
                No matching products found.
              </div>
            ) : (
              availableProducts.map((p) => {
                const inCart = cart.find(c => c.productId === p.id);
                const cartQty = inCart ? inCart.quantity : 0;
                const isOutOfStock = p.currentStock <= 0;
                const isMaxReached = cartQty >= p.currentStock;

                return (
                  <div
                    key={p.id}
                    className={`bg-white dark:bg-slate-900 border rounded-2xl p-3 shadow-soft flex flex-col justify-between transition-all select-none ${isOutOfStock
                      ? 'opacity-50 border-slate-200 dark:border-slate-800'
                      : isMaxReached
                        ? 'border-amber-300 dark:border-amber-800'
                        : 'hover:border-blue-500 hover:shadow-md border-slate-200 dark:border-slate-800'
                      }`}
                  >
                    <div>
                      {/* Image and name open product details (never add to cart). */}
                      <div
                        role="button"
                        tabIndex={0}
                        onClick={() => setDetailsProduct(p)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setDetailsProduct(p);
                          }
                        }}
                        title="View product details"
                        className="relative h-24 rounded-xl overflow-hidden mb-2 bg-slate-100 dark:bg-slate-800 cursor-pointer"
                      >
                        {p.image ? (
                          <img src={resolveAssetUrl(p.image)} alt={p.name} className="w-full h-full object-contain" />
                        ) : (
                          <div className="w-full h-full flex items-center justify-center">
                            <PackageOpen className="w-6 h-6 text-slate-300 dark:text-slate-600" />
                          </div>
                        )}
                        <span
                          className={`absolute top-1.5 right-1.5 text-[9px] font-extrabold px-1.5 py-0.5 rounded-md text-white ${p.currentStock === 0
                            ? 'bg-rose-600'
                            : p.currentStock <= p.minStockLevel
                              ? 'bg-amber-600'
                              : 'bg-slate-900/80 backdrop-blur-sm'
                            }`}
                        >
                          {p.currentStock} in stock
                        </span>
                        {cartQty > 0 && (
                          <span className="absolute top-1.5 left-1.5 bg-blue-600 text-white text-[10px] font-bold px-1.5 py-0.5 rounded-full shadow-sm">
                            {cartQty} in cart
                          </span>
                        )}
                      </div>

                      <span
                        onClick={() => setDetailsProduct(p)}
                        className="text-[9px] font-bold text-blue-600 dark:text-blue-400 uppercase tracking-tight block truncate cursor-pointer"
                      >
                        {p.category}
                      </span>
                      <h4
                        onClick={() => setDetailsProduct(p)}
                        className="font-bold text-slate-900 dark:text-white text-xs line-clamp-2 mt-0.5 leading-snug cursor-pointer hover:text-blue-600 dark:hover:text-blue-400"
                      >
                        {p.name}
                      </h4>
                    </div>

                    <div className="mt-2.5 pt-2 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between gap-2">
                      <span className="text-xs font-extrabold text-slate-900 dark:text-white">
                        {formatCurrency(p.sellingPrice, settings.store.currency)}
                      </span>
                      <button
                        type="button"
                        onClick={() => addToCart(p)}
                        disabled={isOutOfStock || isMaxReached}
                        title={isOutOfStock ? 'Out of stock' : isMaxReached ? 'Stock limit reached' : 'Add to Cart'}
                        className={`flex items-center gap-1 px-2 py-1.5 rounded-lg text-white text-[10px] font-bold transition-colors ${isOutOfStock || isMaxReached
                          ? 'bg-slate-300 dark:bg-slate-700 cursor-not-allowed'
                          : 'bg-blue-600 hover:bg-blue-700'
                          }`}
                      >
                        <Plus className="w-3.5 h-3.5" />
                        Add to Cart
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Right Column: Billing Cart & Checkout Panel (5 cols) */}
        <div className="lg:col-span-5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft p-5 space-y-4">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <ShoppingCart className="w-5 h-5 text-blue-600" />
              <h3 className="font-bold text-slate-900 dark:text-white text-base">Current Cart</h3>
            </div>
            {cart.length > 0 && (
              <button
                onClick={clearCart}
                className="text-[11px] font-semibold text-rose-600 hover:text-rose-700"
              >
                Clear Cart
              </button>
            )}
          </div>

          {/* Customer Details Inputs (name, phone and address are mandatory).
              Customer Name is ~2-3 characters narrower than the Phone Number
              field (1fr vs 1.35fr) while both stay aligned and responsive. */}
          <div className="grid grid-cols-[1fr_1.35fr] gap-2 text-xs">
            <div>
              <label className="text-[10px] font-bold text-slate-500 uppercase block mb-1">
                Customer Name <span className="text-rose-500">*</span>
              </label>
              <input
                type="text"
                value={customerName}
                onChange={(e) => {
                  setCustomerName(e.target.value);
                  setCustomerErrors(prev => ({ ...prev, customerName: '' }));
                }}
                placeholder="Enter customer name"
                className={`w-full px-3 py-1.5 bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${customerErrors.customerName
                  ? 'border-rose-500 focus:border-rose-500'
                  : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                  }`}
              />
              {customerErrors.customerName && (
                <p className="text-[10px] text-rose-500 mt-1">{customerErrors.customerName}</p>
              )}
            </div>
            <div>
              <label className="text-[10px] font-bold text-slate-500 uppercase block mb-1">
                Phone Number <span className="text-rose-500">*</span>
              </label>
              <PhoneCountryInput
                value={customerPhone}
                onChange={(val) => {
                  setCustomerPhone(val);
                  setCustomerErrors(prev => ({ ...prev, customerPhone: '' }));
                }}
                countryCode={selectedCountry}
                onCountryChange={(code) => {
                  setSelectedCountry(code);
                  setCustomerPhone('');
                  setCustomerErrors(prev => ({ ...prev, customerPhone: '' }));
                }}
                placeholder="Enter phone number"
                hasError={!!customerErrors.customerPhone}
              />
              {customerErrors.customerPhone && (
                <p className="text-[10px] text-rose-500 mt-1">{customerErrors.customerPhone}</p>
              )}
            </div>
          </div>

          {/* Customer Address (mandatory: at least one line) */}
          <div className="text-xs">
            <label className="text-[10px] font-bold text-slate-500 uppercase block mb-1">
              Customer Address <span className="text-rose-500">*</span>
            </label>
            <textarea
              rows={2}
              value={customerAddress}
              onChange={(e) => {
                setCustomerAddress(e.target.value);
                setCustomerErrors(prev => ({ ...prev, customerAddress: '' }));
              }}
              placeholder="Street, city, state, PIN code"
              className={`w-full px-3 py-1.5 bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none resize-none ${customerErrors.customerAddress
                ? 'border-rose-500 focus:border-rose-500'
                : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
            />
            {customerErrors.customerAddress && (
              <p className="text-[10px] text-rose-500 mt-1">{customerErrors.customerAddress}</p>
            )}
          </div>

          {/* Cart Item List */}
          <div className="divide-y divide-slate-100 dark:divide-slate-800 max-h-56 overflow-y-auto pr-1">
            {cart.length === 0 ? (
              <div className="py-8 text-center text-slate-400 text-xs">
                <ShoppingCart className="w-8 h-8 mx-auto text-slate-300 dark:text-slate-600 mb-2" />
                Cart is currently empty. Use the Add to Cart button to add items.
              </div>
            ) : (
              cart.map((item) => {
                const liveProduct = products.find(p => p.id === item.productId);
                const liveStock = liveProduct ? Number(liveProduct.currentStock ?? 0) : Number(item.availableStock ?? 0);
                const itemError = cartValidation.itemErrors[item.productId];
                return (
                  <div key={item.productId} className="py-2.5 space-y-1 text-xs">
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <h5 className="font-bold text-slate-900 dark:text-white truncate">{item.name}</h5>
                        <span className="text-[10px] text-slate-400">
                          {formatCurrency(item.sellingPrice, settings.store.currency)} each • Stock: {liveStock}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() => updateCartQty(item.productId, item.quantity - 1)}
                          className="p-1 rounded bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 text-slate-600 dark:text-slate-300"
                        >
                          <Minus className="w-3 h-3" />
                        </button>
                        <CartQuantityInput
                          quantity={item.quantity}
                          hasStockError={!!itemError}
                          onCommit={(qty) => updateCartQty(item.productId, qty)}
                        />
                        <button
                          onClick={() => updateCartQty(item.productId, item.quantity + 1)}
                          disabled={item.quantity >= liveStock}
                          className="p-1 rounded bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 disabled:opacity-40 disabled:cursor-not-allowed text-slate-600 dark:text-slate-300"
                        >
                          <Plus className="w-3 h-3" />
                        </button>
                      </div>

                      <div className="text-right w-16">
                        <span className="font-bold text-slate-900 dark:text-white block">
                          {formatCurrency(item.sellingPrice * item.quantity, settings.store.currency)}
                        </span>
                      </div>

                      <button
                        onClick={() => removeFromCart(item.productId)}
                        className="p-1 text-slate-400 hover:text-rose-600"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    {itemError && (
                      <p className="text-[11px] font-medium text-rose-600 dark:text-rose-400 flex items-center gap-1">
                        <AlertCircle className="w-3 h-3 shrink-0" />
                        <span>{itemError}</span>
                      </p>
                    )}
                  </div>
                );
              })
            )}
          </div>

          {/* Pricing Calculations & Discounts */}
          <div className="pt-3 border-t border-slate-100 dark:border-slate-800 space-y-2 text-xs">
            <div className="flex items-center justify-between text-slate-500">
              <span>Subtotal ({cart.reduce((a, b) => a + b.quantity, 0)} items)</span>
              <span className="font-semibold text-slate-900 dark:text-white">
                {formatCurrency(subtotal, settings.store.currency)}
              </span>
            </div>

            <div className="flex items-center justify-between text-slate-500">
              <div className="flex items-center gap-1.5">
                <span>Discount (%)</span>
                <input
                  type="number"
                  min="0"
                  max="100"
                  value={discountPercent}
                  onChange={(e) => setDiscountPercent(Math.min(100, Math.max(0, Number(e.target.value))))}
                  className="w-12 px-1.5 py-0.5 text-center bg-slate-100 dark:bg-slate-800 rounded border border-slate-200 dark:border-slate-700"
                />
              </div>
              <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
                - {formatCurrency(discountAmount, settings.store.currency)}
              </span>
            </div>

            <div className="flex items-center justify-between text-slate-500">
              <div className="flex items-center gap-1.5">
                <span>GST Tax</span>
                <select
                  value={taxMode}
                  onChange={(e) =>
                    setTaxMode(e.target.value === 'item' ? 'item' : Number(e.target.value))
                  }
                  className="px-1.5 py-0.5 bg-slate-100 dark:bg-slate-800 rounded border border-slate-200 dark:border-slate-700"
                >
                  <option value="item">Item rates</option>
                  <option value={0}>0%</option>
                  <option value={5}>5%</option>
                  <option value={12}>12%</option>
                  <option value={18}>18%</option>
                  <option value={28}>28%</option>
                </select>
              </div>
              <span className="font-semibold text-slate-900 dark:text-white">
                + {formatCurrency(taxAmount, settings.store.currency)}
              </span>
            </div>

            {taxGroups.length > 1 && (
              <div className="pl-3 space-y-1 text-[11px] text-slate-400">
                {taxGroups.map((group) => (
                  <div key={group.rate} className="flex items-center justify-between">
                    <span>
                      GST {group.rate}% on {formatCurrency(group.taxableAmount, settings.store.currency)}
                    </span>
                    <span>+ {formatCurrency(group.taxAmount, settings.store.currency)}</span>
                  </div>
                ))}
              </div>
            )}

            <div className="pt-2 border-t border-slate-200 dark:border-slate-800 flex items-center justify-between text-sm font-extrabold text-slate-900 dark:text-white">
              <span>Final Total</span>
              <span className="text-lg text-blue-600 dark:text-blue-400">
                {formatCurrency(finalTotal, settings.store.currency)}
              </span>
            </div>
          </div>

          {/* Payment Method Selector */}
          <div>
            <label className="text-[10px] font-bold text-slate-500 uppercase block mb-1.5">
              Payment Method
            </label>
            <div className="grid grid-cols-3 gap-2 text-xs">
              {[
                { id: 'UPI (Google Pay / PhonePe)', label: 'UPI / QR', icon: Smartphone },
                { id: 'Cash', label: 'Cash', icon: Banknote },
                { id: 'Credit/Debit Card', label: 'Card', icon: CreditCard }
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setPaymentMethod(m.id)}
                  className={`flex flex-col items-center justify-center p-2 rounded-xl border text-center transition-all ${paymentMethod === m.id
                    ? 'border-blue-600 bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 font-bold'
                    : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-400 hover:bg-slate-50'
                    }`}
                >
                  <m.icon className="w-4 h-4 mb-1" />
                  <span className="text-[10px]">{m.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* Complete Sale Button */}
          <button
            onClick={handleCheckout}
            disabled={cart.length === 0 || isProcessing || cartValidation.hasErrors}
            className="w-full py-3 bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-700 hover:to-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed text-white font-extrabold text-sm rounded-xl shadow-md transition-all active:scale-98 flex items-center justify-center gap-2"
          >
            <Receipt className="w-4 h-4" />
            {isProcessing ? 'Processing Transaction...' : `Complete Sale • ${formatCurrency(finalTotal, settings.store.currency)}`}
          </button>
        </div>
      </div>

      {/* Product Details Modal (opened from the image/name; adds only via its button) */}
      {detailsProduct && (
        <Modal
          isOpen={!!detailsProduct}
          onClose={() => setDetailsProduct(null)}
          title="Product Details"
          subtitle={detailsProduct.name}
          maxWidth="max-w-lg"
        >
          <div className="space-y-4 text-xs">
            <div className="h-40 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800 flex items-center justify-center">
              {detailsProduct.image ? (
                <img
                  src={resolveAssetUrl(detailsProduct.image)}
                  alt={detailsProduct.name}
                  className="w-full h-full object-contain"
                />
              ) : (
                <PackageOpen className="w-8 h-8 text-slate-300 dark:text-slate-600" />
              )}
            </div>

            <div>
              <span className="text-[10px] font-bold text-blue-600 dark:text-blue-400 uppercase tracking-tight">
                {detailsProduct.category}
              </span>
              <h3 className="text-base font-bold text-slate-900 dark:text-white mt-0.5">
                {detailsProduct.name}
              </h3>
              {detailsProduct.description && (
                <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
                  {detailsProduct.description}
                </p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">SKU</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.sku || '—'}
                </span>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Barcode</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.barcode || '—'}
                </span>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Available Stock</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.currentStock} units
                </span>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Reorder Level</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.minStockLevel} units
                </span>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Selling Price</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {formatCurrency(detailsProduct.sellingPrice, settings.store.currency)}
                </span>
              </div>
              {canSeeCost && (
                <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                  <span className="text-[10px] font-bold text-slate-500 uppercase block">Purchase Price</span>
                  <span className="font-semibold text-slate-900 dark:text-white">
                    {formatCurrency(detailsProduct.purchasePrice, settings.store.currency)}
                  </span>
                </div>
              )}
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">GST Rate</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.gstRate ?? settings.store.taxRate ?? 5}%
                </span>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60">
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Supplier</span>
                <span className="font-semibold text-slate-900 dark:text-white">
                  {detailsProduct.supplierName || 'Direct Supplier'}
                </span>
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
              <div>
                <span className="text-[10px] font-bold text-slate-500 uppercase block">Price</span>
                <span className="text-lg font-extrabold text-slate-900 dark:text-white">
                  {formatCurrency(detailsProduct.sellingPrice, settings.store.currency)}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {detailsCriticalOrOut && (
                  <button
                    type="button"
                    onClick={() => handleInitiatePOFromPOS(detailsProduct)}
                    title={canCreatePO ? 'Create Purchase Order for this product' : 'Admin or Manager permission required'}
                    className={`flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold transition-colors ${
                      canCreatePO
                        ? 'bg-amber-600 hover:bg-amber-700 text-white'
                        : 'bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 hover:bg-slate-200 dark:hover:bg-slate-700'
                    }`}
                  >
                    <ClipboardList className="w-4 h-4" />
                    Create Purchase Order
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    addToCart(detailsProduct);
                    setDetailsProduct(null);
                  }}
                  disabled={detailsOutOfStock || detailsMaxReached}
                  className={`flex items-center gap-1.5 px-4 py-2 rounded-xl text-white text-xs font-bold transition-colors ${detailsOutOfStock || detailsMaxReached
                    ? 'bg-slate-300 dark:bg-slate-700 cursor-not-allowed'
                    : 'bg-blue-600 hover:bg-blue-700'
                    }`}
                >
                  <Plus className="w-4 h-4" />
                  Add to Cart
                </button>
              </div>
            </div>
          </div>
        </Modal>
      )}

      {/* Printable Receipt Modal */}
      {lastInvoice && (
        <Modal
          isOpen={isReceiptOpen}
          onClose={() => setIsReceiptOpen(false)}
          title="Tax Invoice Generated"
          subtitle={`Invoice #${lastInvoice.invoiceNumber} recorded successfully`}
          maxWidth="max-w-5xl"
        >
          <InvoiceDocument invoice={lastInvoice} storeProfile={settings.store} />

          <div className="print:hidden mt-6 flex items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
            <button
              onClick={() => setIsReceiptOpen(false)}
              className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl"
            >
              Close
            </button>
            <button
              onClick={handlePrint}
              className="flex items-center gap-1.5 px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-sm"
            >
              <Printer className="w-3.5 h-3.5" />
              Print Receipt
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
};
