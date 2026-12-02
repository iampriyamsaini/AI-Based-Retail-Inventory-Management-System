import React, { createContext, useContext, useState, useEffect, useLayoutEffect, useMemo } from 'react';
import { initializeStorage, storageService } from '../services/storage';

import {
  productService,
  supplierService,
  inventoryService,
  salesService,
  returnsService,
  purchaseOrderService,
  alertService,
  wastageService,
  settingsService,
  storeSettingsService,
  monthlyTargetService,
  categoriesService,
  analyticsService
} from '../services/api';

import { useAuth } from './AuthContext';
import { normalizeTheme, nextTheme } from '../utils/theme';

const AppContext = createContext(null);

// Display-only helper: category options are always shown A–Z (case-insensitive)
// regardless of creation/modified time or backend order. It returns a new array
// and never mutates the stored records.
const sortCategoriesByName = (list) => (
  Array.isArray(list)
    ? [...list].sort((a, b) => (
        String(a?.name ?? '')
          .toLowerCase()
          .localeCompare(String(b?.name ?? '').toLowerCase())
      ))
    : []
);


export const AppProvider = ({ children }) => {
  const { user, authLoading, updateTheme } = useAuth();

  // 1. Initialize Storage once
  useEffect(() => {
    initializeStorage();
  }, []);

  // 2. Theme Management (Light / Dark)
  //
  // The theme is an INDIVIDUAL user preference loaded from the authenticated
  // user's own profile and saved back to their own account via PUT /auth/me.
  // It is NEVER read from a single shared localStorage key: that previously
  // leaked one account's theme into any other account signing in on the same
  // browser (including within the same business).
  //
  // AppProvider only mounts once authentication has been established, so the
  // authenticated user's saved theme is already known before the signed-in app
  // is first displayed -- avoiding an incorrect-theme flash.
  const [theme, setTheme] = useState(() => normalizeTheme(user?.theme));

  // Reload the saved theme whenever a DIFFERENT account becomes the active
  // user. Including the stored theme keeps the local state in sync after a
  // successful save, while depending on the user id means a same-account
  // profile refresh (e.g. editing the profile) never resets the selection.
  useEffect(() => {
    setTheme(normalizeTheme(user?.theme));
  }, [user?.id, user?.theme]);

  // Reflect the active theme on <html>. A layout effect applies it before the
  // browser paints, so a user whose saved theme is Dark never sees a light
  // flash on refresh / login.
  useLayoutEffect(() => {
    const root = document.documentElement;

    if (theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
  }, [theme]);

  // On logout the provider unmounts; clear the in-memory theme styling so the
  // next sign-in starts from the newly authenticated account's own preference.
  useEffect(() => () => {
    document.documentElement.classList.remove('dark');
  }, []);

  const toggleTheme = () => {
    const next = nextTheme(theme);

    setTheme(next);

    // Persist against THIS authenticated user only. The backend derives the
    // account from the bearer token, so a failed save can never overwrite
    // another user's preference -- it simply leaves this user's stored value
    // unchanged.
    if (typeof updateTheme === 'function') {
      updateTheme(next).catch(() => {});
    }
  };

  // 3. Actual authenticated user role
  const currentRole = user?.role || null;

  // 4. Global Search
  const [globalSearchQuery, setGlobalSearchQuery] = useState('');

  // 5. Toast System
  const [toasts, setToasts] = useState([]);

  const addToast = (message, type = 'success') => {
    const id = Date.now() + Math.random();
    setToasts(prev => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.id !== id));
    }, 4000);
  };

  const removeToast = (id) => {
    setToasts(prev => prev.filter(t => t.id !== id));
  };













  // 6. Data Entities
  const [products, setProducts] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [transactions, setTransactions] = useState([]);
  const [sales, setSales] = useState([]);
  const [returns, setReturns] = useState([]);
  const [purchaseOrders, setPurchaseOrders] = useState([]);
  const [alerts, setAlerts] = useState(() => storageService.getAlerts());
  const [wastageRecords, setWastageRecords] = useState([]);
  const [settings, setSettings] = useState(() => storageService.getSettings());
  const [monthlyTargets, setMonthlyTargets] = useState({});
  const [categories, setCategories] = useState([]);
  // Refund-adjusted sales (Gross / Completed Refunds / Net Sales per period).
  // Computed server-side so the Dashboard and Sales Analytics always agree.
  const [salesSummary, setSalesSummary] = useState(null);















  // Load backend data only after authentication
  useEffect(() => {
    let isActive = true;

    const loadData = async () => {
      // Wait until session restoration is complete
      if (authLoading) return;

      // Clear previous user's data after logout
      if (!user) {
        setProducts([]);
        setSuppliers([]);
        setTransactions([]);
        setSales([]);
        setReturns([]);
        setPurchaseOrders([]);
        setAlerts([]);
        setWastageRecords([]);
        setMonthlyTargets({});
        setCategories([]);
        setSalesSummary(null);
        return;
      }

      const canManageTargets = ['Admin', 'Manager'].includes(user.role);

      try {
        const [
          productsResponse,
          suppliersResponse,
          transactionsResponse,
          salesResponse,
          returnsResponse,
          purchaseOrdersResponse,
          alertsResponse,
          salesSummaryResponse
        ] = await Promise.all([
          productService.getAll(),
          supplierService.getAll(),
          inventoryService.getTransactions(),
          salesService.getAll(),
          returnsService.getAll(),
          purchaseOrderService.getAll(),
          alertService.getAll(),
          analyticsService.getSalesSummary()
        ]);

        if (!isActive) return;

        setProducts(productsResponse.data);
        setSuppliers(suppliersResponse.data);
        setTransactions(transactionsResponse.data);
        setSales(salesResponse.data);
        setReturns(returnsResponse.data);
        setPurchaseOrders(purchaseOrdersResponse.data);
        setAlerts(alertsResponse.data);
        setSalesSummary(salesSummaryResponse.data);

        console.log('Backend data loaded successfully.');
      } catch (error) {
        if (isActive) {
          console.error('Failed to load data from MongoDB:', error);
          addToast('Unable to load data from server.', 'error');
        }
      }

      // Expiry & Wastage is fully accessible to Admin, Manager and Staff.
      try {
        const wastageResponse = await wastageService.getAll();

        if (!isActive) return;

        setWastageRecords(wastageResponse.data);
      } catch (error) {
        if (isActive) {
          console.error('Failed to load wastage records:', error);
        }
      }

      // Monthly targets remain owner/manager-level business information.
      if (canManageTargets) {
        try {
          const targetsResponse = await monthlyTargetService.getAll();

          if (!isActive) return;

          setMonthlyTargets(targetsResponse.data.monthlyTargets || {});
        } catch (error) {
          if (isActive) {
            console.error('Failed to load monthly targets:', error);
          }
        }
      } else {
        setMonthlyTargets({});
      }

      // Load the real, business-scoped store profile and current user identity
      try {
        const storeSettingsResponse = await storeSettingsService.get();

        if (!isActive) return;

        setSettings(prev => ({
          ...prev,
          store: {
            ...prev.store,
            ...storeSettingsResponse.data
          },
          currentUser: {
            ...prev.currentUser,
            id: user.id,
            name: user.fullName || '',
            email: user.email || '',
            role: user.role || '',
            phone: user.phone || '',
            designation: user.jobDesignation || '',
            department: user.department || '',
            avatar: user.avatarUrl || '',
            avatarUrl: user.avatarUrl || ''
          }
        }));
      } catch (error) {
        if (isActive) {
          console.error('Failed to load store settings:', error);
        }
      }

      // Load business-scoped product categories (shared across modules)
      try {
        const categoriesResponse = await categoriesService.getAll();

        if (isActive) {
          setCategories(sortCategoriesByName(categoriesResponse.data));
        }
      } catch (error) {
        if (isActive) {
          console.error('Failed to load categories:', error);
        }
      }
    };

    loadData();

    return () => {
      isActive = false;
    };
  }, [authLoading, user?.id, user?.role]);









  // 7. POS Cart State (persisted per authenticated user & business)
  const getCartStorageKey = (u) =>
    u?.id && u?.businessId ? `stockify_pos_cart_${u.businessId}_${u.id}` : null;

  const [cart, setCart] = useState([]);
  // The storage key whose saved cart has already been loaded into React state.
  // Saving is skipped until this matches the active key so a freshly mounted
  // (or React StrictMode-remounted) effect can never wipe the saved cart
  // before hydration has completed.
  const [hydratedCartKey, setHydratedCartKey] = useState(null);

  // Restore persisted cart when user/business changes (after authLoading resolves)
  useEffect(() => {
    if (authLoading) return;

    const key = getCartStorageKey(user);
    if (!key) {
      setCart([]);
      setHydratedCartKey(null);
      return;
    }

    try {
      const raw = localStorage.getItem(key);
      const parsed = raw ? JSON.parse(raw) : [];
      setCart(Array.isArray(parsed) ? parsed : []);
    } catch {
      setCart([]);
    }
    setHydratedCartKey(key);
  }, [authLoading, user?.id, user?.businessId]);

  // Persist cart changes only once the active key has been hydrated
  useEffect(() => {
    const key = getCartStorageKey(user);
    if (!key || hydratedCartKey !== key) return;

    try {
      if (cart.length === 0) {
        localStorage.removeItem(key);
      } else {
        localStorage.setItem(key, JSON.stringify(cart));
      }
    } catch {
      // Ignore storage quota errors
    }
  }, [cart, hydratedCartKey, user?.id, user?.businessId]);

  // Revalidate restored/active cart items against live product catalog
  useEffect(() => {
    if (!user || products.length === 0 || cart.length === 0) return;

    let changed = false;
    const nextCart = cart.map((item) => {
      const live = products.find((p) => p.id === item.productId);
      if (!live) {
        if (!item.isUnavailable) {
          changed = true;
          return { ...item, isUnavailable: true, availableStock: 0 };
        }
        return item;
      }

      const nextPrice = Number(live.sellingPrice ?? item.sellingPrice);
      const nextStock = Number(live.currentStock ?? 0);
      const nextGst = live.gstRate;

      if (
        item.isUnavailable ||
        item.sellingPrice !== nextPrice ||
        item.availableStock !== nextStock ||
        item.gstRate !== nextGst ||
        item.name !== live.name ||
        item.image !== live.image
      ) {
        changed = true;
        return {
          ...item,
          isUnavailable: false,
          name: live.name,
          sku: live.sku,
          sellingPrice: nextPrice,
          purchasePrice: live.purchasePrice,
          total: item.quantity * nextPrice,
          availableStock: nextStock,
          gstRate: nextGst,
          image: live.image
        };
      }
      return item;
    });

    if (changed) {
      setCart(nextCart);
    }
  }, [products, user?.id]);

  const addToCart = (product) => {
    const currentInCart = cart.find(item => item.productId === product.id);
    const existingQty = currentInCart ? currentInCart.quantity : 0;

    if (existingQty + 1 > product.currentStock) {
      addToast(`Cannot add more. Only ${product.currentStock} units in stock!`, 'warning');
      return false;
    }

    if (currentInCart) {
      setCart(prev =>
        prev.map(item =>
          item.productId === product.id
            ? {
                ...item,
                quantity: item.quantity + 1,
                total: (item.quantity + 1) * item.sellingPrice,
                availableStock: product.currentStock,
                isUnavailable: false
              }
            : item
        )
      );
    } else {
      setCart(prev => [
        ...prev,
        {
          productId: product.id,
          name: product.name,
          sku: product.sku,
          sellingPrice: product.sellingPrice,
          purchasePrice: product.purchasePrice,
          quantity: 1,
          total: product.sellingPrice,
          availableStock: product.currentStock,
          gstRate: product.gstRate,
          image: product.image,
          isUnavailable: false
        }
      ]);
    }
    addToast(`Added "${product.name.slice(0, 22)}..." to cart`, 'success');
    return true;
  };

  const updateCartQty = (productId, newQty) => {
    const p = products.find(prod => prod.id === productId);
    const maxStock = p ? Number(p.currentStock ?? 0) : 0;

    if (newQty <= 0) {
      removeFromCart(productId);
      return;
    }

    // Never silently clamp to maxStock: the entered quantity is preserved so
    // the POS page can show a single inline error and block checkout until it
    // is corrected. No duplicate toast is raised here.
    setCart(prev =>
      prev.map(item =>
        item.productId === productId
          ? {
              ...item,
              quantity: newQty,
              total: newQty * item.sellingPrice,
              availableStock: p ? maxStock : item.availableStock
            }
          : item
      )
    );
  };

  const removeFromCart = (productId) => {
    setCart(prev => prev.filter(item => item.productId !== productId));
  };

  const clearCart = () => {
    setCart([]);
    const key = getCartStorageKey(user);
    if (key) {
      try {
        localStorage.removeItem(key);
      } catch {
        // Ignore storage error
      }
    }
  };

  // 8. CRUD Actions & Stock Updates

  const refreshCategories = async () => {
    try {
      const catRes = await categoriesService.getAll();
      if (Array.isArray(catRes.data)) {
        setCategories(sortCategoriesByName(catRes.data));
      }
    } catch {
      // Ignore secondary category refresh error
    }
  };

  // Product Actions
  const addProduct = async (productData) => {
    try {
      const res = await productService.create(productData);
      setProducts(prev => [res.data, ...prev]);
      await refreshCategories();
      addToast(`Product "${res.data.name}" created successfully.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to create product', 'error');
      throw err;
    }
  };

  const updateProduct = async (id, updates) => {
    try {
      const res = await productService.update(id, updates);
      setProducts(prev => prev.map(p => (p.id === id ? res.data : p)));
      await refreshCategories();
      addToast(`Product "${res.data.name}" updated successfully.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to update product', 'error');
      throw err;
    }
  };

  const deleteProduct = async (id) => {
    try {
      const res = await productService.delete(id);
      setProducts(prev => prev.filter(p => p.id !== id));
      if (res?.data?.removedCategory) {
        await refreshCategories();
      }
      addToast('Product removed successfully.', 'info');
    } catch (err) {
      addToast(err.message || 'Failed to delete product', 'error');
      throw err;
    }
  };

  // Supplier Actions
  const addSupplier = async (supplierData) => {
    try {
      const res = await supplierService.create(supplierData);
      setSuppliers(prev => [...prev, res.data]);
      addToast(`Supplier "${res.data.name}" added.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to add supplier', 'error');
      throw err;
    }
  };

  const updateSupplier = async (id, updates) => {
    try {
      const res = await supplierService.update(id, updates);
      setSuppliers(prev => prev.map(s => (s.id === id ? res.data : s)));
      addToast(`Supplier "${res.data.name}" updated.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to update supplier', 'error');
      throw err;
    }
  };

  const deleteSupplier = async (id) => {
    try {
      await supplierService.delete(id);
      setSuppliers(prev => prev.filter(s => s.id !== id));
      addToast('Supplier deleted.', 'info');
    } catch (err) {
      addToast(err.message || 'Failed to delete supplier', 'error');
      throw err;
    }
  };

  // Inventory Stock Mutations
  const performStockIn = async ({ productId, quantity, reason }) => {
    try {
      const res = await inventoryService.stockIn({
        productId,
        quantity,
        reason,
        performedBy: `${currentRole} (${user?.fullName || 'Unknown'})`
      });

      const [productsResponse, transactionsResponse] = await Promise.all([
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      addToast(`Stock In: +${quantity} units recorded for ${res.data.product.name}.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to record Stock In', 'error');
      throw err;
    }
  };

  const performStockOut = async ({ productId, quantity, reason }) => {
    try {
      const res = await inventoryService.stockOut({
        productId,
        quantity,
        reason,
        performedBy: `${currentRole} (${user?.fullName || 'Unknown'})`
      });

      const [productsResponse, transactionsResponse] = await Promise.all([
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      addToast(`Stock Out: -${quantity} units recorded for ${res.data.product.name}.`, 'info');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to record Stock Out', 'error');
      throw err;
    }
  };

  const performStockAdjustment = async ({ productId, updatedQuantity, reason }) => {
    try {
      const res = await inventoryService.stockAdjustment({
        productId,
        updatedQuantity,
        reason,
        performedBy: `${currentRole} (${user?.fullName || 'Unknown'})`
      });

      const [productsResponse, transactionsResponse] = await Promise.all([
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      addToast(`Stock adjusted for ${res.data.product.name} to ${updatedQuantity} units.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to adjust stock', 'error');
      throw err;
    }
  };

  // POS Sale Completion

  const completeSale = async (salePayload) => {
    let saleResponse;

    try {
      saleResponse = await salesService.createSale(salePayload);
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to complete sale',
        'error'
      );
      throw err;
    }

    // Backend has confirmed the sale. Clear the cart immediately.
    clearCart();

    try {
      const [salesResponse, productsResponse, transactionsResponse] = await Promise.all([
        salesService.getAll(),
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setSales(salesResponse.data);
      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      await refreshSalesSummary();

      addToast(`Sale #${saleResponse.data.invoiceNumber} completed successfully!`, 'success');
    } catch (refreshError) {
      console.error('Sale completed, but data refresh failed:', refreshError);

      addToast(
        'Sale completed successfully, but data refresh failed. Please reload the page.',
        'warning'
      );
    }

    return saleResponse.data;
  };





  // Sales Return Operations

  // Re-pull the refund-adjusted sales figures. Called after any action that
  // changes gross sales, completed refunds or wastage so the Dashboard and
  // Sales Analytics stay in step.
  const refreshSalesSummary = async () => {
    try {
      const response = await analyticsService.getSalesSummary();
      setSalesSummary(response.data);
    } catch (error) {
      console.error('Failed to refresh the sales summary:', error);
    }
  };

  const createReturn = async (returnPayload) => {
    let returnResponse;

    try {
      returnResponse = await returnsService.createReturn(returnPayload);
    } catch (err) {
      const detail = err.response?.data?.detail;
      addToast(
        typeof detail === 'string'
          ? detail
          : detail?.[0]?.msg || err.message || 'Failed to create return',
        'error'
      );
      throw err;
    }

    // Refresh the entities a return can change: the return ledger, the
    // affected product stock levels and the stock movement transactions.
    try {
      const [returnsResponse, productsResponse, transactionsResponse] = await Promise.all([
        returnsService.getAll(),
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setReturns(returnsResponse.data);
      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      addToast(`Return ${returnResponse.data.id} recorded successfully.`, 'success');
    } catch (refreshError) {
      console.error('Return created, but data refresh failed:', refreshError);
      addToast('Return recorded, but data refresh failed. Please reload the page.', 'warning');
    }

    return returnResponse.data;
  };

  // Physical receipt + inspection. Inventory only moves here: sellable units
  // are added back, damaged units are sent to Wastage Records.
  const receiveReturn = async (returnId, payload) => {
    let receiptResponse;

    try {
      receiptResponse = await returnsService.receiveReturn(returnId, payload);
    } catch (err) {
      const detail = err.response?.data?.detail;
      addToast(
        typeof detail === 'string'
          ? detail
          : detail?.[0]?.msg || err.message || 'Failed to record received products',
        'error'
      );
      throw err;
    }

    try {
      const canReadWastage = ['Admin', 'Manager', 'Staff'].includes(currentRole);

      const requests = [
        returnsService.getAll(),
        productService.getAll(),
        inventoryService.getTransactions()
      ];

      if (canReadWastage) {
        requests.push(wastageService.getAll());
      }

      const results = await Promise.all(requests);

      setReturns(results[0].data);
      setProducts(results[1].data);
      setTransactions(results[2].data);

      if (canReadWastage && results[3]) {
        setWastageRecords(results[3].data);
      }

      await refreshSalesSummary();

      addToast(`Received products for ${returnId} recorded successfully.`, 'success');
    } catch (refreshError) {
      console.error('Return received, but data refresh failed:', refreshError);
      addToast('Return received, but data refresh failed. Please reload the page.', 'warning');
    }

    return receiptResponse.data;
  };

  const updateRefundStatus = async (returnId, refundStatus, notes) => {
    try {
      const res = await returnsService.updateRefundStatus(returnId, refundStatus, notes);

      setReturns(prev => prev.map(r => (r.id === returnId ? res.data : r)));

      // Completing (or reverting) a refund changes Net Sales for its period.
      await refreshSalesSummary();

      addToast(`Refund for ${returnId} marked as ${refundStatus}.`, 'info');
      return res.data;
    } catch (err) {
      const detail = err.response?.data?.detail;
      addToast(
        typeof detail === 'string'
          ? detail
          : detail?.[0]?.msg || err.message || 'Failed to update refund status',
        'error'
      );
      throw err;
    }
  };




  // Purchase Order Operations
  const createPurchaseOrder = async (poData) => {
    try {
      const res = await purchaseOrderService.create(poData);
      const ordersResponse = await purchaseOrderService.getAll();

      setPurchaseOrders(ordersResponse.data);
      addToast(`Purchase Order ${res.data.poNumber} created.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.response?.data?.detail || err.message || 'Failed to create PO', 'error');
      throw err;
    }
  };

  const updatePOStatus = async (id, status) => {
    try {
      const res = await purchaseOrderService.updateStatus(id, status);
      const ordersResponse = await purchaseOrderService.getAll();

      setPurchaseOrders(ordersResponse.data);
      addToast(`PO ${res.data.poNumber} marked as ${status}.`, 'info');
      return res.data;
    } catch (err) {
      addToast(err.response?.data?.detail || err.message || 'Failed to update PO status', 'error');
      throw err;
    }
  };

  const receivePOItems = async (poId, receivedQuantities, manualItemResolutions = {}) => {
    try {
      const res = await purchaseOrderService.receiveItems(
        poId,
        receivedQuantities,
        manualItemResolutions
      );

      const [
        ordersResponse,
        productsResponse,
        transactionsResponse
      ] = await Promise.all([
        purchaseOrderService.getAll(),
        productService.getAll(),
        inventoryService.getTransactions()
      ]);

      setPurchaseOrders(ordersResponse.data);
      setProducts(productsResponse.data);
      setTransactions(transactionsResponse.data);

      addToast(`Stock received and added to inventory from PO ${res.data.poNumber}.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.response?.data?.detail || err.message || 'Failed to receive PO stock', 'error');
      throw err;
    }
  };







  // Alert Resolution
  const resolveAlert = async (id) => {
    try {
      await alertService.resolve(id);

      const response = await alertService.getAll();
      setAlerts(response.data);

      addToast('Alert marked as resolved.', 'success');
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to resolve alert',
        'error'
      );
    }
  };


  // Expiry Wastage Action
  const recordWastage = async (wastageData) => {
    try {
      const res = await wastageService.record(wastageData);

      const { wastage, product, transaction } = res.data;

      setProducts(prev =>
        prev.map(p => p.id === product.id ? product : p)
      );

      setTransactions(prev => [transaction, ...prev]);

      setWastageRecords(prev => [wastage, ...prev]);

      addToast('Wastage record saved. Stock updated.', 'info');

      return wastage;
    } catch (err) {
      addToast(err.message || 'Failed to record wastage', 'error');
      throw err;
    }
  };

  const updateWastage = async (id, updates) => {
    try {
      const res = await wastageService.update(id, updates);

      const { wastage, product, transaction } = res.data;

      if (product) {
        setProducts(prev => prev.map(p => (p.id === product.id ? product : p)));
      }

      if (transaction) {
        setTransactions(prev => [transaction, ...prev]);
      }

      setWastageRecords(prev => prev.map(w => (w.id === id ? wastage : w)));

      addToast('Wastage record updated. Stock adjusted.', 'info');

      return wastage;
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to update wastage record',
        'error'
      );
      throw err;
    }
  };

  const deleteWastage = async (id) => {
    try {
      const res = await wastageService.remove(id);

      const { product, transaction } = res.data;

      if (product) {
        setProducts(prev => prev.map(p => (p.id === product.id ? product : p)));
      }

      if (transaction) {
        setTransactions(prev => [transaction, ...prev]);
      }

      setWastageRecords(prev => prev.filter(w => w.id !== id));

      addToast('Wastage record deleted. Stock restored.', 'info');

      return true;
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to delete wastage record',
        'error'
      );
      throw err;
    }
  };


  // Settings
  const updateSettings = async (newSettings) => {
    try {
      await settingsService.updateSettings(newSettings);
      setSettings(newSettings);
      addToast('Settings updated successfully.', 'success');
      return true;
    } catch (err) {
      addToast(err.message || 'Failed to update settings', 'error');
      return false;
    }
  };



  const updateStoreTaxRate = async (taxRate) => {
    try {
      const response = await storeSettingsService.update(taxRate);

      setSettings(prev => ({
        ...prev,
        store: {
          ...prev.store,
          taxRate: response.data.taxRate
        }
      }));

      addToast('Default GST rate updated successfully.', 'success');
      return true;
    } catch (err) {
      console.error('Failed to update store GST rate:', err);
      addToast(
        err.response?.data?.detail || 'Failed to update GST rate',
        'error'
      );
      return false;
    }
  };


  // Full business/store profile update (Admin only, backend enforced)
  const updateStoreProfile = async (storeProfile) => {
    try {
      const response = await storeSettingsService.updateStore(storeProfile);

      setSettings(prev => ({
        ...prev,
        store: {
          ...prev.store,
          ...response.data
        }
      }));

      addToast('Store configuration updated successfully.', 'success');
      return response.data;
    } catch (err) {
      addToast(
        err.response?.data?.detail ||
          err.message ||
          'Failed to update store configuration',
        'error'
      );
      throw err;
    }
  };


  // Categories (business-scoped, shared across Products / POS / Suppliers)
  const addCategory = async (name) => {
    try {
      const response = await categoriesService.create(name);

      setCategories(prev => {
        if (prev.some(c => c.name.toLowerCase() === response.data.name.toLowerCase())) {
          return prev;
        }
        return sortCategoriesByName([...prev, response.data]);
      });

      return response.data;
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to add category',
        'error'
      );
      throw err;
    }
  };

  const deleteCategory = async (categoryId) => {
    try {
      await categoriesService.remove(categoryId);
      setCategories(prev => prev.filter(c => c.id !== categoryId));
      addToast('Category deleted.', 'info');
      return true;
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to delete category',
        'error'
      );
      return false;
    }
  };


  // Monthly Target Operations
  const updateMonthlyTarget = async (month, target) => {
    try {
      const response = await monthlyTargetService.update(month, target);

      setMonthlyTargets(prev => ({
        ...prev,
        [month]: response.data.target
      }));

      addToast('Monthly target saved successfully.', 'success');

      return response.data;
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Failed to save monthly target',
        'error'
      );
      throw err;
    }
  };

  // Reset Mock Data
  const resetToFactoryMock = () => {
    storageService.resetAll();
    setProducts(storageService.getProducts());
    setSuppliers(storageService.getSuppliers());
    setTransactions(storageService.getTransactions());
    setSales(storageService.getSales());
    setReturns([]);
    setPurchaseOrders(storageService.getPurchaseOrders());
    setAlerts(storageService.getAlerts());
    setWastageRecords(storageService.getWastage());
    setSettings(storageService.getSettings());
    clearCart();
    addToast('System reset to original demo mock data!', 'info');
  };

  // 9. Computed Analytics & KPI Statistics
  const stats = useMemo(() => {
    const totalProducts = products.length;
    const totalInventoryQty = products.reduce((acc, p) => acc + Number(p.currentStock || 0), 0);
    const inventoryValuation = products.reduce((acc, p) => acc + (Number(p.purchasePrice || 0) * Number(p.currentStock || 0)), 0);
    const potentialRevenue = products.reduce((acc, p) => acc + (Number(p.sellingPrice || 0) * Number(p.currentStock || 0)), 0);

    // Low / Out of stock counts
    const lowStockCount = products.filter(p => Number(p.currentStock) > 0 && Number(p.currentStock) <= Number(p.minStockLevel)).length;
    const outOfStockCount = products.filter(p => Number(p.currentStock) === 0).length;

    // Financial sales figures (Gross Sales / Completed Refunds / Net Sales /
    // Wastage Loss per period) are computed server-side and exposed as
    // `salesSummary`, so the Dashboard and Sales Analytics can never disagree
    // and a pending or rejected refund never reduces revenue.









    // Purchase order metrics
    const pendingPOs = purchaseOrders.filter(
      po => ['Pending', 'Approved', 'Partially Received'].includes(po.status)
    ).length;

    return {
      totalProducts,
      totalInventoryQty,
      inventoryValuation,
      potentialRevenue,
      returnsCount: returns.length,
      lowStockCount,
      outOfStockCount,
      pendingPOs
    };
  }, [products, returns, purchaseOrders]);

  return (
    <AppContext.Provider
      value={{
        theme,
        toggleTheme,
        currentRole,
        globalSearchQuery,
        setGlobalSearchQuery,
        toasts,
        addToast,
        removeToast,
        // Entities & Actions
        products,
        addProduct,
        updateProduct,
        deleteProduct,
        suppliers,
        addSupplier,
        updateSupplier,
        deleteSupplier,
        transactions,
        performStockIn,
        performStockOut,
        performStockAdjustment,
        sales,
        completeSale,
        returns,
        createReturn,
        receiveReturn,
        updateRefundStatus,
        salesSummary,
        purchaseOrders,
        createPurchaseOrder,
        updatePOStatus,
        receivePOItems,
        alerts,
        resolveAlert,
        wastageRecords,
        recordWastage,
        updateWastage,
        deleteWastage,
        settings,
        updateSettings,
        updateStoreTaxRate,
        updateStoreProfile,
        monthlyTargets,
        updateMonthlyTarget,
        categories,
        addCategory,
        deleteCategory,
        refreshCategories,
        resetToFactoryMock,
        // POS Cart
        cart,
        addToCart,
        updateCartQty,
        removeFromCart,
        clearCart,
        // Stats
        stats
      }}
    >
      {children}
    </AppContext.Provider>
  );
};

export const useApp = () => {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error('useApp must be used within an AppProvider');
  }
  return context;
};
