import axios from 'axios';
import { storageService } from './storage';
import { authStorage } from './authStorage';
import { getFriendlyErrorMessage } from '../utils/errorMessages';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api';

// Axios instance configured for future FastAPI / MongoDB backend
export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json'
  },
  timeout: 10000
});

// A bare client with no interceptors, used only to call the refresh / logout
// endpoints. This guarantees the refresh request can never trigger another
// refresh (no recursion) and is always sent with the raw refresh token.
const authClient = axios.create({
  baseURL: API_BASE_URL,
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


// ---------------------------------------------------------------------------
// Session-expiry signalling
//
// When a request is rejected with 401 and the session cannot be renewed, the
// interceptor notifies the AuthContext so it can drop the user and let the
// router redirect to the login screen with a clear message.
// ---------------------------------------------------------------------------
const SESSION_EXPIRED_EVENT = 'stockify:session-expired';

export const onSessionExpired = (handler) => {
  window.addEventListener(SESSION_EXPIRED_EVENT, handler);

  return () => window.removeEventListener(SESSION_EXPIRED_EVENT, handler);
};

const signalSessionExpired = () => {
  window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
};


// A single in-flight refresh shared by every concurrent 401, so a burst of
// simultaneous API requests performs exactly one refresh instead of many.
let refreshPromise = null;

const renewAccessToken = async () => {
  const refreshToken = authStorage.getRefreshToken();

  if (!refreshToken) {
    throw new Error('No refresh token available');
  }

  const response = await authClient.post('/auth/refresh', {
    refresh_token: refreshToken
  });

  const { access_token: accessToken, refresh_token: rotated } =
    response.data || {};

  if (!accessToken) {
    throw new Error('Refresh response did not include an access token');
  }

  authStorage.setToken(accessToken);

  // Rotation: persist the new refresh token, invalidating the old one.
  if (rotated) {
    authStorage.setRefreshToken(rotated);
  }

  return accessToken;
};


// Response interceptor: transparently renew an expired access token once, and
// only end the session when renewal is genuinely impossible.
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config || {};
    const status = error.response?.status;
    const url = originalRequest.url || '';
    const isAuthEndpoint =
      url.includes('/auth/refresh') || url.includes('/auth/login');

    if (status === 401 && !originalRequest._retry && !isAuthEndpoint) {
      originalRequest._retry = true;

      try {
        if (!refreshPromise) {
          refreshPromise = renewAccessToken().finally(() => {
            refreshPromise = null;
          });
        }

        const newToken = await refreshPromise;

        originalRequest.headers = originalRequest.headers || {};
        originalRequest.headers.Authorization = `Bearer ${newToken}`;

        return apiClient(originalRequest);
      } catch (refreshError) {
        // Genuinely expired or revoked: clear the session and notify the app.
        authStorage.clearAll();
        signalSessionExpired();
        error.friendlyMessage = getFriendlyErrorMessage(error);
        error.message = error.friendlyMessage;
        return Promise.reject(error);
      }
    }

    error.friendlyMessage = getFriendlyErrorMessage(error);
    error.message = error.friendlyMessage;
    return Promise.reject(error);
  }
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

  // Forgot-password / reset flow. Every response is deliberately generic so the
  // UI can never reveal whether an email is registered.
  forgotPassword: (email) =>
    apiClient.post('/auth/forgot-password', { email }),

  verifyResetOTP: (email, otp) =>
    apiClient.post('/auth/reset/verify-otp', { email, otp }),

  resendResetOTP: (email) =>
    apiClient.post('/auth/reset/resend-otp', { email }),

  resetPassword: ({ email, recoveryToken, newPassword, confirmPassword }) =>
    apiClient.post('/auth/reset-password', {
      email,
      recoveryToken,
      newPassword,
      confirmPassword
    }),

  // Authenticated change-password (the account comes from the bearer token).
  changePassword: ({ currentPassword, newPassword, confirmPassword }) =>
    apiClient.post('/auth/change-password', {
      currentPassword,
      newPassword,
      confirmPassword
    }),

  // Pre-check the rolling 15-day change cap before opening the form. The
  // backend re-enforces the limit on submit, so this is a UX convenience.
  getPasswordChangeStatus: () =>
    apiClient.get('/auth/password-change-status'),

  getMe: () =>
    apiClient.get('/auth/me'),

  updateProfile: (profile) =>
    apiClient.put('/auth/me', profile),

  refresh: (refreshToken) =>
    authClient.post('/auth/refresh', { refresh_token: refreshToken }),

  logout: (refreshToken) =>
    authClient.post('/auth/logout', { refresh_token: refreshToken }),

  requestAccountDeletion: () =>
    apiClient.post('/auth/account/delete-request'),

  confirmAccountDeletion: (token) =>
    apiClient.post('/auth/account/delete-confirm', { token }),

  // Public business-recovery flow for a business that is pending permanent
  // deletion (within the 7-day / 168-hour window). The business is identified
  // from the registered email server-side only; the client never sends a
  // businessId or userId.
  requestBusinessRecovery: (email) =>
    apiClient.post('/auth/business/recovery/request', { email }),

  confirmBusinessRecovery: (email, otp) =>
    apiClient.post('/auth/business/recovery/confirm', { email, otp })
};


export const uploadService = {
  image: async (file) => {
    const formData = new FormData();
    formData.append('file', file);

    return apiClient.post('/uploads/image', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 30000
    });
  }
};


