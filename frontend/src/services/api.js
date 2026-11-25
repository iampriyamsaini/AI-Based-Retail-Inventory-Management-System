import axios from 'axios';
import { storageService } from './storage';
import { FORECASTING_DATA, ANOMALY_RECORDS } from '../data/mockData';
import { authStorage } from './authStorage';

// Axios instance configured for future FastAPI / MongoDB backend
export const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  headers: {
    'Content-Type': 'application/json'
  },
  timeout: 10000
});


// JWT Request Interceptor
apiClient.interceptors.request.use(
  (config) => {
    const token = authStorage.getToken();

    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }

    return config;
  },
  (error) => Promise.reject(error)
);

// Mock async latency helper for realistic SaaS feel
const asyncWrap = (data, delay = 50) => {
  return new Promise((resolve) => {
    setTimeout(() => resolve({ data, status: 200 }), delay);
  });
};


export const authService = {
  login: (credentials) =>
    apiClient.post('/auth/login', credentials),

  register: (userData) =>
    apiClient.post('/auth/register', userData),

  verifyEmail: (data) =>
    apiClient.post('/auth/verify-email', data),

  resendOTP: (data) =>
    apiClient.post('/auth/resend-otp', data),

  getMe: () =>
    apiClient.get('/auth/me')
};


export const productService = {
  getAll: async () => {
    return apiClient.get('/products/');
  },

  getById: async (id) => {
    const response = await apiClient.get('/products/');
    const product = response.data.find(p => p.id === id);

    if (!product) {
      throw new Error('Product not found');
    }

    return { data: product };
  },

  create: async (productData) => {
    const currentStock = Number(productData.currentStock);
    const minStockLevel = Number(productData.minStockLevel);

    const status = currentStock === 0
      ? 'Out of Stock'
      : currentStock <= minStockLevel
        ? 'Low Stock'
        : 'In Stock';

    return apiClient.post('/products/', {
      ...productData,
      status
    });
  },

  update: async (id, updates) => {
    const response = await apiClient.get('/products/');
    const existingProduct = response.data.find(p => p.id === id);

    if (!existingProduct) {
      throw new Error('Product not found');
    }

    const mergedProduct = {
      ...existingProduct,
      ...updates
    };

    const currentStock = Number(mergedProduct.currentStock);
    const minStockLevel = Number(mergedProduct.minStockLevel);

    const status = currentStock === 0
      ? 'Out of Stock'
      : currentStock <= minStockLevel
        ? 'Low Stock'
        : 'In Stock';

    return apiClient.put(`/products/${id}`, {
      ...updates,
      status
    });
  },

  delete: async (id) => {
    return apiClient.delete(`/products/${id}`);
  }
};





export const supplierService = {
  getAll: async () => {
    return apiClient.get('/suppliers/');
  },

  create: async (supplierData) => {
    return apiClient.post('/suppliers/', supplierData);
  },

  update: async (id, updates) => {
    return apiClient.put(`/suppliers/${id}`, updates);
  },

  delete: async (id) => {
    return apiClient.delete(`/suppliers/${id}`);
  }
};











export const inventoryService = {
  getTransactions: async () =>
    apiClient.get('/inventory/transactions'),

  stockIn: async ({ productId, quantity, reason, performedBy }) =>
    apiClient.post('/inventory/stock-in', {
      productId,
      quantity: Number(quantity),
      reason,
      performedBy
    }),

  stockOut: async ({ productId, quantity, reason, performedBy }) =>
    apiClient.post('/inventory/stock-out', {
      productId,
      quantity: Number(quantity),
      reason,
      performedBy
    }),

  stockAdjustment: async ({
    productId,
    updatedQuantity,
    reason,
    performedBy
  }) =>
    apiClient.post('/inventory/adjustment', {
      productId,
      updatedQuantity: Number(updatedQuantity),
      reason,
      performedBy
    })
};




export const salesService = {
  getAll: async () => apiClient.get('/sales/'),

  createSale: async (saleData) =>
    apiClient.post('/sales/', saleData)
};





export const purchaseOrderService = {
  getAll: async () => apiClient.get('/purchase-orders/'),

  create: async (poData) => {
    return apiClient.post('/purchase-orders/', poData);
  },

  updateStatus: async (id, status) => {
    return apiClient.put(`/purchase-orders/${id}/status`, { status });
  },

  receiveItems: async (id, receivedItemQuantities) => {
    return apiClient.post(`/purchase-orders/${id}/receive`, {
      receivedQuantities: receivedItemQuantities
    });
  }
};






export const alertService = {
  getAll: async () => apiClient.get('/alerts/'),

  resolve: async (id) =>
    apiClient.put(`/alerts/${encodeURIComponent(id)}/resolve`)
};


export const wastageService = {
  getAll: async () =>
    apiClient.get('/wastage/'),

  record: async ({
    productId,
    quantity,
    reason,
    disposalMethod,
    authorizedBy
  }) =>
    apiClient.post('/wastage/', {
      productId,
      quantity: Number(quantity),
      reason,
      disposalMethod,
      authorizedBy
    })
};


export const forecastingService = {
  getForecastData: async () => asyncWrap(FORECASTING_DATA)
};

export const analyticsService = {
  getAnomalies: async () => asyncWrap(ANOMALY_RECORDS)
};

export const settingsService = {
  getSettings: async () => asyncWrap(storageService.getSettings()),
  updateSettings: async (settings) => {
    storageService.saveSettings(settings);
    return asyncWrap(settings);
  }
};




export const storeSettingsService = {
  get: async () => apiClient.get('/settings/store'),

  update: async (taxRate) =>
    apiClient.put('/settings/store', { taxRate: Number(taxRate) })
};




export const monthlyTargetService = {
  getAll: async () => apiClient.get('/settings/monthly-targets'),

  update: async (month, target) =>
    apiClient.put(`/settings/monthly-targets/${month}`, { target })
};