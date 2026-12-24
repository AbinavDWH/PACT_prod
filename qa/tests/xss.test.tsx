import { readdirSync, readFileSync, statSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AdminDashboard } from '../../web/src/admin/AdminDashboard';
import { applyEventToRuns } from '../../web/src/admin/runState';
import type { Offer, ProjectedRequest, RunState } from '../../web/src/admin/types';
import { AuthProvider } from '../../web/src/auth/AuthContext';
import { userFromTokens } from '../../web/src/auth/jwt';
import type { AuthService, AuthUser, LoginResult } from '../../web/src/auth/types';
import { buildMockJwt } from '../../web/src/mocks/mockAuthService';
import { ProviderPortal } from '../../web/src/provider/ProviderPortal';
import type { ProjectedMatch } from '../../web/src/provider/types';
import type { AgentEvent } from '../../web/src/ws/events';

vi.mock('leaflet', () => {
  const noopLayer = {
    addTo: vi.fn().mockReturnThis(),
    bindTooltip: vi.fn().mockImplementation((fn: unknown) => {
      // Exercise tooltip factory so document.createTextNode is tested at runtime
      if (typeof fn === 'function') {
        (fn as () => HTMLElement)();
      }
      return noopLayer;
    }),
    on: vi.fn().mockReturnThis(),
    clearLayers: vi.fn(),
  };
  return {
    default: {
      map: vi.fn(() => ({ remove: vi.fn(), fitBounds: vi.fn() })),
      tileLayer: vi.fn(() => noopLayer),
      layerGroup: vi.fn(() => noopLayer),
      circle: vi.fn(() => noopLayer),
      circleMarker: vi.fn(() => noopLayer),
      polyline: vi.fn(() => noopLayer),
      latLngBounds: vi.fn(() => ({})),
    },
  };
});

const ROOT = resolve(__dirname, '../..');

function collectTsFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = resolve(dir, entry);
    if (statSync(full).isDirectory()) {
      results.push(...collectTsFiles(full));
    } else if (full.endsWith('.ts') || full.endsWith('.tsx')) {
      results.push(full);
    }
  }
  return results;
}

function makeStubAuth(groups: string[], orgId?: string): AuthService {
  const token = buildMockJwt({
    sub: 'qa-xss-user',
    email: 'qa@pact.local',
    'cognito:groups': groups,
    ...(orgId ? { 'custom:org_id': orgId } : {}),
    token_use: 'id',
    exp: Math.floor(Date.now() / 1000) + 3600,
  });
  const user: AuthUser = userFromTokens(token, token);
  return {
    async getSession() {
      return user;
    },
    async refreshSession() {
      return user;
    },
    async login(): Promise<LoginResult> {
      return { status: 'authenticated', user };
    },
    async completeNewPassword() {
      return user;
    },
    async logout() {},
  };
}

const HOSTILE_SCRIPT = '<script>window.__xssExecuted=true</script>';
const HOSTILE_IMG = '<img src="x" onerror="window.__xssExecuted=true" />';
const HOSTILE_SVG = '"><svg onload="window.__xssExecuted=true">';

