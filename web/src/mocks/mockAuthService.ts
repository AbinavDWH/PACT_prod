import { userFromTokens } from '../auth/jwt';
import type { AuthService, AuthUser, LoginResult } from '../auth/types';

function encodeBase64Url(obj: object): string {
  const json = JSON.stringify(obj);
  return btoa(json).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function buildMockJwt(claims: Record<string, unknown>): string {
  const header = encodeBase64Url({ alg: 'RS256', typ: 'JWT', kid: 'mock-key-1' });
  const payload = encodeBase64Url(claims);
  return `${header}.${payload}.mock-signature`;
}

function createMockUser(username: string): AuthUser {
  const normalized = username.toLowerCase();
  const exp = Math.floor(Date.now() / 1000) + 3600;

  if (normalized.startsWith('admin')) {
    const idToken = buildMockJwt({
      sub: 'mock-admin-001',
      email: 'admin@pact.local',
      'cognito:groups': ['admin'],
      token_use: 'id',
      exp,
    });
    return userFromTokens(idToken, idToken);
  }

  if (normalized.startsWith('provider')) {
    const idToken = buildMockJwt({
      sub: 'mock-provider-001',
      email: 'provider@pact.local',
      'cognito:groups': ['provider'],
      'custom:org_id': 'NGO_TN_RED_CROSS',
      token_use: 'id',
      exp,
    });
    return userFromTokens(idToken, idToken);
  }

  const idToken = buildMockJwt({
    sub: 'mock-field-001',
    email: username,
    'cognito:groups': ['field'],
    token_use: 'id',
    exp,
  });
  return userFromTokens(idToken, idToken);
}

const STORAGE_KEY = 'pact_v2_mock_session';

export class MockAuthService implements AuthService {
  private currentUser: AuthUser | null = null;

  async getSession(): Promise<AuthUser | null> {
    if (this.currentUser) return this.currentUser;
    const saved = sessionStorage.getItem(STORAGE_KEY);
    if (!saved) return null;
    try {
      this.currentUser = createMockUser(saved);
      return this.currentUser;
    } catch {
      return null;
    }
  }

  async refreshSession(): Promise<AuthUser> {
    if (!this.currentUser) {
      throw new Error('No mock session to refresh');
    }
    this.currentUser = createMockUser(this.currentUser.email ?? this.currentUser.uid);
    return this.currentUser;
  }

  async login(username: string, password: string): Promise<LoginResult> {
    if (!password) {
      throw new Error('Password is required');
    }
    if (username.toLowerCase().startsWith('challenge')) {
      return {
        status: 'new_password_required',
        challengeUser: { username },
        requiredAttributes: [],
      };
    }
    const user = createMockUser(username);
    this.currentUser = user;
    sessionStorage.setItem(STORAGE_KEY, username);
    return { status: 'authenticated', user };
  }

  async completeNewPassword(challengeUser: unknown, newPassword: string): Promise<AuthUser> {
    if (newPassword.length < 8) {
      throw new Error('Password does not meet minimum length');
    }
    const username =
      challengeUser && typeof challengeUser === 'object' && 'username' in challengeUser
        ? String((challengeUser as { username: string }).username)
        : 'admin@pact.local';
    // Challenge user resolves to admin in mock mode
    const user = createMockUser(username.startsWith('challenge') ? 'admin@pact.local' : username);
    this.currentUser = user;
    sessionStorage.setItem(STORAGE_KEY, 'admin@pact.local');
    return user;
  }

  async logout(): Promise<void> {
    this.currentUser = null;
    sessionStorage.removeItem(STORAGE_KEY);
  }
}
