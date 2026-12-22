import { Terminal, MessageSquare, Layers, Route } from 'lucide-react';
import { RESOURCE_LABELS, type Offer, type RouteInspectionTarget, type RunState } from '../types';
import type { SolverOption } from '../../ws/events';

export function AgentTerminalAndDebate({
  run,
  offers,
  onInspectRoute,
}: {
  run: RunState;
  offers: Offer[];
  onInspectRoute: (target: RouteInspectionTarget) => void;
}) {
  const streamEntries = Object.entries(run.streams);
  const recommendedId = run.pendingDecision?.recommendedOptionId ?? run.committed?.option_id ?? null;

  const handleInspectOption = (opt: SolverOption) => {
    const firstAlloc = opt.allocations[0];
    if (!firstAlloc || !run.location) return;
    const depot = offers.find((o) => o.provider_id === firstAlloc.provider_id);
    if (depot?.lat === undefined || depot?.lon === undefined) return;

    onInspectRoute({
      runId: run.runId,
      optionId: opt.option_id,
      allocation: firstAlloc,
      etaMin: opt.eta_min,
      coverageRatio: opt.coverage_ratio,
      depotLocation: { lat: depot.lat, lon: depot.lon },
      sosLocation: run.location,
      isSimulated: run.anySimulated,
    });
  };

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))',
        gap: '1rem',
      }}
    >
      {/* Live LLM Token Terminal */}
      <section
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '1rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '0.6rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Terminal size={16} color="#3b82f6" />
          <h3 style={{ margin: 0, fontSize: '0.92rem' }}>Live LLM Token Terminal</h3>
        </div>
        {streamEntries.length === 0 ? (
          <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
            No streamed tokens yet for this run.
          </p>
        ) : (
          <div
            style={{
              background: 'var(--bg-primary)',
              border: '1px solid var(--border-subtle)',
              borderRadius: '8px',
              padding: '0.75rem',
              maxHeight: '220px',
              overflowY: 'auto',
              fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
              fontSize: '0.78rem',
              display: 'grid',
              gap: '0.5rem',
            }}
          >
            {streamEntries.map(([streamId, stream]) => (
              <div key={streamId}>
                <span style={{ color: '#93c5fd', fontWeight: 600 }}>
                  [{stream.agent} · {streamId}]
                </span>{' '}
                <span style={{ whiteSpace: 'pre-wrap' }}>{stream.text}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* A4 Debate Cards */}
      <section
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '1rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '0.6rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <MessageSquare size={16} color="#a855f7" />
          <h3 style={{ margin: 0, fontSize: '0.92rem' }}>A4 Advocate Debate</h3>
        </div>
        {run.debateTurns.length === 0 ? (
          <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
            No advocate turns recorded yet.
          </p>
        ) : (
          <div style={{ display: 'grid', gap: '0.5rem', maxHeight: '220px', overflowY: 'auto' }}>
            {run.debateTurns.map((turn, idx) => (
              <div
                key={`${turn.attempt}-${turn.round}-${turn.provider_id}-${idx}`}
                style={{
                  background: 'var(--bg-primary)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: '8px',
                  padding: '0.65rem',
                  fontSize: '0.8rem',
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: '0.2rem', color: '#d8b4fe' }}>
                  {turn.provider_id} · Attempt {turn.attempt} · Round {turn.round}
                </div>
                <div style={{ color: 'var(--text-primary)' }}>{turn.text}</div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* A5/A6 Plan Cards */}
      <section
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '1rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '0.6rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Layers size={16} color="#10b981" />
          <h3 style={{ margin: 0, fontSize: '0.92rem' }}>
            A5 / A6 Solver Plans {run.proposedAttempt ? `(Attempt ${run.proposedAttempt})` : ''}
          </h3>
        </div>
        {run.proposedOptions.length === 0 ? (
          <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
            No solver options proposed yet.
          </p>
        ) : (
          <div style={{ display: 'grid', gap: '0.5rem' }}>
            {run.proposedOptions.map((opt) => {
              const isRec = opt.option_id === recommendedId;
              const firstAlloc = opt.allocations[0];
              const depot = firstAlloc
                ? offers.find((o) => o.provider_id === firstAlloc.provider_id)
                : undefined;
              const canInspect = Boolean(
                run.location && depot?.lat !== undefined && depot?.lon !== undefined,
              );

              return (
                <div
                  key={opt.option_id}
                  style={{
                    background: 'var(--bg-primary)',
                    border: `1px solid ${isRec ? 'var(--accent-blue)' : 'var(--border-subtle)'}`,
                    borderRadius: '8px',
                    padding: '0.7rem',
                    fontSize: '0.8rem',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: '0.3rem',
                    }}
                  >
                    <strong>
                      {opt.option_id}
                      {isRec ? ' (Recommended)' : ''}
                    </strong>
                    <span>
                      ETA {opt.eta_min}m · Coverage {Math.round(opt.coverage_ratio * 100)}%
                    </span>
                  </div>
                  <div style={{ color: 'var(--text-secondary)', marginBottom: '0.4rem' }}>
                    {opt.allocations
                      .map((a) => `${a.provider_id}: ${a.quantity}× ${RESOURCE_LABELS[a.resource]}`)
                      .join(' · ')}
                  </div>
                  {canInspect && (
                    <button
                      type="button"
                      onClick={() => handleInspectOption(opt)}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '0.35rem',
                        padding: '0.3rem 0.6rem',
                        borderRadius: '6px',
                        border: '1px solid var(--border-subtle)',
                        background: 'var(--bg-elevated)',
                        color: 'var(--text-primary)',
                        fontSize: '0.75rem',
                        cursor: 'pointer',
                      }}
                    >
                      <Route size={13} />
                      Inspect Route
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
