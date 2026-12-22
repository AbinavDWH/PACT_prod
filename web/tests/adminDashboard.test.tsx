import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../src/auth/AuthContext';
import { userFromTokens } from '../src/auth/jwt';
import type { AuthService, AuthUser, LoginResult } from '../src/auth/types';
import { AdminDashboard } from '../src/admin/AdminDashboard';
import { applyEventToRuns } from '../src/admin/runState';
import type { AdminDecisionActionRequest, RunState } from '../src/admin/types';
import { buildMockJwt } from '../src/mocks/mockAuthService';
import { buildFreshMockEvents, MOCK_OFFERS, MOCK_REQUESTS } from '../src/mocks/mockAdminData';
import { MOCK_RUN_ID } from '../src/mocks/mockEvents';
import type { AgentEvent } from '../src/ws/events';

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

function buildStateFromEvents(events: AgentEvent[]): Record<string, RunState> {
  let state: Record<string, RunState> = {};
  for (const ev of events) {
    state = applyEventToRuns(state, ev);
  }
  return state;
}

describe('PR 2 Admin Dashboard & A8 Gate', () => {
  it('restores pending A8 Gate bar on reload from replayed events and closes only on decision.committed', async () => {
    const events = buildFreshMockEvents(60);
    const initialRuns = buildStateFromEvents(events);
    expect(initialRuns[MOCK_RUN_ID]?.pendingDecision?.decisionId).toBe(
      'dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_1',
    );

    const submittedCalls: AdminDecisionActionRequest[] = [];
    const onSubmitActionOverride = vi.fn(
      async (_runId: string, _decId: string, payload: AdminDecisionActionRequest) => {
        submittedCalls.push(payload);
      },
    );

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new AdminStubAuthService()}>
          <AdminDashboard
            initialRuns={initialRuns}
            initialOffers={MOCK_OFFERS}
            initialRequests={MOCK_REQUESTS}
            onSubmitActionOverride={onSubmitActionOverride}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    // Gate bar is visible with Approve button
    const approveBtn = await screen.findByRole('button', { name: /^Approve$/i });
    expect(approveBtn).toBeEnabled();

    // Click Approve -> HTTP completes, but gate bar stays open awaiting decision.committed
    fireEvent.click(approveBtn);
    await waitFor(() => expect(submittedCalls).toEqual([{ action: 'approve' }]));
    expect(screen.getByText(/awaiting pipeline confirmation/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Approve$/i })).toBeDisabled();
  });

  it('supports override plan and pin provider actions', async () => {
    const events = buildFreshMockEvents(60);
    const initialRuns = buildStateFromEvents(events);
    const submitted: AdminDecisionActionRequest[] = [];

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new AdminStubAuthService()}>
          <AdminDashboard
            initialRuns={initialRuns}
            initialOffers={MOCK_OFFERS}
            initialRequests={MOCK_REQUESTS}
            onSubmitActionOverride={async (_r, _d, payload) => {
              submitted.push(payload);
            }}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: /Override Plan/i }));
    fireEvent.change(screen.getByLabelText(/Select Plan/i), { target: { value: 'max_coverage' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm Override/i }));

    await waitFor(() =>
      expect(submitted[0]).toEqual({ action: 'override', selected_option_id: 'max_coverage' }),
    );
  });

  it('handles reject -> replan.triggered -> attempt 2 awaiting_admin in state reducer', () => {
    const events = buildFreshMockEvents(60);
    let runs = buildStateFromEvents(events);
    expect(runs[MOCK_RUN_ID]?.pendingDecision?.attempt).toBe(1);

    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 8,
      created_at: new Date().toISOString(),
      agent: 'A11',
      type: 'replan.triggered',
      payload: {
        decision_id: 'dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_1',
        attempt: 2,
        excluded_provider_ids: ['NGO_TN_RED_CROSS'],
        reason: 'Road blocked',
      },
    });
    expect(runs[MOCK_RUN_ID]?.pendingDecision).toBeNull();
    expect(runs[MOCK_RUN_ID]?.replans).toHaveLength(1);

    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 9,
      created_at: new Date().toISOString(),
      agent: 'A8',
      type: 'awaiting_admin',
      payload: {
        decision_id: 'dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_2',
        attempt: 2,
        recommended_option_id: 'max_coverage',
        reasoning: 'Replan attempt 2',
        autopilot: true,
        expires_at: new Date(Date.now() + 60_000).toISOString(),
      },
    });
    expect(runs[MOCK_RUN_ID]?.pendingDecision?.attempt).toBe(2);
    expect(runs[MOCK_RUN_ID]?.pendingDecision?.decisionId).toBe('dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_2');
  });

  it('disables actions and shows "Waiting for server..." when expires_at reaches zero', async () => {
    vi.useFakeTimers();
    const events = buildFreshMockEvents(1);
    const initialRuns = buildStateFromEvents(events);

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new AdminStubAuthService()}>
          <AdminDashboard
            initialRuns={initialRuns}
            initialOffers={MOCK_OFFERS}
            initialRequests={MOCK_REQUESTS}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });

    expect(screen.getByText(/Waiting for server\.\.\./i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Approve$/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Reject$/i })).toBeDisabled();
    vi.useRealTimers();
  });

  it('groups concurrent runs separately and opens Inspect Route modal with non-road-route label', async () => {
    const events = buildFreshMockEvents(60);
    // Mark A2 simulated: true on run 1
    events[3] = {
      ...events[3]!,
      agent: 'A2',
      type: 'agent.completed',
      payload: { attempt: 1, summary: 'Simulated triage', simulated: true },
    };
    const secondRunId = 'run_01JFQ8Z6M3K9T2V7X4B5N6P999';
    const secondRunStart: AgentEvent = {
      ...events[0]!,
      run_id: secondRunId,
      seq: 1,
      payload: {
        uid: '9Z1M',
        transport: 'http',
        situation: 'earthquake',
        urgency: 'high',
        headcount_estimate: 12,
        needs: ['M'],
        location: { lat: 11.75, lon: 79.77 },
      },
    };
    const initialRuns = buildStateFromEvents([...events, secondRunStart]);

    render(
      <MemoryRouter>
        <AuthProvider serviceOverride={new AdminStubAuthService()}>
          <AdminDashboard
            initialRuns={initialRuns}
            initialOffers={MOCK_OFFERS}
            initialRequests={MOCK_REQUESTS}
          />
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Contains Simulated Output/i)).toBeInTheDocument();

    // Open Inspect Route modal
    const inspectButtons = screen.getAllByRole('button', { name: /Inspect Route/i });
    fireEvent.click(inspectButtons[0]!);
    expect(await screen.findByRole('dialog', { name: /Inspect Route/i })).toBeInTheDocument();
    expect(screen.getByText(/not a road route/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Close$/i }));

    // Switch to concurrent run 2
    fireEvent.click(screen.getByRole('button', { name: /9Z1M/i }));
    expect(screen.getByText(/earthquake \(high\)/i)).toBeInTheDocument();
  });
});
