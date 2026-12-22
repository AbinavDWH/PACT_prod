import { useState } from 'react';
import { Package, LogOut, AlertTriangle } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';

export function ProviderPortal() {
  const { user, logout } = useAuth();
  const [error] = useState<string | null>(null);
  const orgId = user?.orgId;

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
          <Package size={22} color="#10b981" />
          <div>
            <strong style={{ fontSize: '1rem' }}>PACT v2 Provider Portal</strong>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
              {user?.email ?? user?.uid} · Org: {orgId ?? 'Unassigned'}
            </div>
          </div>
        </div>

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
      </header>

      <main style={{ padding: '1.5rem', maxWidth: '1000px', width: '100%', margin: '0 auto' }}>
        {error && (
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
              marginBottom: '1rem',
            }}
          >
            <AlertTriangle size={16} />
            <span>{error}</span>
          </div>
        )}

        {!orgId ? (
          <div
            role="alert"
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid rgba(239, 68, 68, 0.4)',
              borderRadius: '12px',
              padding: '1.5rem',
              color: '#fca5a5',
            }}
          >
            Missing <code>custom:org_id</code> claim on your Cognito token. Contact an
            administrator to assign your organization.
          </div>
        ) : (
          <section
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              borderRadius: '12px',
              padding: '1.5rem',
            }}
          >
            <h2 style={{ margin: '0 0 0.5rem', fontSize: '1rem' }}>
              Mission Queue — {orgId}
            </h2>
            <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
              No active missions assigned to {orgId} yet. Org-scoped mission queue, two-party
              location reveal, and stockpile grid will be enabled in PR 3.
            </p>
          </section>
        )}
      </main>
    </div>
  );
}
