
import { BrowserRouter, Routes, Route, Navigate, Link, useLocation } from 'react-router-dom';
import { AppProvider } from './context/AppContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { Layout } from './components/layout/Layout';

// Existing Pages
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Inventory } from './pages/Inventory';
import { Suppliers } from './pages/Suppliers';
import { POS } from './pages/POS';
import { Cart } from './pages/Cart';
import { Sales } from './pages/Sales';
import { SalesReturns } from './pages/SalesReturns';
import { Forecasting } from './pages/Forecasting';
import { Alerts } from './pages/Alerts';
import { PurchaseOrders } from './pages/PurchaseOrders';
import { ExpiryManagement } from './pages/ExpiryManagement';
import { Analytics } from './pages/Analytics';
import { CSVManagement } from './pages/CSVManagement';
import { AIAssistant } from './pages/AIAssistant';
import { Settings } from './pages/Settings';
import { UserManagement } from './pages/UserManagement';

// Authentication Pages
import { Login } from './pages/Login';
import { Register } from './pages/Register';
import { VerifyEmail } from './pages/VerifyEmail';
import { ForgotPassword } from './pages/ForgotPassword';
import { RecoverBusiness } from './pages/RecoverBusiness';
import { AcceptInvitation } from './pages/AcceptInvitation';
import { AcceptOwnership } from './pages/AcceptOwnership';
import { VerifyInvoice } from './pages/VerifyInvoice';

const AuthLoading = () => (
  <div className="min-h-screen flex items-center justify-center">
    <p className="text-slate-500">Checking authentication...</p>
  </div>
);

const PublicOnlyRoute = ({ children }) => {
  const { user, authLoading } = useAuth();

  if (authLoading) return <AuthLoading />;

  if (user) return <Navigate to="/" replace />;

  return children;
};

// Role-based page access. Mirrors the sidebar visibility rules and shows a
// friendly "no access" panel instead of a raw backend 403 when a user opens
// a page their role cannot use.
// Settings itself is open to every authenticated role; the sections inside
// it are gated per-role in Settings.jsx and enforced again by the backend.
const ROLE_ACCESS = {
  '/users': ['Admin', 'Manager'],
  '/csv': ['Admin', 'Manager']
};

const AccessDenied = ({ requiredRoles }) => (
  <div className="max-w-lg mx-auto mt-16 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-8 text-center space-y-3">
    <h2 className="text-lg font-bold text-slate-900 dark:text-white">Access restricted</h2>
    <p className="text-xs text-slate-500 dark:text-slate-400">
      Your role does not have permission to open this page.
      {requiredRoles?.length ? ` This page is available to: ${requiredRoles.join(', ')}.` : ''}
    </p>
    <Link to="/" className="inline-block px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl">
      Back to Dashboard
    </Link>
  </div>
);

const RequireRole = ({ path, children }) => {
  const { user } = useAuth();
  const allowed = ROLE_ACCESS[path] || [];

  if (allowed.length && !allowed.includes(user?.role)) {
    return <AccessDenied requiredRoles={allowed} />;
  }

  return children;
};

const ProtectedLayout = () => {
  const { user, authLoading } = useAuth();
  const location = useLocation();

  if (authLoading) return <AuthLoading />;

  if (!user) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: location }}
      />
    );
  }

  return (
    <AppProvider>
      <Layout>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/products" element={<Products />} />
          <Route path="/inventory" element={<Inventory />} />
          <Route path="/suppliers" element={<Suppliers />} />
          <Route path="/pos" element={<POS />} />
          <Route path="/cart" element={<Cart />} />
          <Route path="/returns" element={<SalesReturns />} />
          <Route path="/sales" element={<Sales />} />
          <Route path="/forecasting" element={<Forecasting />} />
          <Route path="/alerts" element={<Alerts />} />
          <Route path="/purchase-orders" element={<PurchaseOrders />} />
          <Route path="/expiry" element={<ExpiryManagement />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/csv" element={<RequireRole path="/csv"><CSVManagement /></RequireRole>} />
          <Route path="/assistant" element={<AIAssistant />} />
          <Route path="/settings" element={<RequireRole path="/settings"><Settings /></RequireRole>} />
          <Route path="/users" element={<RequireRole path="/users"><UserManagement /></RequireRole>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </AppProvider>
  );
};

function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route
            path="/login"
            element={
              <PublicOnlyRoute>
                <Login />
              </PublicOnlyRoute>
            }
          />

          <Route
            path="/register"
            element={
              <PublicOnlyRoute>
                <Register />
              </PublicOnlyRoute>
            }
          />

          <Route
            path="/verify-email"
            element={
              <PublicOnlyRoute>
                <VerifyEmail />
              </PublicOnlyRoute>
            }
          />

          {/* Public password-recovery flow: request a reset code, verify it
              and set a new password. Reachable signed out. */}
          <Route
            path="/forgot-password"
            element={
              <PublicOnlyRoute>
                <ForgotPassword />
              </PublicOnlyRoute>
            }
          />

          {/* Public recovery flow for a business pending permanent deletion
              (reachable within the 7-day window). The owner is signed out, so
              it is not wrapped in ProtectedLayout. */}
          <Route
            path="/recover-business"
            element={
              <PublicOnlyRoute>
                <RecoverBusiness />
              </PublicOnlyRoute>
            }
          />

          <Route
            path="/accept-invitation"
            element={
              <PublicOnlyRoute>
                <AcceptInvitation />
              </PublicOnlyRoute>
            }
          />

          {/* Ownership acceptance is reachable while signed in (existing
              recipient) or signed out (new recipient), so it is not wrapped
              in PublicOnlyRoute. */}
          <Route path="/accept-ownership" element={<AcceptOwnership />} />

          {/* Public invoice verification page reached by scanning the QR code
              printed on a Stockify invoice. Works signed in or out. */}
          <Route path="/verify-invoice" element={<VerifyInvoice />} />

          <Route path="/*" element={<ProtectedLayout />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;
