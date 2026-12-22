import React from 'react';
import { Navigate } from 'react-router-dom';
import { useAuth } from './AuthContext';
import type { PortalRoute } from './types';

export function ProtectedRoute({
  allowedRoute,
  children,
}: {
  allowedRoute: PortalRoute;
  children: React.ReactNode;
}) {
  const { user, loading, targetRoute } = useAuth();

  if (loading) {
    return (
      <div style={{ padding: '2rem', textAlign: 'center', color: 'var(--text-secondary)' }}>
        Verifying session...
      </div>
    );
  }

  if (!user || !targetRoute) {
    return <Navigate to="/login" replace />;
  }

  if (targetRoute !== allowedRoute) {
    return <Navigate to={targetRoute} replace />;
  }

  return <>{children}</>;
}
