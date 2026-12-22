import type { AuthUser, PortalRoute } from './types';

interface JwtPayload {
  sub?: unknown;
  email?: unknown;
  exp?: unknown;
  'cognito:groups'?: unknown;
  'custom:org_id'?: unknown;
}

export function decodeJwtPayload(token: string): JwtPayload {
  const parts = token.split('.');
  if (parts.length !== 3 || !parts[1]) {
    throw new Error('Malformed JWT');
  }
  const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
  const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), '=');
  const json = atob(padded);
  return JSON.parse(json) as JwtPayload;
}

export function normalizeGroups(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.map((g) => String(g).trim()).filter(Boolean);
  }
  if (typeof raw === 'string') {
    const cleaned = raw.trim().replace(/^\[|\]$/g, '');
    if (!cleaned) return [];
    return cleaned
      .split(/[\s,]+/)
      .map((s) => s.replace(/^['"]|['"]$/g, '').trim())
      .filter(Boolean);
  }
  return [];
}

export function userFromTokens(idToken: string, accessToken: string): AuthUser {
  const claims = decodeJwtPayload(idToken);
  const uid = typeof claims.sub === 'string' && claims.sub.trim() ? claims.sub.trim() : '';
  if (!uid) {
    throw new Error('JWT missing subject claim');
  }
  const email = typeof claims.email === 'string' && claims.email ? claims.email : null;
  const groups = normalizeGroups(claims['cognito:groups']);
  const orgId =
    typeof claims['custom:org_id'] === 'string' && claims['custom:org_id'].trim()
      ? claims['custom:org_id'].trim()
      : null;
  const expSec = typeof claims.exp === 'number' ? claims.exp : 0;

  return {
    uid,
    email,
    groups,
    orgId,
    idToken,
    accessToken,
    expiresAtMs: expSec * 1000,
  };
}

/**
 * Route strictly by `cognito:groups`:
 * - `admin` -> `/admin`
 * - `provider` -> `/provider`
 * - everyone else -> `/no-access`
 */
export function resolvePortalRoute(groups: readonly string[]): PortalRoute {
  if (groups.includes('admin')) {
    return '/admin';
  }
  if (groups.includes('provider')) {
    return '/provider';
  }
  return '/no-access';
}
