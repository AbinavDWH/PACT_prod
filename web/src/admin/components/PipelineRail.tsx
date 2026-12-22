import { CheckCircle2, Circle, Loader2 } from 'lucide-react';
import { AGENT_LABELS, ALL_AGENTS, type RunState } from '../types';

export function PipelineRail({ run }: { run: RunState }) {
  return (
    <section
      aria-label="Pipeline stages A0 to A11"
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '12px',
        padding: '1rem',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: '0.75rem',
        }}
      >
        <h2 style={{ margin: 0, fontSize: '0.95rem' }}>
          Pipeline Rail (Attempt {run.currentAttempt})
        </h2>
        {run.anySimulated && (
          <span
            style={{
              fontSize: '0.72rem',
              padding: '0.2rem 0.55rem',
              borderRadius: '999px',
              background: 'rgba(245, 158, 11, 0.16)',
              border: '1px solid rgba(245, 158, 11, 0.45)',
              color: '#fcd34d',
            }}
          >
            Contains Simulated Output
          </span>
        )}
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))',
          gap: '0.5rem',
        }}
      >
        {ALL_AGENTS.map((agentId) => {
          const st = run.stages[agentId];
          const borderColor =
            st.status === 'active'
              ? 'var(--accent-blue)'
              : st.status === 'completed'
                ? 'var(--accent-emerald)'
                : 'var(--border-subtle)';
          return (
            <div
              key={agentId}
              style={{
                padding: '0.6rem 0.7rem',
                borderRadius: '8px',
                background: 'var(--bg-primary)',
                border: `1px solid ${borderColor}`,
                display: 'flex',
                flexDirection: 'column',
                gap: '0.25rem',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: '0.8rem', fontWeight: 600 }}>
                  {agentId} · {AGENT_LABELS[agentId]}
                </span>
                {st.status === 'completed' ? (
                  <CheckCircle2 size={14} color="#10b981" />
                ) : st.status === 'active' ? (
                  <Loader2 size={14} color="#3b82f6" />
                ) : (
                  <Circle size={14} color="#475569" />
                )}
              </div>
              {st.summary && (
                <div style={{ fontSize: '0.72rem', color: 'var(--text-secondary)', lineHeight: 1.3 }}>
                  {st.summary}
                </div>
              )}
              {st.simulated && (
                <span
                  style={{
                    alignSelf: 'flex-start',
                    fontSize: '0.68rem',
                    padding: '0.1rem 0.4rem',
                    borderRadius: '4px',
                    background: 'rgba(245, 158, 11, 0.16)',
                    color: '#fcd34d',
                  }}
                >
                  Simulated
                </span>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