export const categoriesService = {
  getAll: async () => apiClient.get('/categories/'),

  create: async (name) => apiClient.post('/categories/', { name }),

  remove: async (categoryId) => apiClient.delete(`/categories/${categoryId}`)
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
    apiClient.post('/sales/', saleData),

  // Public invoice verification (target of the invoice QR code). Requires a
  // validly signed link; no authentication is needed to call it.
  verifyInvoice: async ({ business, invoice, sig }) =>
    apiClient.get('/sales/verify', { params: { business, invoice, sig } })
};




export const returnsService = {
  // Returns for the authenticated business, optionally filtered by invoice.
  getAll: async (invoice) =>
    apiClient.get('/returns/', { params: invoice ? { invoice } : {} }),

  getById: async (returnId) => apiClient.get(`/returns/${returnId}`),

  createReturn: async (returnData) => apiClient.post('/returns/', returnData),

  // Physical receipt + inspection. This is the ONLY operation that moves
  // inventory: sellable units are added back, damaged units go to Wastage.
  // Omitting `items` triggers the one-click receipt: the backend receives
  // every still-pending line using the quantity and condition already saved
  // on the return request.
  receiveReturn: async (returnId, { items, notes = '', requestId = null } = {}) =>
    apiClient.post(`/returns/${returnId}/receive`, { items, notes, requestId }),

  updateRefundStatus: async (returnId, refundStatus, notes) =>
    apiClient.patch(`/returns/${returnId}/refund-status`, { refundStatus, notes })
};





export const purchaseOrderService = {
  getAll: async () => apiClient.get('/purchase-orders/'),

  create: async (poData) => {
    return apiClient.post('/purchase-orders/', poData);
  },

  updateStatus: async (id, status) => {
    return apiClient.put(`/purchase-orders/${id}/status`, { status });
  },

  receiveItems: async (id, receivedItemQuantities, manualItemResolutions = {}) => {
    return apiClient.post(`/purchase-orders/${id}/receive`, {
      receivedQuantities: receivedItemQuantities,
      manualItemResolutions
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
    }),

  update: async (id, { quantity, reason, disposalMethod } = {}) =>
    apiClient.put(`/wastage/${encodeURIComponent(id)}`, {
      ...(quantity !== undefined && quantity !== null && quantity !== ''
        ? { quantity: Number(quantity) }
        : {}),
      ...(reason !== undefined ? { reason } : {}),
      ...(disposalMethod !== undefined ? { disposalMethod } : {})
    }),

  remove: async (id) =>
    apiClient.delete(`/wastage/${encodeURIComponent(id)}`)
};


export const forecastingService = {
  getForecastData: async () => apiClient.get('/analytics/forecast')
};

export const analyticsService = {
  getAnomalies: async () => apiClient.get('/analytics/anomalies'),

  acknowledgeAnomaly: async (anomalyId) =>
    apiClient.post(`/analytics/anomalies/${encodeURIComponent(anomalyId)}/acknowledge`),

  // Refund-adjusted Gross / Completed Refunds / Net Sales per period, plus the
  // daily / monthly / yearly trend series used by the Dashboard and Analytics.
  getSalesSummary: async () => apiClient.get('/analytics/sales-summary')
};

export const searchService = {
  search: async (query, limit = 6) =>
    apiClient.get('/search', { params: { q: query, limit } })
};

export const assistantService = {
  ask: async (question) =>
    apiClient.post('/assistant/ask', { question })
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
    apiClient.put('/settings/store', { taxRate: Number(taxRate) }),

  updateStore: async (storeProfile) =>
    apiClient.put('/settings/store', storeProfile)
};


export const userService = {
  getAll: async () => apiClient.get('/users/'),

  updateRole: async (userId, role) =>
    apiClient.patch(`/users/${userId}/role`, { role }),

  updateStatus: async (userId, isActive) =>
    apiClient.patch(`/users/${userId}/status`, { isActive })
};


export const invitationService = {
  getAll: async () => apiClient.get('/invitations/'),

  create: async (email, role) =>
    apiClient.post('/invitations/', { email, role }),

  resend: async (invitationId) =>
    apiClient.post(`/invitations/${invitationId}/resend`),

  revoke: async (invitationId) =>
    apiClient.delete(`/invitations/${invitationId}`),

  verify: async (token) =>
    apiClient.get('/invitations/verify', { params: { token } }),

  accept: async (payload) =>
    apiClient.post('/invitations/accept', payload)
};


export const ownershipService = {
  // Owner-only: confirm the password and trigger the owner email OTP.
  initiateTransfer: async ({ recipientEmail, password }) =>
    apiClient.post('/ownership/transfer/initiate', { recipientEmail, password }),

  // Owner-only: verify the OTP; this emails the recipient the accept link.
  verifyTransfer: async ({ transferId, otp }) =>
    apiClient.post('/ownership/transfer/verify', { transferId, otp }),

  // Owner-only: cancel an in-flight transfer.
  cancelTransfer: async (transferId) =>
    apiClient.post('/ownership/transfer/cancel', { transferId }),

  // Public: metadata for the acceptance page (never exposes the business).
  getTransferDetails: async (token) =>
    apiClient.get('/ownership/transfer/details', { params: { token } }),

  // Recipient side: accept the transfer (bears their own token when signed in).
  acceptTransfer: async (payload) =>
    apiClient.post('/ownership/transfer/accept', payload)
};


export const monthlyTargetService = {
  getAll: async () => apiClient.get('/settings/monthly-targets'),

  update: async (month, target) =>
    apiClient.put(`/settings/monthly-targets/${month}`, { target })
};