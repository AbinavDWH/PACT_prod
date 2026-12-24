import React, { useState } from 'react';
import { ShieldAlert, ShieldCheck, KeyRound } from 'lucide-react';
import { useAuth } from './AuthContext';

export function LoginPage() {
  const { login, completeNewPassword, pendingChallenge, loading, error, isMockMode, clearError } =
    useAuth();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    clearError();
    if (!username.trim() || !password) {
      setLocalError('Username and password are required.');
      return;
    }
    await login(username.trim(), password);
  };

  const handleChallengeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    clearError();
    if (newPassword.length < 8) {
      setLocalError('New password must be at least 8 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setLocalError('Passwords do not match.');
      return;
    }
    await completeNewPassword(newPassword);
  };

  const activeError = localError ?? error;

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
          width: '100%',
          maxWidth: '420px',
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: '12px',
          padding: '2rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', marginBottom: '1rem' }}>
          <ShieldCheck size={28} color="#3b82f6" />
          <div>
            <h1 style={{ margin: 0, fontSize: '1.25rem' }}>PACT v2 Portal</h1>
            <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
              Disaster-Relief Coordination System
            </p>
          </div>
        </div>

        {import.meta.env.DEV && isMockMode && (
          <div
            role="note"
            style={{
              background: 'rgba(245, 158, 11, 0.12)',
              border: '1px solid rgba(245, 158, 11, 0.4)',
              borderRadius: '8px',
              padding: '0.75rem',
              fontSize: '0.8rem',
              marginBottom: '1rem',
              color: '#fcd34d',
            }}
          >
            <strong>Dev Mock Mode Active:</strong> Use <code>admin@pact.local</code>,{' '}
            <code>provider@pact.local</code>, <code>field@pact.local</code>, or{' '}
            <code>challenge@pact.local</code> (any non-empty password).
          </div>
        )}

        {activeError && (
          <div
            role="alert"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: '0.5rem',
              background: 'rgba(239, 68, 68, 0.12)',
              border: '1px solid rgba(239, 68, 68, 0.4)',
              color: '#fca5a5',
              borderRadius: '8px',
              padding: '0.75rem',
              fontSize: '0.85rem',
              marginBottom: '1rem',
            }}
          >
            <ShieldAlert size={16} style={{ flexShrink: 0, marginTop: '2px' }} />
            <span>{activeError}</span>
          </div>
        )}

        {pendingChallenge ? (
          <form onSubmit={handleChallengeSubmit}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '0.5rem',
                marginBottom: '0.75rem',
                color: '#93c5fd',
              }}
            >
              <KeyRound size={18} />
              <strong>New Password Required</strong>
            </div>
            <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', marginTop: 0 }}>
              Account <strong>{pendingChallenge.username}</strong> must set a new password before
              continuing.
            </p>
            <label style={{ display: 'block', marginBottom: '0.75rem', fontSize: '0.85rem' }}>
              New Password
              <input
                type="password"
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                disabled={loading}
                style={{
                  width: '100%',
                  marginTop: '0.35rem',
                  padding: '0.6rem 0.75rem',
                  borderRadius: '8px',
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-primary)',
                  color: 'var(--text-primary)',
                }}
              />
            </label>
            <label style={{ display: 'block', marginBottom: '1rem', fontSize: '0.85rem' }}>
              Confirm New Password
              <input
                type="password"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                disabled={loading}
                style={{
                  width: '100%',
                  marginTop: '0.35rem',
                  padding: '0.6rem 0.75rem',
                  borderRadius: '8px',
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-primary)',
                  color: 'var(--text-primary)',
                }}
              />
            </label>
            <button
              type="submit"
              disabled={loading}
              style={{
                width: '100%',
                padding: '0.65rem',
                borderRadius: '8px',
                border: 'none',
                background: 'var(--accent-blue)',
                color: '#fff',
                fontWeight: 600,
                cursor: loading ? 'not-allowed' : 'pointer',
              }}
            >
              {loading ? 'Updating Password...' : 'Set Password & Sign In'}
            </button>
          </form>
        ) : (
          <form onSubmit={handleLoginSubmit}>
            <label style={{ display: 'block', marginBottom: '0.75rem', fontSize: '0.85rem' }}>
              Email or Username
              <input
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                disabled={loading}
                placeholder="operator@example.org"
                style={{
                  width: '100%',
                  marginTop: '0.35rem',
                  padding: '0.6rem 0.75rem',
                  borderRadius: '8px',
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-primary)',
                  color: 'var(--text-primary)',
                }}
              />
            </label>
            <label style={{ display: 'block', marginBottom: '1rem', fontSize: '0.85rem' }}>
              Password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={loading}
                style={{
                  width: '100%',
                  marginTop: '0.35rem',
                  padding: '0.6rem 0.75rem',
                  borderRadius: '8px',
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-primary)',
                  color: 'var(--text-primary)',
                }}
              />
            </label>
            <button
              type="submit"
              disabled={loading}
              style={{
                width: '100%',
                padding: '0.65rem',
                borderRadius: '8px',
                border: 'none',
                background: 'var(--accent-blue)',
                color: '#fff',
                fontWeight: 600,
                cursor: loading ? 'not-allowed' : 'pointer',
              }}
            >
              {loading ? 'Signing In...' : 'Sign In'}
            </button>
          </form>
        )}
      </section>
    </main>
  );
}
