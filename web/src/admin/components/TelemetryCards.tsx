import { BellRing, ShieldAlert } from 'lucide-react';
import { RESOURCE_LABELS, type RunState } from '../types';

export function TelemetryCards({ run }: { run: RunState }) {
  return (
    <div style={{ display: 'grid', gap: '0.75rem' }}>
      {run.notifications.length > 0 && (
        <section
          aria-label="Outbound notifications"
          style={{
            background: 'rgba(16, 185, 129, 0.1)',
            border: '1px solid rgba(16, 185, 129, 0.4)',
            borderRadius: '10px',
            padding: '0.75rem 1rem',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: '0.75rem',
            fontSize: '0.82rem',
          }}
        >
          <BellRing size={16} color="#10b981" />
          <strong>Outbound SMS / ACK:</strong>
          {run.notifications.map((n) => (
            <span
              key={n.outbox_id}
              style={{
                padding: '0.2rem 0.55rem',
                borderRadius: '6px',
                background: 'var(--bg-primary)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              {n.frame_type}-frame → {n.recipient_id} ({n.delivery})
            </span>
          ))}
        </section>
      )}

      {run.error && (
        <div
          role="alert"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.75rem 1rem',
            borderRadius: '8px',
            background: 'rgba(239, 68, 68, 0.12)',
            border: '1px solid rgba(239, 68, 68, 0.4)',
            color: '#fca5a5',
            fontSize: '0.85rem',
          }}
        >
          <ShieldAlert size={16} />
          <span>{run.error}</span>
        </div>
      )}

      <section
        aria-label="Run telemetry"
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))',
          gap: '0.75rem',
        }}
      >
        <Card label="Request UID" value={run.uid ?? '—'} sub={run.transport ? `via ${run.transport.toUpperCase()}` : undefined} />
        <Card
          label="Situation & Urgency"
          value={run.situation ? run.situation.replace(/_/g, ' ') : '—'}
          sub={run.urgency ? `Urgency: ${run.urgency.toUpperCase()}` : undefined}
        />
        <Card
          label="Headcount & Needs"
          value={run.headcountEstimate !== null ? `${run.headcountEstimate} people` : '—'}
          sub={
            run.needs.length > 0
              ? run.needs.map((c) => `${c} (${RESOURCE_LABELS[c]})`).join(', ')
              : undefined
          }
        />
        <Card
          label="Masked Location"
          value={run.location ? `${run.location.lat.toFixed(2)}, ${run.location.lon.toFixed(2)}` : '—'}
          sub="2-decimal masked area"
        />
        <Card
          label="Outcome"
          value={run.outcome ?? (run.pendingDecision ? 'awaiting_admin' : 'in_progress')}
          sub={`Attempt ${run.currentAttempt} · seq ${run.lastSeq}`}
        />
      </section>
    </div>
  );
}

function Card({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '10px',
        padding: '0.85rem 1rem',
      }}
    >
      <div style={{ fontSize: '0.72rem', color: 'var(--text-secondary)', marginBottom: '0.25rem' }}>
        {label}
      </div>
      <div style={{ fontSize: '1rem', fontWeight: 600, textTransform: 'capitalize' }}>{value}</div>
      {sub && (
        <div style={{ fontSize: '0.74rem', color: 'var(--text-secondary)', marginTop: '0.2rem' }}>
          {sub}
        </div>
      )}
    </div>
  );
}
