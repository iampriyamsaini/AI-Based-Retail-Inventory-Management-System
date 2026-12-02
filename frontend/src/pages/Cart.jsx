import React, { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { CartQuantityInput } from '../components/pos/CartQuantityInput';
import { formatCurrency } from '../utils/formatters';
import {
  ShoppingCart,
  Plus,
  Minus,
  Trash2,
  AlertCircle,
  ArrowRight
} from 'lucide-react';
import { resolveAssetUrl } from '../utils/media';

// Dedicated cart page. It shares the single POS Register cart (same context
// state, calculations and quantity control) rather than maintaining its own.
export const Cart = () => {
  const { products, cart, updateCartQty, removeFromCart, clearCart, settings } = useApp();
  const navigate = useNavigate();

  const subtotal = useMemo(
    () => cart.reduce((acc, item) => acc + item.sellingPrice * item.quantity, 0),
    [cart]
  );

  // Per-rate GST breakup mirroring the POS Register (item rates, no discount).
  const taxGroups = useMemo(() => {
    const groups = {};

    cart.forEach((item) => {
      const lineTaxable = item.sellingPrice * item.quantity;
      const rate = Number(item.gstRate ?? settings.store.taxRate ?? 5);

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
  }, [cart, settings.store.taxRate]);

  const taxAmount = taxGroups.reduce((acc, group) => acc + group.taxAmount, 0);
  const finalTotal = subtotal + taxAmount;

  // Same live stock validation used by the POS Register so a restored or
  // over-quantity cart item is flagged here too.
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

  const totalUnits = cart.reduce((acc, item) => acc + item.quantity, 0);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">Sales Cart</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Items added from the Products module and the POS Register share this same cart.
          </p>
        </div>
        {cart.length > 0 && (
          <button
            onClick={clearCart}
            className="self-start sm:self-auto text-xs font-semibold text-rose-600 hover:text-rose-700"
          >
            Clear Cart
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 items-start">
        {/* Cart Items */}
        <div className="lg:col-span-2 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft p-5">
          <div className="flex items-center gap-2 pb-3 border-b border-slate-100 dark:border-slate-800">
            <ShoppingCart className="w-5 h-5 text-blue-600" />
            <h3 className="font-bold text-slate-900 dark:text-white text-base">Cart Items</h3>
            <span className="px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 text-[11px] font-bold">
              {totalUnits}
            </span>
          </div>

          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {cart.length === 0 ? (
              <div className="py-16 text-center text-slate-400 text-xs">
                <ShoppingCart className="w-10 h-10 mx-auto text-slate-300 dark:text-slate-600 mb-3" />
                Your cart is empty. Add products from the Products page or the POS Register.
                <div className="mt-4">
                  <button
                    onClick={() => navigate('/products')}
                    className="px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl"
                  >
                    Browse Products
                  </button>
                </div>
              </div>
            ) : (
              cart.map((item) => {
                const liveProduct = products.find(p => p.id === item.productId);
                const liveStock = liveProduct ? Number(liveProduct.currentStock ?? 0) : Number(item.availableStock ?? 0);
                const itemError = cartValidation.itemErrors[item.productId];

                return (
                  <div key={item.productId} className="py-3 space-y-1 text-xs">
                    <div className="flex items-center gap-3">
                      <div className="w-12 h-12 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800 shrink-0 flex items-center justify-center">
                        {item.image ? (
                          <img src={resolveAssetUrl(item.image)} alt={item.name} className="w-full h-full object-contain" />
                        ) : (
                          <ShoppingCart className="w-4 h-4 text-slate-300 dark:text-slate-600" />
                        )}
                      </div>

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

                      <div className="text-right w-20">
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
        </div>

        {/* Cart Summary */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft p-5 space-y-3 text-xs">
          <h3 className="font-bold text-slate-900 dark:text-white text-base pb-3 border-b border-slate-100 dark:border-slate-800">
            Cart Summary
          </h3>

          <div className="flex items-center justify-between text-slate-500">
            <span>Subtotal ({totalUnits} items)</span>
            <span className="font-semibold text-slate-900 dark:text-white">
              {formatCurrency(subtotal, settings.store.currency)}
            </span>
          </div>

          <div className="flex items-center justify-between text-slate-500">
            <span>GST Tax</span>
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

          <button
            onClick={() => navigate('/pos')}
            disabled={cart.length === 0 || cartValidation.hasErrors}
            className="w-full py-3 bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-700 hover:to-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed text-white font-extrabold text-sm rounded-xl shadow-md transition-all flex items-center justify-center gap-2"
          >
            Proceed to Checkout
            <ArrowRight className="w-4 h-4" />
          </button>
          <p className="text-[10px] text-slate-400 text-center">
            Customer details and payment are completed on the POS Register.
          </p>
        </div>
      </div>
    </div>
  );
};
