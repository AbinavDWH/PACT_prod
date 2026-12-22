import { ShieldOff, LogOut } from 'lucide-react';
import { useAuth } from './AuthContext';

export function NoAccessPage() {
  const { user, logout } = useAuth();

  return (
    <main
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '1.5rem',
      }}
    >
      <section
        style={{
          maxWidth: '460px',
          width: '100%',
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '2rem',
          textAlign: 'center',
        }}
      >
        <ShieldOff size={36} color="#ef4444" style={{ marginBottom: '0.75rem' }} />
        <h1 style={{ margin: '0 0 0.5rem', fontSize: '1.25rem' }}>No Portal Access</h1>
        <p style={{ margin: '0 0 1rem', color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
          Your account ({user?.email ?? user?.uid ?? 'authenticated user'}) does not belong to an
          authorized web portal group (<code>admin</code> or <code>provider</code>).
        </p>
        <p style={{ margin: '0 0 1.5rem', color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
          Detected groups: {user && user.groups.length > 0 ? user.groups.join(', ') : 'none'}
        </p>
        <button
          type="button"
          onClick={() => void logout()}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.6rem 1.2rem',
            borderRadius: '8px',
            border: '1px solid var(--border-subtle)',
            background: 'var(--bg-elevated)',
            color: 'var(--text-primary)',
            cursor: 'pointer',
          }}
        >
          <LogOut size={16} />
          Sign Out
        </button>
      </section>
    </main>
  );
}