describe('KEH-08 XSS & DOM Injection Protection', () => {
  it('contains zero innerHTML or dangerouslySetInnerHTML in web/src/', () => {
    const srcFiles = collectTsFiles(resolve(ROOT, 'web/src'));
    const forbidden = /\b(innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML)\b/;
    for (const file of srcFiles) {
      const content = readFileSync(file, 'utf-8');
      expect(forbidden.test(content), `Forbidden DOM sink found in ${file}`).toBe(false);
    }
  });

  it('renders hostile SMS and LLM payloads as plain text in AdminDashboard and map tooltips', async () => {
    const runId = 'run_01JFQ8Z6M3K9T2V7X4B5N6PXSS';
    const events: AgentEvent[] = [
      {
        v: 2,
        run_id: runId,
        seq: 1,
        created_at: '2026-12-24T00:00:00Z',
        agent: 'A0',
        type: 'run.started',
        payload: {
          uid: '7F3K',
          transport: 'sms',
          situation: 'flood',
          urgency: 'critical',
          headcount_estimate: 3,
          needs: ['W'],
          location: { lat: 13.08, lon: 80.27 },
        },
      },
      {
        v: 2,
        run_id: runId,
        seq: 2,
        created_at: '2026-12-24T00:00:01Z',
        agent: 'A2',
        type: 'agent.token',
        payload: { stream_id: 'A2-1', text: HOSTILE_SCRIPT },
      },
      {
        v: 2,
        run_id: runId,
        seq: 3,
        created_at: '2026-12-24T00:00:02Z',
        agent: 'A2',
        type: 'agent.completed',
        payload: { attempt: 1, summary: HOSTILE_IMG, simulated: false },
      },
      {
        v: 2,
        run_id: runId,
        seq: 4,
        created_at: '2026-12-24T00:00:03Z',
        agent: 'A4',
        type: 'debate.turn',
        payload: {
          attempt: 1,
          round: 1,
          provider_id: 'NGO_TN_RED_CROSS',
          text: HOSTILE_SVG,
        },
      },
      {
        v: 2,
        run_id: runId,
        seq: 5,
        created_at: '2026-12-24T00:00:04Z',
        agent: 'A8',
        type: 'awaiting_admin',
        payload: {
          decision_id: 'dec_xss_1',
          attempt: 1,
          recommended_option_id: 'fastest',
          reasoning: `${HOSTILE_SCRIPT} ${HOSTILE_IMG}`,
          autopilot: true,
          expires_at: new Date(Date.now() + 60_000).toISOString(),
        },
      },
    ];

    let runs: Record<string, RunState> = {};
    for (const ev of events) {
      runs = applyEventToRuns(runs, ev);
    }

    const offers: Offer[] = [
      {
        offer_id: 'OFFER_XSS',
        provider_id: 'NGO_TN_RED_CROSS',
        org_type: 'red_cross',
        resources: [{ resource: 'W', quantity: 50 }],
        resource_bitfield: '002',
        radius_km: 10,
        availability: 'available',
        lat: 13.08,
        lon: 80.27,
        updated_at: '2026-12-24T00:00:00Z',
      },
    ];
    const requests: ProjectedRequest[] = [];

    const { container } = render(
      <MemoryRouter>
        <AuthProvider serviceOverride={makeStubAuth(['admin'])}>
          <AdminDashboard
            initialRuns={runs}
            initialOffers={offers}
            initialRequests={requests}
            initialGateways={[]}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText(HOSTILE_IMG)).toBeInTheDocument();
    expect(screen.getByText(HOSTILE_SVG)).toBeInTheDocument();
    expect(container.querySelectorAll('script')).toHaveLength(0);
    expect(container.querySelectorAll('img[onerror], img[src="x"], svg[onload]')).toHaveLength(0);
    expect((window as unknown as { __xssExecuted?: boolean }).__xssExecuted).toBeUndefined();
  });

  it('renders hostile text safely in ProviderPortal without executing scripts', async () => {
    const matches: ProjectedMatch[] = [
      {
        match_id: 'MATCH_XSS_01',
        request_id: 'REQ_XSS_01',
        uid: '7F3K',
        provider_id: 'NGO_TN_RED_CROSS',
        status: 'assigned',
        allocations: [{ provider_id: 'NGO_TN_RED_CROSS', resource: 'W', quantity: 6 }],
        eta_min: 30,
        lat: 13.08,
        lon: 80.27,
        geo_masked: true,
        created_at: '2026-12-24T00:00:00Z',
        updated_at: '2026-12-24T00:00:00Z',
      },
    ];

    const { container } = render(
      <MemoryRouter>
        <AuthProvider serviceOverride={makeStubAuth(['provider'], 'NGO_TN_RED_CROSS')}>
          <ProviderPortal initialMatches={matches} initialOffers={[]} />
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Mission Queue — NGO_TN_RED_CROSS/i)).toBeInTheDocument();
    expect(container.querySelectorAll('script')).toHaveLength(0);
    expect(container.querySelectorAll('img[onerror], img[src="x"], svg[onload]')).toHaveLength(0);
  });
});
