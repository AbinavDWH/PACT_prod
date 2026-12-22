import { X, Route } from 'lucide-react';
import { RESOURCE_LABELS, type RouteInspectionTarget } from '../types';

export function InspectRouteModal({
  target,
  onClose,
}: {
  target: RouteInspectionTarget;
  onClose: () => void;
}) {
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Inspect Route"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(2, 6, 23, 0.75)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '1rem',
        zIndex: 1000,
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '480px',
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '1.25rem',
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            marginBottom: '0.85rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Route size={18} color="#f59e0b" />
            <h3 style={{ margin: 0, fontSize: '1rem' }}>Inspect Dispatch Vector</h3>
          </div>
          <button
            type="button"
            aria-label="Close Inspect Route"
            onClick={onClose}
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
              padding: '0.25rem',
            }}
          >
            <X size={18} />
          </button>
        </div>

        <div
          role="note"
          style={{
            background: 'rgba(245, 158, 11, 0.12)',
            border: '1px solid rgba(245, 158, 11, 0.4)',
            borderRadius: '8px',
            padding: '0.6rem 0.75rem',
            fontSize: '0.78rem',
            color: '#fcd34d',
            marginBottom: '1rem',
          }}
        >
          Display shows a straight-line dispatch vector between the depot and the 2-decimal masked
          SOS area — <strong>not a road route</strong>.
          {target.isSimulated ? ' (Run includes simulated agent output.)' : ''}
        </div>

        <dl
          style={{
            margin: 0,
            display: 'grid',
            gridTemplateColumns: '140px 1fr',
            gap: '0.5rem 0.75rem',
            fontSize: '0.85rem',
          }}
        >
          <dt style={{ color: 'var(--text-secondary)' }}>Run ID</dt>
          <dd style={{ margin: 0 }}>
            <code>{target.runId}</code>
          </dd>

          <dt style={{ color: 'var(--text-secondary)' }}>Option</dt>
          <dd style={{ margin: 0 }}>{target.optionId}</dd>

          <dt style={{ color: 'var(--text-secondary)' }}>Provider Depot</dt>
          <dd style={{ margin: 0 }}>{target.allocation.provider_id}</dd>

          <dt style={{ color: 'var(--text-secondary)' }}>Allocation</dt>
          <dd style={{ margin: 0 }}>
            {target.allocation.quantity}× {RESOURCE_LABELS[target.allocation.resource]} (
            {target.allocation.resource})
          </dd>

          <dt style={{ color: 'var(--text-secondary)' }}>Estimated ETA</dt>
          <dd style={{ margin: 0 }}>{target.etaMin} min</dd>

          {target.coverageRatio !== undefined && (
            <>
              <dt style={{ color: 'var(--text-secondary)' }}>Coverage</dt>
              <dd style={{ margin: 0 }}>{Math.round(target.coverageRatio * 100)}%</dd>
            </>
          )}

          <dt style={{ color: 'var(--text-secondary)' }}>Depot Coords</dt>
          <dd style={{ margin: 0 }}>
            {target.depotLocation.lat.toFixed(4)}, {target.depotLocation.lon.toFixed(4)}
          </dd>

          <dt style={{ color: 'var(--text-secondary)' }}>Masked SOS Area</dt>
          <dd style={{ margin: 0 }}>
            {target.sosLocation.lat.toFixed(2)}, {target.sosLocation.lon.toFixed(2)} (approx.)
          </dd>
        </dl>

        <div style={{ marginTop: '1.25rem', textAlign: 'right' }}>
          <button
            type="button"
            onClick={onClose}
            style={{
              padding: '0.5rem 1rem',
              borderRadius: '8px',
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-elevated)',
              color: 'var(--text-primary)',
              cursor: 'pointer',
            }}
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
