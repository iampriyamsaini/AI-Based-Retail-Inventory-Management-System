
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AppProvider } from './context/AppContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { Layout } from './components/layout/Layout';

// Existing Pages
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Inventory } from './pages/Inventory';
import { Suppliers } from './pages/Suppliers';
import { POS } from './pages/POS';
import { Sales } from './pages/Sales';
import { Forecasting } from './pages/Forecasting';
import { Alerts } from './pages/Alerts';
import { PurchaseOrders } from './pages/PurchaseOrders';
import { ExpiryManagement } from './pages/ExpiryManagement';
import { Analytics } from './pages/Analytics';
import { CSVManagement } from './pages/CSVManagement';
import { AIAssistant } from './pages/AIAssistant';
import { Settings } from './pages/Settings';

// Authentication Pages
import { Login } from './pages/Login';
import { Register } from './pages/Register';
import { VerifyEmail } from './pages/VerifyEmail';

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
          <Route path="/sales" element={<Sales />} />
          <Route path="/forecasting" element={<Forecasting />} />
          <Route path="/alerts" element={<Alerts />} />
          <Route path="/purchase-orders" element={<PurchaseOrders />} />
          <Route path="/expiry" element={<ExpiryManagement />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/csv" element={<CSVManagement />} />
          <Route path="/assistant" element={<AIAssistant />} />
          <Route path="/settings" element={<Settings />} />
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

          <Route path="/*" element={<ProtectedLayout />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;
