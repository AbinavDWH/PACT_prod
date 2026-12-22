import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { getAppConfig } from '../config/env';
import { CognitoAuthService } from './cognitoService';
import { resolvePortalRoute } from './jwt';
import type { AuthService, AuthUser, PortalRoute } from './types';

interface PendingChallenge {
  challengeUser: unknown;
  requiredAttributes: string[];
  username: string;
}

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  error: string | null;
  pendingChallenge: PendingChallenge | null;
  targetRoute: PortalRoute | null;
  isMockMode: boolean;
  login: (username: string, password: string) => Promise<void>;
  completeNewPassword: (newPassword: string, attributes?: Record<string, string>) => Promise<void>;
  logout: () => Promise<void>;
  getFreshToken: () => Promise<string>;
  clearError: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const TOKEN_REFRESH_SKEW_MS = 60_000;

export function AuthProvider({
  children,
  serviceOverride,
}: {
  children: React.ReactNode;
  serviceOverride?: AuthService;
}) {
  const config = useMemo(() => getAppConfig(), []);
  const [authService, setAuthService] = useState<AuthService | null>(serviceOverride ?? null);
  const [serviceInitError, setServiceInitError] = useState<string | null>(null);

  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingChallenge, setPendingChallenge] = useState<PendingChallenge | null>(null);

  useEffect(() => {
    if (serviceOverride) {
      setAuthService(serviceOverride);
      return;
    }

    let cancelled = false;
    async function init() {
      try {
        if (import.meta.env.DEV && config.isMockMode) {
          const { MockAuthService } = await import('../mocks/mockAuthService');
          if (!cancelled) {
            setAuthService(new MockAuthService());
          }
          return;
        }
        const cognito = new CognitoAuthService(config);
        if (!cancelled) {
          setAuthService(cognito);
        }
      } catch (err) {
        if (!cancelled) {
          setServiceInitError(err instanceof Error ? err.message : 'Failed to initialize auth');
          setLoading(false);
        }
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [config, serviceOverride]);

  useEffect(() => {
    if (!authService) return;
    let cancelled = false;
    setLoading(true);
    authService
      .getSession()
      .then((sessionUser) => {
        if (!cancelled) {
          setUser(sessionUser);
          setError(null);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setUser(null);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [authService]);

  const login = useCallback(
    async (username: string, password: string) => {
      if (!authService) {
        setError(serviceInitError ?? 'Authentication service is not ready');
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const result = await authService.login(username, password);
        if (result.status === 'authenticated') {
          setPendingChallenge(null);
          setUser(result.user);
        } else {
          setPendingChallenge({
            challengeUser: result.challengeUser,
            requiredAttributes: result.requiredAttributes,
            username,
          });
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Sign-in failed');
      } finally {
        setLoading(false);
      }
    },
    [authService, serviceInitError],
  );

  const completeNewPassword = useCallback(
    async (newPassword: string, attributes?: Record<string, string>) => {
      if (!authService || !pendingChallenge) {
        setError('No active password challenge');
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const authedUser = await authService.completeNewPassword(
          pendingChallenge.challengeUser,
          newPassword,
          attributes,
        );
        setPendingChallenge(null);
        setUser(authedUser);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to set new password');
      } finally {
        setLoading(false);
      }
    },
    [authService, pendingChallenge],
  );

  const logout = useCallback(async () => {
    if (authService) {
      await authService.logout();
    }
    setUser(null);
    setPendingChallenge(null);
    setError(null);
  }, [authService]);

  const getFreshToken = useCallback(async (): Promise<string> => {
    if (!authService) {
      throw new Error('Authentication service unavailable');
    }
    if (user && user.expiresAtMs - Date.now() > TOKEN_REFRESH_SKEW_MS) {
      return user.idToken;
    }
    const refreshed = await authService.refreshSession();
    setUser(refreshed);
    return refreshed.idToken;
  }, [authService, user]);

  const clearError = useCallback(() => setError(null), []);

  const targetRoute = useMemo(
    () => (user ? resolvePortalRoute(user.groups) : null),
    [user],
  );

  const value: AuthContextValue = {
    user,
    loading,
    error: error ?? serviceInitError,
    pendingChallenge,
    targetRoute,
    isMockMode: config.isMockMode,
    login,
    completeNewPassword,
    logout,
    getFreshToken,
    clearError,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
