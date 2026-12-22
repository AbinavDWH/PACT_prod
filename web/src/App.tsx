import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { LoginPage } from './auth/LoginPage';
import { NoAccessPage } from './auth/NoAccessPage';
import { ProtectedRoute } from './auth/ProtectedRoute';
import { AdminDashboard } from './admin/AdminDashboard';
import { ProviderPortal } from './provider/ProviderPortal';

function RootRedirect() {
  const { user, loading, targetRoute } = useAuth();
  if (loading) {
    return (
      <div style={{ padding: '2rem', textAlign: 'center', color: 'var(--text-secondary)' }}>
        Loading PACT v2 Portal...
      </div>
    );
  }
  if (!user || !targetRoute) {
    return <Navigate to="/login" replace />;
  }
  return <Navigate to={targetRoute} replace />;
}

function LoginRoute() {
  const { user, loading, targetRoute } = useAuth();
  if (loading) {
    return (
      <div style={{ padding: '2rem', textAlign: 'center', color: 'var(--text-secondary)' }}>
        Loading session...
      </div>
    );
  }
  if (user && targetRoute) {
    return <Navigate to={targetRoute} replace />;
  }
  return <LoginPage />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<RootRedirect />} />
      <Route path="/login" element={<LoginRoute />} />
      <Route
        path="/admin"
        element={
          <ProtectedRoute allowedRoute="/admin">
            <AdminDashboard />
          </ProtectedRoute>
        }
      />
      <Route
        path="/provider"
        element={
          <ProtectedRoute allowedRoute="/provider">
            <ProviderPortal />
          </ProtectedRoute>
        }
      />
      <Route
        path="/no-access"
        element={
          <ProtectedRoute allowedRoute="/no-access">
            <NoAccessPage />
          </ProtectedRoute>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;
