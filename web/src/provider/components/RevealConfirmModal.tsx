import { useState } from 'react';
import { ShieldAlert, X, Eye } from 'lucide-react';

export function RevealConfirmModal({
  matchId,
  uid,
  submitting,
  error,
  onConfirm,
  onCancel,
}: {
  matchId: string;
  uid: string;
  submitting: boolean;
  error: string | null;
  onConfirm: (reason?: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Confirm Location Reveal"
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
          maxWidth: '460px',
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
            marginBottom: '0.75rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Eye size={18} color="#3b82f6" />
            <h3 style={{ margin: 0, fontSize: '1rem' }}>Two-Party Location Reveal</h3>
          </div>
          <button
            type="button"
            aria-label="Close Reveal Modal"
            onClick={onCancel}
            disabled={submitting}
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <X size={18} />
          </button>
        </div>

        <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', marginTop: 0 }}>
          Requesting exact victim coordinates for match <code>{matchId}</code> (UID{' '}
          <code>{uid}</code>). This action is permanently audited, requires both provider and
          dispatcher/admin consent, and will not be stored in browser storage.
        </p>

        {error && (
          <div
            role="alert"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.5rem',
              padding: '0.6rem 0.75rem',
              borderRadius: '8px',
              background: 'rgba(239, 68, 68, 0.14)',
              border: '1px solid rgba(239, 68, 68, 0.4)',
              color: '#fca5a5',
              fontSize: '0.82rem',
              marginBottom: '0.75rem',
            }}
          >
            <ShieldAlert size={15} />
            <span>{error}</span>
          </div>
        )}

        <label style={{ display: 'block', fontSize: '0.82rem', marginBottom: '1rem' }}>
          Dispatch Reason (optional)
          <input
            type="text"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={500}
            disabled={submitting}
            placeholder="e.g. Dispatching ambulance to exact pin"
            style={{
              width: '100%',
              marginTop: '0.35rem',
              padding: '0.55rem 0.7rem',
              borderRadius: '8px',
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-primary)',
              color: 'var(--text-primary)',
            }}
          />
        </label>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.5rem' }}>
          <button
            type="button"
            onClick={onCancel}
            disabled={submitting}
            style={{
              padding: '0.5rem 0.9rem',
              borderRadius: '8px',
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-elevated)',
              color: 'var(--text-primary)',
              cursor: submitting ? 'not-allowed' : 'pointer',
            }}
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => void onConfirm(reason.trim() || undefined)}
            style={{
              padding: '0.5rem 1rem',
              borderRadius: '8px',
              border: 'none',
              background: 'var(--accent-blue)',
              color: '#fff',
              fontWeight: 600,
              cursor: submitting ? 'not-allowed' : 'pointer',
            }}
          >
            {submitting ? 'Submitting...' : 'Confirm Reveal'}
          </button>
        </div>
      </div>
    </div>
  );
}
