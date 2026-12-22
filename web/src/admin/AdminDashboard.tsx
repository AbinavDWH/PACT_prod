import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, LogOut, Radio, RefreshCw, AlertTriangle } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';
import { getAppConfig } from '../config/env';
import { AgentWsClient, type WsConnectionStatus } from '../ws/client';
import type { AgentEvent, OptionId } from '../ws/events';
import { fetchOffers, fetchRequests, submitAdminDecisionAction } from './api';
import { AdminGateBar } from './components/AdminGateBar';
import { AgentTerminalAndDebate } from './components/AgentTerminalAndDebate';
import { InspectRouteModal } from './components/InspectRouteModal';
import { OperationsMap } from './components/OperationsMap';
import { PipelineRail } from './components/PipelineRail';
import { TelemetryCards } from './components/TelemetryCards';
import { applyEventToRuns, markDecisionSubmitted } from './runState';
import type {
  AdminDecisionActionRequest,
  Offer,
  ProjectedRequest,
  RouteInspectionTarget,
  RunState,
} from './types';

export function AdminDashboard({
  initialRuns,
  initialOffers,
  initialRequests,
  onSubmitActionOverride,
}: {
  initialRuns?: Record<string, RunState>;
  initialOffers?: Offer[];
  initialRequests?: ProjectedRequest[];
  onSubmitActionOverride?: (
    runId: string,
    decisionId: string,
    payload: AdminDecisionActionRequest,
  ) => Promise<void>;
} = {}) {
  const { user, logout, getFreshToken, isMockMode } = useAuth();
  const config = useMemo(() => getAppConfig(), []);

  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>('disconnected');
  const [wsError, setWsError] = useState<string | null>(null);
  const [runs, setRuns] = useState<Record<string, RunState>>(initialRuns ?? {});
  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => {
    const keys = Object.keys(initialRuns ?? {});
    return keys[0] ?? null;
  });
  const [offers, setOffers] = useState<Offer[]>(initialOffers ?? []);
  const [requests, setRequests] = useState<ProjectedRequest[]>(initialRequests ?? []);
  const [loading, setLoading] = useState(!initialRuns);
  const [inspectTarget, setInspectTarget] = useState<RouteInspectionTarget | null>(null);

  const clientRef = useRef<AgentWsClient | null>(null);

  const pushEvent = useCallback((ev: AgentEvent) => {
    setRuns((prev) => applyEventToRuns(prev, ev));
    setSelectedRunId((prevSelected) => prevSelected ?? ev.run_id);
  }, []);

  useEffect(() => {
    if (initialRuns) return;
    let cancelled = false;

    async function init() {
      setLoading(true);
      if (import.meta.env.DEV && isMockMode) {
        const { buildFreshMockEvents, MOCK_OFFERS, MOCK_REQUESTS } = await import(
          '../mocks/mockAdminData'
        );
        if (!cancelled) {
          let state: Record<string, RunState> = {};
          const mockEvents = buildFreshMockEvents(90);
          for (const ev of mockEvents) {
            state = applyEventToRuns(state, ev);
          }
          setRuns(state);
          setSelectedRunId(mockEvents[0]?.run_id ?? null);
          setOffers(MOCK_OFFERS);
          setRequests(MOCK_REQUESTS);
          setWsStatus('connected');
          setWsError(null);
          setLoading(false);
        }
        return;
      }

      if (!config.wsUrl || !config.apiBaseUrl) {
        if (!cancelled) {
          setWsStatus('error');
          setWsError('Missing VITE_WS_URL or VITE_API_BASE_URL configuration.');
          setLoading(false);
        }
        return;
      }

      try {
        const token = await getFreshToken();
        const [loadedOffers, loadedRequests] = await Promise.all([
          fetchOffers(config.apiBaseUrl, token),
          fetchRequests(config.apiBaseUrl, token),
        ]);
        if (!cancelled) {
          setOffers(loadedOffers);
          setRequests(loadedRequests);
        }
      } catch (err) {
        if (!cancelled) {
          setWsError(err instanceof Error ? err.message : 'Failed to load initial map data');
        }
      }

      const client = new AgentWsClient({
        wsUrl: config.wsUrl,
        apiBaseUrl: config.apiBaseUrl,
        getFreshToken,
        onEvent: pushEvent,
        onStatusChange: (status, errMsg) => {
          setWsStatus(status);
          if (errMsg) setWsError(errMsg);
          if (status === 'connected' || status === 'error') {
            setLoading(false);
          }
        },
      });
      clientRef.current = client;
      client.start();
    }

    void init();

    return () => {
      cancelled = true;
      clientRef.current?.stop();
      clientRef.current = null;
    };
  }, [config.apiBaseUrl, config.wsUrl, getFreshToken, initialRuns, isMockMode, pushEvent]);

  const handleDecisionAction = useCallback(
    async (runId: string, decisionId: string, payload: AdminDecisionActionRequest) => {
      if (onSubmitActionOverride) {
        setRuns((prev) => markDecisionSubmitted(prev, runId, decisionId, payload.action));
        await onSubmitActionOverride(runId, decisionId, payload);
        return;
      }

      if (import.meta.env.DEV && isMockMode) {
        const currentRun = runs[runId];
        if (!currentRun) return;
        setRuns((prev) => markDecisionSubmitted(prev, runId, decisionId, payload.action));

        const nextSeq = currentRun.lastSeq + 1;
        const nowIso = new Date().toISOString();

        if (payload.action === 'reject') {
          setTimeout(() => {
            pushEvent({
              v: 2,
              run_id: runId,
              seq: nextSeq,
              created_at: nowIso,
              agent: 'A11',
              type: 'replan.triggered',
              payload: {
                decision_id: decisionId,
                attempt: ((currentRun.currentAttempt + 1) as 2 | 3 | 4),
                excluded_provider_ids: ['NGO_TN_RED_CROSS'],
                reason: payload.reason ?? 'Rejected by admin',
              },
            });
            pushEvent({
              v: 2,
              run_id: runId,
              seq: nextSeq + 1,
              created_at: new Date().toISOString(),
              agent: 'A5',
              type: 'options.proposed',
              payload: {
                attempt: ((currentRun.currentAttempt + 1) as 2 | 3 | 4),
                options: [
                  {
                    option_id: 'max_coverage',
                    allocations: [{ provider_id: 'GOV_TN_NDRF', resource: 'W', quantity: 6 }],
                    coverage_ratio: 1.0,
                    eta_min: 48,
                  },
                ],
              },
            });
            pushEvent({
              v: 2,
              run_id: runId,
              seq: nextSeq + 2,
              created_at: new Date().toISOString(),
              agent: 'A8',
              type: 'awaiting_admin',
              payload: {
                decision_id: `${decisionId}_r2`,
                attempt: ((currentRun.currentAttempt + 1) as 2 | 3 | 4),
                recommended_option_id: 'max_coverage',
                reasoning: 'Re-planned excluding NGO_TN_RED_CROSS.',
                autopilot: true,
                expires_at: new Date(Date.now() + 90_000).toISOString(),
              },
            });
          }, 150);
          return;
        }

        const chosenOption: OptionId =
          payload.selected_option_id ??
          currentRun.pendingDecision?.recommendedOptionId ??
          'fastest';
        setTimeout(() => {
          pushEvent({
            v: 2,
            run_id: runId,
            seq: nextSeq,
            created_at: nowIso,
            agent: 'A10',
            type: 'decision.committed',
            payload: {
              match_id: '01JFQ8Z6M3K9T2V7X4B5N6P8RD',
              uid: currentRun.uid ?? '7F3K',
              option_id: chosenOption,
              decided_by: 'admin',
              allocations: [
                {
                  provider_id: payload.pinned_provider_id ?? 'NGO_TN_RED_CROSS',
                  resource: 'W',
                  quantity: 6,
                },
              ],
              eta_min: 36,
              bulletin: '6 water kits dispatched.',
            },
          });
          pushEvent({
            v: 2,
            run_id: runId,
            seq: nextSeq + 1,
            created_at: new Date().toISOString(),
            agent: 'A10',
            type: 'run.completed',
            payload: {
              outcome: 'committed',
              match_id: '01JFQ8Z6M3K9T2V7X4B5N6P8RD',
              error: null,
            },
          });
        }, 150);
        return;
      }

      const token = await getFreshToken();
      await submitAdminDecisionAction(config.apiBaseUrl, token, decisionId, payload);
      setRuns((prev) => markDecisionSubmitted(prev, runId, decisionId, payload.action));
    },
    [config.apiBaseUrl, getFreshToken, isMockMode, onSubmitActionOverride, pushEvent, runs],
  );

  const runList = useMemo(
    () => Object.values(runs).sort((a, b) => b.createdAt.localeCompare(a.createdAt)),
    [runs],
  );
  const activeRun = (selectedRunId ? runs[selectedRunId] : undefined) ?? runList[0] ?? null;

  return (
    <div style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
      <header
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.9rem 1.5rem',
          background: 'var(--bg-surface)',
          borderBottom: '1px solid var(--border-subtle)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <Activity size={22} color="#3b82f6" />
          <div>
            <strong style={{ fontSize: '1rem' }}>PACT v2 Admin Operations</strong>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
              {user?.email ?? user?.uid} · Role: admin
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '1rem' }}>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '0.4rem',
              fontSize: '0.8rem',
              padding: '0.3rem 0.65rem',
              borderRadius: '999px',
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border-subtle)',
            }}
          >
            <Radio
              size={14}
              color={
                wsStatus === 'connected'
                  ? '#10b981'
                  : wsStatus === 'error'
                    ? '#ef4444'
                    : '#f59e0b'
              }
            />
            WS: {wsStatus}
          </span>

          <button
            type="button"
            onClick={() => void logout()}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '0.4rem',
              padding: '0.45rem 0.9rem',
              borderRadius: '8px',
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-elevated)',
              color: 'var(--text-primary)',
              cursor: 'pointer',
              fontSize: '0.85rem',
            }}
          >
            <LogOut size={15} />
            Sign Out
          </button>
        </div>
      </header>

      <main
        style={{
          padding: '1.25rem 1.5rem',
          maxWidth: '1280px',
          width: '100%',
          margin: '0 auto',
          display: 'grid',
          gap: '1rem',
        }}
      >
        {wsError && (
          <div
            role="alert"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.6rem',
              padding: '0.85rem 1rem',
              borderRadius: '8px',
              background: 'rgba(239, 68, 68, 0.12)',
              border: '1px solid rgba(239, 68, 68, 0.4)',
              color: '#fca5a5',
              fontSize: '0.85rem',
            }}
          >
            <AlertTriangle size={16} />
            <span>{wsError}</span>
          </div>
        )}

        {loading ? (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.5rem',
              color: 'var(--text-secondary)',
              padding: '2rem',
              justifyContent: 'center',
            }}
          >
            <RefreshCw size={16} />
            <span>Connecting to agent stream and replaying history...</span>
          </div>
        ) : !activeRun ? (
          <section
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              borderRadius: '12px',
              padding: '2rem',
              textAlign: 'center',
              color: 'var(--text-secondary)',
            }}
          >
            No active or recent pipeline runs yet. Incoming SOS runs will appear here automatically.
          </section>
        ) : (
          <>
            {runList.length > 1 && (
              <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                {runList.map((r) => (
                  <button
                    key={r.runId}
                    type="button"
                    onClick={() => setSelectedRunId(r.runId)}
                    style={{
                      padding: '0.4rem 0.75rem',
                      borderRadius: '8px',
                      border: `1px solid ${
                        r.runId === activeRun.runId ? 'var(--accent-blue)' : 'var(--border-subtle)'
                      }`,
                      background:
                        r.runId === activeRun.runId ? 'var(--bg-elevated)' : 'var(--bg-surface)',
                      color: 'var(--text-primary)',
                      fontSize: '0.8rem',
                      cursor: 'pointer',
                    }}
                  >
                    {r.uid ?? r.runId.slice(0, 12)} · {r.situation ?? 'run'}
                    {r.pendingDecision ? ' [A8]' : ''}
                  </button>
                ))}
              </div>
            )}

            {activeRun.pendingDecision && (
              <AdminGateBar
                runId={activeRun.runId}
                decision={activeRun.pendingDecision}
                proposedOptions={activeRun.proposedOptions}
                offers={offers}
                onSubmitAction={handleDecisionAction}
              />
            )}

            <TelemetryCards run={activeRun} />
            <PipelineRail run={activeRun} />
            <OperationsMap
              offers={offers}
              requests={requests}
              activeRun={activeRun}
              onInspectRoute={setInspectTarget}
            />
            <AgentTerminalAndDebate
              run={activeRun}
              offers={offers}
              onInspectRoute={setInspectTarget}
            />
          </>
        )}
      </main>

      {inspectTarget && (
        <InspectRouteModal target={inspectTarget} onClose={() => setInspectTarget(null)} />
      )}
    </div>
  );
}
