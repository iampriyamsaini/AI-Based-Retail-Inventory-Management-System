import React, { createContext, useContext, useState, useEffect, useMemo } from 'react';
import { initializeStorage, storageService } from '../services/storage';

import {
  productService,
  supplierService,
  inventoryService,
  salesService,
  purchaseOrderService,
  alertService,
  wastageService,
  settingsService,
  storeSettingsService,
  monthlyTargetService
} from '../services/api';

import { useAuth } from './AuthContext';

const AppContext = createContext(null);

export const AppProvider = ({ children }) => {
  const { user, authLoading } = useAuth();

  // 1. Initialize Storage once
  useEffect(() => {
    initializeStorage();
  }, []);

  // 2. Theme Management (Light / Dark)
  const [theme, setTheme] = useState(() => {
    return localStorage.getItem('stockify_theme') || 'light';
  });

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
    localStorage.setItem('stockify_theme', theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme(prev => (prev === 'light' ? 'dark' : 'light'));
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
  const [purchaseOrders, setPurchaseOrders] = useState([]);
  const [alerts, setAlerts] = useState(() => storageService.getAlerts());
  const [wastageRecords, setWastageRecords] = useState([]);
  const [settings, setSettings] = useState(() => storageService.getSettings());
  const [monthlyTargets, setMonthlyTargets] = useState({});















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
        setPurchaseOrders([]);
        setAlerts([]);
        setWastageRecords([]);
        setMonthlyTargets({});
        return;
      }

      const canManage = ['Admin', 'Manager'].includes(user.role);

      try {
        const [
          productsResponse,
          suppliersResponse,
          transactionsResponse,
          salesResponse,
          purchaseOrdersResponse,
          alertsResponse
        ] = await Promise.all([
          productService.getAll(),
          supplierService.getAll(),
          inventoryService.getTransactions(),
          salesService.getAll(),
          purchaseOrderService.getAll(),
          alertService.getAll()
        ]);

        if (!isActive) return;

        setProducts(productsResponse.data);
        setSuppliers(suppliersResponse.data);
        setTransactions(transactionsResponse.data);
        setSales(salesResponse.data);
        setPurchaseOrders(purchaseOrdersResponse.data);
        setAlerts(alertsResponse.data);

        console.log('Backend data loaded successfully.');
      } catch (error) {
        if (isActive) {
          console.error('Failed to load data from MongoDB:', error);
          addToast('Unable to load data from server.', 'error');
        }
      }

      // Admin and Manager only
      if (canManage) {
        try {
          const [wastageResponse, targetsResponse] = await Promise.all([
            wastageService.getAll(),
            monthlyTargetService.getAll()
          ]);

          if (!isActive) return;

          setWastageRecords(wastageResponse.data);
          setMonthlyTargets(targetsResponse.data.monthlyTargets || {});
        } catch (error) {
          if (isActive) {
            console.error('Failed to load management data:', error);
          }
        }
      } else {
        setWastageRecords([]);
        setMonthlyTargets({});
      }

      // Store GST settings for authenticated users
      try {
        const storeSettingsResponse = await storeSettingsService.get();

        if (!isActive) return;

        setSettings(prev => ({
          ...prev,
          store: {
            ...prev.store,
            taxRate: storeSettingsResponse.data.taxRate
          }
        }));
      } catch (error) {
        if (isActive) {
          console.error('Failed to load store settings:', error);
        }
      }
    };

    loadData();

    return () => {
      isActive = false;
    };
  }, [authLoading, user?.id, user?.role]);









  // 7. POS Cart State
  const [cart, setCart] = useState([]);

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
            ? { ...item, quantity: item.quantity + 1, total: (item.quantity + 1) * item.sellingPrice }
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
          image: product.image
        }
      ]);
    }
    addToast(`Added "${product.name.slice(0, 22)}..." to cart`, 'success');
    return true;
  };

  const updateCartQty = (productId, newQty) => {
    const p = products.find(prod => prod.id === productId);
    const maxStock = p ? p.currentStock : 999;

    if (newQty <= 0) {
      removeFromCart(productId);
      return;
    }

    if (newQty > maxStock) {
      addToast(`Only ${maxStock} units available in stock.`, 'warning');
      newQty = maxStock;
    }

    setCart(prev =>
      prev.map(item =>
        item.productId === productId
          ? { ...item, quantity: newQty, total: newQty * item.sellingPrice }
          : item
      )
    );
  };

  const removeFromCart = (productId) => {
    setCart(prev => prev.filter(item => item.productId !== productId));
  };

  const clearCart = () => setCart([]);

  // 8. CRUD Actions & Stock Updates

  // Product Actions
  const addProduct = async (productData) => {
    try {
      const res = await productService.create(productData);
      setProducts(prev => [res.data, ...prev]);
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
      addToast(`Product "${res.data.name}" updated successfully.`, 'success');
      return res.data;
    } catch (err) {
      addToast(err.message || 'Failed to update product', 'error');
      throw err;
    }
  };

  const deleteProduct = async (id) => {
    try {
      await productService.delete(id);
      setProducts(prev => prev.filter(p => p.id !== id));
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
        performedBy: `${currentRole} (${settings.currentUser.name})`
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
        performedBy: `${currentRole} (${settings.currentUser.name})`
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
        performedBy: `${currentRole} (${settings.currentUser.name})`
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

  const receivePOItems = async (poId, receivedQuantities) => {
    try {
      const res = await purchaseOrderService.receiveItems(poId, receivedQuantities);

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

    // Sales metrics
    // Sales metrics
    const now = new Date();

    const getDateKey = (date) => [
      date.getFullYear(),
      String(date.getMonth() + 1).padStart(2, '0'),
      String(date.getDate()).padStart(2, '0')
    ].join('-');

    const today = getDateKey(now);

    const yesterdayDate = new Date(
      now.getFullYear(),
      now.getMonth(),
      now.getDate() - 1
    );

    const yesterday = getDateKey(yesterdayDate);

    const todaySalesList = sales.filter(
      s => s.date && s.date.startsWith(today)
    );

    const yesterdaySalesList = sales.filter(
      s => s.date && s.date.startsWith(yesterday)
    );

    const todaySalesRevenue = todaySalesList.reduce(
      (acc, s) => acc + Number(s.total || 0),
      0
    );

    const yesterdaySalesRevenue = yesterdaySalesList.reduce(
      (acc, s) => acc + Number(s.total || 0),
      0
    );

    const todaySalesChange = yesterdaySalesRevenue > 0
      ? ((todaySalesRevenue - yesterdaySalesRevenue) / yesterdaySalesRevenue) * 100
      : null;

    const totalSalesRevenue = sales.reduce(
      (acc, s) => acc + Number(s.total || 0),
      0
    );









    // Purchase order metrics
    const pendingPOs = purchaseOrders.filter(
      po => ['Pending', 'Approved', 'Partially Received'].includes(po.status)
    ).length;

    return {
      totalProducts,
      totalInventoryQty,
      inventoryValuation,
      potentialRevenue,
      todaySalesRevenue,
      yesterdaySalesRevenue,
      todaySalesChange,
      totalSalesRevenue,
      todaySalesCount: todaySalesList.length,
      lowStockCount,
      outOfStockCount,
      pendingPOs
    };
  }, [products, sales, purchaseOrders]);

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
        purchaseOrders,
        createPurchaseOrder,
        updatePOStatus,
        receivePOItems,
        alerts,
        resolveAlert,
        wastageRecords,
        recordWastage,
        settings,
        updateSettings,
        updateStoreTaxRate,
        monthlyTargets,
        updateMonthlyTarget,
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
