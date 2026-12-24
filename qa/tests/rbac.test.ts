import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import YAML from 'yaml';
import { resolvePortalRoute } from '../../web/src/auth/jwt';

const ROOT = resolve(__dirname, '../..');
const ALL_ROLES = ['admin', 'dispatcher', 'provider', 'field', 'volunteer_gw'] as const;
type Role = (typeof ALL_ROLES)[number];

interface EndpointContract {
  method: 'GET' | 'POST';
  path: string;
  samplePath: string;
  allowedRoles: Role[];
  body?: Record<string, unknown>;
}

function loadOpenApiRoleMatrix(): EndpointContract[] {
  const specRaw = readFileSync(resolve(ROOT, 'shared/openapi_gateway.yaml'), 'utf-8');
  const spec = YAML.parse(specRaw) as {
    paths: Record<string, Record<string, { 'x-required-roles'?: Role[] }>>;
  };

  const sampleBodies: Record<string, Record<string, unknown>> = {
    '/api/v1/needs': {
      uid: 'QA01',
      situation: 'flood',
      headcount: '0',
      injury: '0',
      mobility: '0',
      urgency: 'H',
      resources: [{ resource: 'W', quantity: 2 }],
    },
    '/api/v1/offers': {
      provider_id: 'QA_ORG',
      org_type: 'ngo',
      resources: [{ resource: 'W', quantity: 10 }],
      availability: 'available',
    },
    '/api/v1/matches/{id}/reveal': { reason: 'QA RBAC probe' },
    '/api/v1/matches/{id}/status': { seq: 1, source: 'web', status: 'dispatched' },
    '/api/v1/admin/decisions/{id}/action': { action: 'approve' },
    '/api/v1/gateways/register': {
      region: 'tamil_nadu',
      phone_e164: '+919000000001',
      device_label: 'QA Probe',
    },
    '/api/v1/admin/gateways/{id}/status': { gateway_status: 'active' },
    '/api/v1/sms/inbound': {
      frame: 'Q|001|QA01|1|0|0|0|H|02|0000',
      sender_phone: '+919000000001',
      received_at: '2026-12-24T00:00:00Z',
      gateway_id: 'GW_QA_01',
    },
    '/api/v1/gateways/me/outbox/{id}/ack': { status: 'sent' },
  };

  const endpoints: EndpointContract[] = [];
  for (const [path, methods] of Object.entries(spec.paths)) {
    for (const [methodLower, op] of Object.entries(methods)) {
      const method = methodLower.toUpperCase() as 'GET' | 'POST';
      if (method !== 'GET' && method !== 'POST') continue;
      const allowedRoles = op['x-required-roles'] ?? [];
      const samplePath = path
        .replace('{id}', 'QA_NONEXISTENT_ID')
        .replace('{org}', 'QA_OTHER_ORG');
      endpoints.push({
        method,
        path,
        samplePath,
        allowedRoles,
        body: method === 'POST' ? sampleBodies[path] : undefined,
      });
    }
  }
  return endpoints;
}

describe('KEH-08 RBAC Policy & Portal Routing', () => {
  it('enforces strict web portal routing by cognito:groups', () => {
    expect(resolvePortalRoute(['admin'])).toBe('/admin');
    expect(resolvePortalRoute(['provider'])).toBe('/provider');
    expect(resolvePortalRoute(['dispatcher'])).toBe('/no-access');
    expect(resolvePortalRoute(['field'])).toBe('/no-access');
    expect(resolvePortalRoute(['volunteer_gw'])).toBe('/no-access');
    expect(resolvePortalRoute([])).toBe('/no-access');
  });

  it('defines explicit x-required-roles on every OpenAPI endpoint', () => {
    const matrix = loadOpenApiRoleMatrix();
    expect(matrix.length).toBeGreaterThanOrEqual(15);
    for (const ep of matrix) {
      expect(
        ep.allowedRoles.length,
        `${ep.method} ${ep.path} is missing x-required-roles`,
      ).toBeGreaterThan(0);
    }
  });
});

// Opt-in live staging RBAC tests: skipped unless PACT_API_BASE_URL and at least one role token are set.
const API_BASE = (process.env.PACT_API_BASE_URL ?? '').replace(/\/+$/, '');
const ROLE_TOKENS: Partial<Record<Role, string>> = {
  admin: process.env.PACT_TEST_ADMIN_TOKEN,
  dispatcher: process.env.PACT_TEST_DISPATCHER_TOKEN,
  provider: process.env.PACT_TEST_PROVIDER_TOKEN,
  field: process.env.PACT_TEST_FIELD_TOKEN,
  volunteer_gw: process.env.PACT_TEST_VOLUNTEER_GW_TOKEN,
};
const CONFIGURED_ROLES = ALL_ROLES.filter((r) => Boolean(ROLE_TOKENS[r]));
const HAS_STAGING_RBAC = Boolean(API_BASE) && CONFIGURED_ROLES.length > 0;

describe.skipIf(!HAS_STAGING_RBAC)('KEH-08 Live Staging RBAC (403 enforcement)', () => {
  const matrix = loadOpenApiRoleMatrix();

  for (const role of CONFIGURED_ROLES) {
    const token = ROLE_TOKENS[role]!;
    const forbidden = matrix.filter((ep) => !ep.allowedRoles.includes(role));

    for (const ep of forbidden) {
      it(`returns 403 for role "${role}" on ${ep.method} ${ep.path}`, async () => {
        const resp = await fetch(`${API_BASE}${ep.samplePath}`, {
          method: ep.method,
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'application/json',
            ...(ep.body ? { 'Content-Type': 'application/json' } : {}),
          },
          body: ep.body ? JSON.stringify(ep.body) : undefined,
        });
        expect(resp.status).toBe(403);
      });
    }
  }
});
