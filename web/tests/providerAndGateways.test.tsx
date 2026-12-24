import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../src/auth/AuthContext';
import { userFromTokens } from '../src/auth/jwt';
import type { AuthService, AuthUser, LoginResult } from '../src/auth/types';
import { VolunteerGatewayTable } from '../src/admin/components/VolunteerGatewayTable';
import { fetchAdminGateways } from '../src/admin/api';
import { AdminDashboard } from '../src/admin/AdminDashboard';
import { applyEventToRuns } from '../src/admin/runState';
import type { RunState } from '../src/admin/types';
import { buildMockJwt } from '../src/mocks/mockAuthService';
import { buildFreshMockEvents, MOCK_OFFERS, MOCK_REQUESTS } from '../src/mocks/mockAdminData';
import {
  MOCK_ADMIN_GATEWAYS,
  MOCK_PROVIDER_MATCHES,
  MOCK_PROVIDER_OFFERS,
} from '../src/mocks/mockProviderAndGateways';
import { ProviderPortal } from '../src/provider/ProviderPortal';
import type { RevealMatchResult, UpsertOfferPayload } from '../src/provider/types';

vi.mock('leaflet', () => {
  const noopLayer = {
    addTo: vi.fn().mockReturnThis(),
    bindTooltip: vi.fn().mockReturnThis(),
    on: vi.fn().mockReturnThis(),
    clearLayers: vi.fn(),
  };
  return {
    default: {
      map: vi.fn(() => ({
        remove: vi.fn(),
        fitBounds: vi.fn(),
      })),
      tileLayer: vi.fn(() => noopLayer),
      layerGroup: vi.fn(() => noopLayer),
      circle: vi.fn(() => noopLayer),
      circleMarker: vi.fn(() => noopLayer),
      polyline: vi.fn(() => noopLayer),
      latLngBounds: vi.fn(() => ({})),
    },
  };
});

class AdminStubAuthService implements AuthService {
  private readonly adminUser: AuthUser;

