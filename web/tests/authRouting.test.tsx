import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it } from 'vitest';
import { AppRoutes } from '../src/App';
import { AuthProvider } from '../src/auth/AuthContext';
import { resolvePortalRoute, userFromTokens } from '../src/auth/jwt';
import type { AuthService, AuthUser, LoginResult } from '../src/auth/types';
import { buildMockJwt } from '../src/mocks/mockAuthService';

class StubAuthService implements AuthService {
  private current: AuthUser | null = null;

  constructor(initial: AuthUser | null = null) {
    this.current = initial;
  }

  async getSession(): Promise<AuthUser | null> {
    return this.current;
  }

  async refreshSession(): Promise<AuthUser> {
    if (!this.current) throw new Error('No session');
    return this.current;
  }

  async login(username: string): Promise<LoginResult> {
    if (username === 'challenge-user') {
      return {
        status: 'new_password_required',
        challengeUser: { username },
        requiredAttributes: [],
      };
    }
    const groups =
      username === 'admin-user'
        ? ['admin']
        : username === 'provider-user'
          ? ['provider']
          : ['field'];
    const token = buildMockJwt({
      sub: `sub-${username}`,
      email: `${username}@pact.local`,
      'cognito:groups': groups,
      ...(groups.includes('provider') ? { 'custom:org_id': 'NGO_TN_RED_CROSS' } : {}),
      token_use: 'id',
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    this.current = userFromTokens(token, token);
    return { status: 'authenticated', user: this.current };
  }

  async completeNewPassword(): Promise<AuthUser> {
    const token = buildMockJwt({
      sub: 'sub-admin-challenged',
      email: 'admin@pact.local',
      'cognito:groups': ['admin'],
      token_use: 'id',
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    this.current = userFromTokens(token, token);
    return this.current;
  }

  async logout(): Promise<void> {
    this.current = null;
  }
}

describe('Auth role routing', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/');
  });

  it('maps cognito:groups to the right portal route', () => {
    expect(resolvePortalRoute(['admin'])).toBe('/admin');
    expect(resolvePortalRoute(['provider'])).toBe('/provider');
    expect(resolvePortalRoute(['dispatcher'])).toBe('/no-access');
    expect(resolvePortalRoute(['field'])).toBe('/no-access');
    expect(resolvePortalRoute([])).toBe('/no-access');
  });

  it('routes admin login to Admin Operations', async () => {
    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider serviceOverride={new StubAuthService()}>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText(/Email or Username/i), {
      target: { value: 'admin-user' },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: 'SecretPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(await screen.findByText(/PACT v2 Admin Operations/i)).toBeInTheDocument();
  });

  it('routes provider login to Provider Portal scoped to custom:org_id', async () => {
    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider serviceOverride={new StubAuthService()}>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText(/Email or Username/i), {
      target: { value: 'provider-user' },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: 'SecretPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(await screen.findByText(/PACT v2 Provider Portal/i)).toBeInTheDocument();
    expect(screen.getByText(/Mission Queue — NGO_TN_RED_CROSS/i)).toBeInTheDocument();
  });

  it('routes non-admin/non-provider roles to No Portal Access', async () => {
    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider serviceOverride={new StubAuthService()}>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText(/Email or Username/i), {
      target: { value: 'field-user' },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: 'SecretPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(await screen.findByText(/No Portal Access/i)).toBeInTheDocument();
  });

  it('handles NEW_PASSWORD_REQUIRED challenge and completes sign-in', async () => {
    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider serviceOverride={new StubAuthService()}>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText(/Email or Username/i), {
      target: { value: 'challenge-user' },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: 'TempPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(await screen.findByText(/New Password Required/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^New Password$/i), {
      target: { value: 'NewStrongPass123!' },
    });
    fireEvent.change(screen.getByLabelText(/Confirm New Password/i), {
      target: { value: 'NewStrongPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Set Password & Sign In/i }));

    await waitFor(() => {
      expect(screen.getByText(/PACT v2 Admin Operations/i)).toBeInTheDocument();
    });
  });
});
