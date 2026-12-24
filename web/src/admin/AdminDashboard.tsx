import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, LogOut, Radio, RefreshCw, AlertTriangle, Eye, ShieldCheck, Clock } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';
import { getAppConfig } from '../config/env';
import { revealMatchLocation } from '../provider/api';
import { RevealConfirmModal } from '../provider/components/RevealConfirmModal';
import type { ExactLocation, RevealMatchResult } from '../provider/types';
import { AgentWsClient, type WsConnectionStatus } from '../ws/client';
import type { AgentEvent, OptionId } from '../ws/events';
import type { GatewayRow } from '../provider/types';
import {
  fetchAdminGateways,
  fetchOffers,
  fetchRequests,
  moderateGatewayStatus,
  submitAdminDecisionAction,
} from './api';
import { AdminGateBar } from './components/AdminGateBar';
import { AgentTerminalAndDebate } from './components/AgentTerminalAndDebate';
import { InspectRouteModal } from './components/InspectRouteModal';
import { OperationsMap } from './components/OperationsMap';
import { PipelineRail } from './components/PipelineRail';
import { TelemetryCards } from './components/TelemetryCards';
import { VolunteerGatewayTable } from './components/VolunteerGatewayTable';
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
  initialGateways,
  onSubmitActionOverride,
  onRevealOverride,
}: {
  initialRuns?: Record<string, RunState>;
  initialOffers?: Offer[];
  initialRequests?: ProjectedRequest[];
  initialGateways?: GatewayRow[];
  onSubmitActionOverride?: (
    runId: string,
    decisionId: string,
    payload: AdminDecisionActionRequest,
  ) => Promise<void>;
  onRevealOverride?: (matchId: string, reason?: string) => Promise<RevealMatchResult>;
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
  const [gateways, setGateways] = useState<GatewayRow[]>(initialGateways ?? []);
  const [gatewaysError, setGatewaysError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!initialRuns);
  const [inspectTarget, setInspectTarget] = useState<RouteInspectionTarget | null>(null);

  // Exact revealed coordinates are held strictly in memory — NEVER persisted to browser storage.
  const [revealedLocations, setRevealedLocations] = useState<Record<string, ExactLocation>>({});
  const [awaitingPartyByMatch, setAwaitingPartyByMatch] = useState<
    Record<string, 'provider' | 'dispatcher'>
  >({});
  const [revealTarget, setRevealTarget] = useState<{ matchId: string; uid: string } | null>(null);
  const [revealSubmitting, setRevealSubmitting] = useState(false);
  const [revealError, setRevealError] = useState<string | null>(null);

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
        const { MOCK_ADMIN_GATEWAYS } = await import('../mocks/mockProviderAndGateways');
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
          setGateways(MOCK_ADMIN_GATEWAYS);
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
        const [loadedOffers, loadedRequests, loadedGateways] = await Promise.all([
          fetchOffers(config.apiBaseUrl, token),
          fetchRequests(config.apiBaseUrl, token),
          fetchAdminGateways(config.apiBaseUrl, token).catch((err: unknown) => {
            if (!cancelled) {
              setGatewaysError(err instanceof Error ? err.message : 'Failed to load gateways');
            }
            return [] as GatewayRow[];
          }),
        ]);
        if (!cancelled) {
          setOffers(loadedOffers);
          setRequests(loadedRequests);
          setGateways(loadedGateways);
        }
      } catch (err) {
        if (!cancelled) {
          setWsError(err instanceof Error ? err.message : 'Failed to load initial map data');
        }
      }

      if (cancelled) return;

      const client = new AgentWsClient({
        wsUrl: config.wsUrl,
        apiBaseUrl: config.apiBaseUrl,
        getFreshToken,
        onEvent: (ev) => {
          if (!cancelled) pushEvent(ev);
        },
        onStatusChange: (status, errMsg) => {
          if (cancelled) return;
          setWsStatus(status);
          setWsError(errMsg ?? null);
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

  const handleModerateGateway = useCallback(
    async (gatewayId: string, status: 'active' | 'suspended', reason?: string) => {
      if (import.meta.env.DEV && isMockMode) {
        setGateways((prev) =>
          prev.map((gw) =>
            gw.gateway_id === gatewayId
              ? {
                  ...gw,
                  gateway_status: status,
                  connection_state: status === 'suspended' ? 'offline' : gw.connection_state,
                  reason: reason ?? null,
                }
              : gw,
          ),
        );
        return;
      }
      const token = await getFreshToken();
      const updated = await moderateGatewayStatus(
        config.apiBaseUrl,
        token,
        gatewayId,
        status,
        reason,
      );
      setGateways((prev) => prev.map((gw) => (gw.gateway_id === gatewayId ? updated : gw)));
    },
    [config.apiBaseUrl, getFreshToken, isMockMode],
  );

  const handleConfirmReveal = useCallback(
    async (reason?: string) => {
      if (!revealTarget) return;
      setRevealSubmitting(true);
      setRevealError(null);
      try {
        let result: RevealMatchResult;
        if (onRevealOverride) {
          result = await onRevealOverride(revealTarget.matchId, reason);
        } else if (import.meta.env.DEV && isMockMode) {
          const alreadyWaiting = awaitingPartyByMatch[revealTarget.matchId] === 'provider';
          if (!alreadyWaiting) {
            result = {
              match_id: revealTarget.matchId,
              request_id: 'REQ_MOCK',
              uid: revealTarget.uid,
              provider_id: 'NGO_TN_RED_CROSS',
              status: 'assigned',
              allocations: [],
              eta_min: 36,
              lat: 13.08,
              lon: 80.27,
              geo_masked: true,
              awaiting_party: 'provider',
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            };
          } else {
            result = {
              match_id: revealTarget.matchId,
              request_id: 'REQ_MOCK',
              uid: revealTarget.uid,
              provider_id: 'NGO_TN_RED_CROSS',
              status: 'assigned',
              allocations: [],
              eta_min: 36,
              lat: 13.0842,
              lon: 80.2731,
              geo_masked: false,
              exact_location: { lat: 13.0842, lon: 80.2731, accuracy_m: 15 },
              revealed_at: new Date().toISOString(),
              revealed_by: user?.uid ?? 'admin',
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            };
          }
        } else {
          const token = await getFreshToken();
          result = await revealMatchLocation(
            config.apiBaseUrl,
            token,
            revealTarget.matchId,
            reason,
          );
        }

        if (!result.geo_masked && result.exact_location) {
          setRevealedLocations((prev) => ({
            ...prev,
            [result.match_id]: result.exact_location!,
          }));
          setAwaitingPartyByMatch((prev) => {
            const copy = { ...prev };
            delete copy[result.match_id];
            return copy;
          });
        } else if (result.awaiting_party) {
          setAwaitingPartyByMatch((prev) => ({
            ...prev,
            [result.match_id]: result.awaiting_party!,
          }));
        }
        setRevealTarget(null);
      } catch (err) {
        setRevealError(err instanceof Error ? err.message : 'Failed to submit reveal');
      } finally {
        setRevealSubmitting(false);
      }
    },
    [awaitingPartyByMatch, config.apiBaseUrl, getFreshToken, isMockMode, onRevealOverride, revealTarget, user?.uid],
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
            {activeRun.committed?.match_id && (
              <section
                aria-label="Admin Location Reveal"
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: '10px',
                  padding: '0.85rem 1rem',
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '0.75rem',
                }}
              >
                <div style={{ fontSize: '0.84rem' }}>
                  <strong>Match {activeRun.committed.match_id}</strong> · Two-Party Location Reveal
                  {revealedLocations[activeRun.committed.match_id] ? (
                    <span style={{ marginLeft: '0.6rem', color: '#6ee7b7', fontWeight: 600 }}>
                      <ShieldCheck size={14} style={{ verticalAlign: 'text-bottom' }} /> Exact:{' '}
                      {revealedLocations[activeRun.committed.match_id]!.lat.toFixed(4)},{' '}
                      {revealedLocations[activeRun.committed.match_id]!.lon.toFixed(4)} (in-memory
                      only)
                    </span>
                  ) : awaitingPartyByMatch[activeRun.committed.match_id] ? (
                    <span style={{ marginLeft: '0.6rem', color: '#fcd34d' }}>
                      <Clock size={14} style={{ verticalAlign: 'text-bottom' }} /> Waiting for the
                      other party ({awaitingPartyByMatch[activeRun.committed.match_id]}) to consent.
                    </span>
                  ) : (
                    <span style={{ marginLeft: '0.6rem', color: 'var(--text-secondary)' }}>
                      Coordinates masked until both dispatcher/admin and provider consent.
                    </span>
                  )}
                </div>

                {!revealedLocations[activeRun.committed.match_id] && (
                  <button
                    type="button"
                    onClick={() => {
                      setRevealError(null);
                      setRevealTarget({
                        matchId: activeRun.committed!.match_id,
                        uid: activeRun.committed!.uid,
                      });
                    }}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '0.4rem',
                      padding: '0.45rem 0.85rem',
                      borderRadius: '8px',
                      border: 'none',
                      background: 'var(--accent-blue)',
                      color: '#fff',
                      fontWeight: 600,
                      fontSize: '0.82rem',
                      cursor: 'pointer',
                    }}
                  >
                    <Eye size={14} />
                    {awaitingPartyByMatch[activeRun.committed.match_id]
                      ? 'Check / Re-submit Reveal'
                      : 'Approve Location Reveal'}
                  </button>
                )}
              </section>
            )}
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
            <VolunteerGatewayTable
              gateways={gateways}
              loading={loading}
              loadError={gatewaysError}
              isMockMode={isMockMode}
              onModerate={handleModerateGateway}
            />
          </>
        )}
        {!activeRun && !loading && (
          <VolunteerGatewayTable
            gateways={gateways}
            loading={loading}
            loadError={gatewaysError}
            isMockMode={isMockMode}
            onModerate={handleModerateGateway}
          />
        )}
      </main>

      {inspectTarget && (
        <InspectRouteModal target={inspectTarget} onClose={() => setInspectTarget(null)} />
      )}
      {revealTarget && (
        <RevealConfirmModal
          matchId={revealTarget.matchId}
          uid={revealTarget.uid}
          submitting={revealSubmitting}
          error={revealError}
          onConfirm={handleConfirmReveal}
          onCancel={() => setRevealTarget(null)}
        />
      )}
    </div>
  );
}