  constructor() {
    const token = buildMockJwt({
      sub: 'admin-sub-1',
      email: 'admin@pact.local',
      'cognito:groups': ['admin'],
      token_use: 'id',
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    this.adminUser = userFromTokens(token, token);
  }

  async getSession(): Promise<AuthUser | null> {
    return this.adminUser;
  }
  async refreshSession(): Promise<AuthUser> {
    return this.adminUser;
  }
  async login(): Promise<LoginResult> {
    return { status: 'authenticated', user: this.adminUser };
  }
  async completeNewPassword(): Promise<AuthUser> {
    return this.adminUser;
  }
  async logout(): Promise<void> {}
}

class ProviderStubAuthService implements AuthService {
  private readonly providerUser: AuthUser;

  constructor() {
    const token = buildMockJwt({
      sub: 'prov-sub-1',
      email: 'provider@pact.local',
      'cognito:groups': ['provider'],
      'custom:org_id': 'NGO_TN_RED_CROSS',
      token_use: 'id',
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    this.providerUser = userFromTokens(token, token);
  }

  async getSession(): Promise<AuthUser | null> {
    return this.providerUser;
  }
  async refreshSession(): Promise<AuthUser> {
    return this.providerUser;
  }
  async login(): Promise<LoginResult> {
    return { status: 'authenticated', user: this.providerUser };
  }
  async completeNewPassword(): Promise<AuthUser> {
    return this.providerUser;
  }
  async logout(): Promise<void> {}
}

describe('PR 3 Provider Portal & Admin Gateways', () => {
  it('handles two-party reveal (waiting for dispatcher -> exact in-memory only) without Confirm Dispatch/Delivered buttons', async () => {
    localStorage.clear();
    sessionStorage.clear();

    let callCount = 0;
    const onRevealOverride = vi.fn(async (matchId: string): Promise<RevealMatchResult> => {
      callCount += 1;
      const base = MOCK_PROVIDER_MATCHES.find((m) => m.match_id === matchId)!;
      if (callCount === 1) {
        return {
          ...base,
          geo_masked: true,
          awaiting_party: 'dispatcher',
        };
      }
      return {
        ...base,
        geo_masked: false,
        exact_location: { lat: 13.0842, lon: 80.2731, accuracy_m: 15 },
        revealed_at: '2026-12-22T09:15:00.000Z',
        revealed_by: 'prov-sub-1',
      };
    });

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new ProviderStubAuthService()}>
          <ProviderPortal
            initialMatches={MOCK_PROVIDER_MATCHES}
            initialOffers={MOCK_PROVIDER_OFFERS}
            onRevealOverride={onRevealOverride}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    // Ensure Confirm Dispatch / Delivered buttons are NOT present
    expect(screen.queryByRole('button', { name: /Confirm Dispatch/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Delivered/i })).not.toBeInTheDocument();

    // Masked coordinates shown initially
    expect(await screen.findByText(/13\.08, 80\.27 \(Masked approximate area\)/i)).toBeInTheDocument();

    // First reveal request -> awaiting dispatcher
    fireEvent.click(screen.getByRole('button', { name: /Request Exact Location Reveal/i }));
    expect(await screen.findByRole('dialog', { name: /Confirm Location Reveal/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Confirm Reveal/i }));

    expect(
      await screen.findByText(/Waiting for the other party \(dispatcher\) to consent/i),
    ).toBeInTheDocument();

    // Second reveal request -> both consented -> exact coordinates in memory only
    fireEvent.click(screen.getByRole('button', { name: /Check \/ Re-submit/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Confirm Reveal/i }));

    expect(await screen.findByText(/13\.0842, 80\.2731/i)).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it('allows updating depot stockpile via StockpileGrid', async () => {
    const savedPayloads: UpsertOfferPayload[] = [];
    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new ProviderStubAuthService()}>
          <ProviderPortal
            initialMatches={MOCK_PROVIDER_MATCHES}
            initialOffers={MOCK_PROVIDER_OFFERS}
            onSaveOfferOverride={async (payload) => {
              savedPayloads.push(payload);
              return MOCK_PROVIDER_OFFERS[0]!;
            }}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    const waterInput = await screen.findByLabelText(/Water Kits quantity/i);
    fireEvent.change(waterInput, { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: /Save Stockpile/i }));

    await waitFor(() => expect(savedPayloads).toHaveLength(1));
    expect(savedPayloads[0]?.provider_id).toBe('NGO_TN_RED_CROSS');
    expect(savedPayloads[0]?.resources.find((r) => r.resource === 'W')?.quantity).toBe(150);
  });

  it('renders VolunteerGatewayTable empty/live state without waiting notice and approve/suspend in mock mode', async () => {
    const onModerate = vi.fn(async () => {});

    const { rerender } = render(
      <VolunteerGatewayTable gateways={[]} isMockMode={false} onModerate={onModerate} />,
    );
    expect(screen.getByText(/No volunteer gateways registered\./i)).toBeInTheDocument();
    expect(screen.queryByText(/Waiting for backend/i)).not.toBeInTheDocument();

    rerender(
      <VolunteerGatewayTable
        gateways={MOCK_ADMIN_GATEWAYS}
        isMockMode={true}
        onModerate={onModerate}
      />,
    );

    expect(screen.getByText(/Moto G Power \(Chennai Central\)/i)).toBeInTheDocument();
    expect(screen.getByText(/42 \/ 39 \/ 1/i)).toBeInTheDocument();

    const approveButtons = screen.getAllByRole('button', { name: /^Approve$/i });
    fireEvent.click(approveButtons[0]!);
    await waitFor(() => expect(onModerate).toHaveBeenCalledWith('GW_TN_02', 'active', undefined));
  });

  it('paginates GET /api/v1/admin/gateways with limit=200 and next_cursor', async () => {
    const calls: string[] = [];
    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const urlStr = String(input);
      calls.push(urlStr);
      const url = new URL(urlStr);
      expect(url.searchParams.get('limit')).toBe('200');
      const cursor = url.searchParams.get('cursor');
      if (!cursor) {
        return new Response(
          JSON.stringify({
            items: [MOCK_ADMIN_GATEWAYS[0]],
            count: 1,
            next_cursor: 'gw-page-2',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(
        JSON.stringify({
          items: [MOCK_ADMIN_GATEWAYS[1]],
          count: 1,
          next_cursor: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    });

    const rows = await fetchAdminGateways(
      'https://api.example.test',
      'jwt-token',
      fetchFn as unknown as typeof fetch,
    );
    expect(rows).toHaveLength(2);
    expect(calls).toHaveLength(2);
    expect(calls[1]).toContain('cursor=gw-page-2');
  });

  it('handles admin side of two-party reveal (waiting for provider -> exact in-memory only)', async () => {
    localStorage.clear();
    sessionStorage.clear();

    const events = buildFreshMockEvents(60);
    let runs: Record<string, RunState> = {};
    for (const ev of events) {
      runs = applyEventToRuns(runs, ev);
    }
    const runId = events[0]!.run_id;
    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: runId,
      seq: 8,
      created_at: new Date().toISOString(),
      agent: 'A10',
      type: 'decision.committed',
      payload: {
        match_id: '01JFQ8Z6M3K9T2V7X4B5N6P8RD',
        uid: '7F3K',
        option_id: 'fastest',
        decided_by: 'admin',
        allocations: [{ provider_id: 'NGO_TN_RED_CROSS', resource: 'W', quantity: 6 }],
        eta_min: 36,
        bulletin: '6 water kits dispatched.',
      },
    });

    let calls = 0;
    const onRevealOverride = vi.fn(async (matchId: string): Promise<RevealMatchResult> => {
      calls += 1;
      const base = MOCK_PROVIDER_MATCHES[0]!;
      if (calls === 1) {
        return {
          ...base,
          match_id: matchId,
          geo_masked: true,
          awaiting_party: 'provider',
        };
      }
      return {
        ...base,
        match_id: matchId,
        geo_masked: false,
        exact_location: { lat: 13.0842, lon: 80.2731, accuracy_m: 15 },
        revealed_at: '2026-12-22T09:16:00.000Z',
        revealed_by: 'admin-sub-1',
      };
    });

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new AdminStubAuthService()}>
          <AdminDashboard
            initialRuns={runs}
            initialOffers={MOCK_OFFERS}
            initialRequests={MOCK_REQUESTS}
            initialGateways={MOCK_ADMIN_GATEWAYS}
            onRevealOverride={onRevealOverride}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: /Approve Location Reveal/i }));
    expect(await screen.findByRole('dialog', { name: /Confirm Location Reveal/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Confirm Reveal/i }));

    expect(
      await screen.findByText(/Waiting for the other party \(provider\) to consent\./i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Check \/ Re-submit Reveal/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Confirm Reveal/i }));

    expect(await screen.findByText(/Exact: 13\.0842, 80\.2731/i)).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
});
