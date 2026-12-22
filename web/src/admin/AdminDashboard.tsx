import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, LogOut, Radio, RefreshCw, AlertTriangle } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';
import { getAppConfig } from '../config/env';
import { AgentWsClient, type WsConnectionStatus } from '../ws/client';
import type { AgentEvent } from '../ws/events';

export function AdminDashboard() {
  const { user, logout, getFreshToken, isMockMode } = useAuth();
  const config = useMemo(() => getAppConfig(), []);

  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>('disconnected');
  const [wsError, setWsError] = useState<string | null>(null);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const clientRef = useRef<AgentWsClient | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function startStream() {
      setLoading(true);
      if (import.meta.env.DEV && isMockMode) {
        const { MOCK_AGENT_EVENTS } = await import('../mocks/mockEvents');
        if (!cancelled) {
          setEvents(MOCK_AGENT_EVENTS);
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

      const client = new AgentWsClient({
        wsUrl: config.wsUrl,
        apiBaseUrl: config.apiBaseUrl,
        getFreshToken,
        onEvent: (ev) => {
          setEvents((prev) => [...prev, ev]);
        },
        onStatusChange: (status, errMsg) => {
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

    void startStream();

    return () => {
      cancelled = true;
      clientRef.current?.stop();
      clientRef.current = null;
    };
  }, [config.apiBaseUrl, config.wsUrl, getFreshToken, isMockMode]);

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

      <main style={{ padding: '1.5rem', maxWidth: '1100px', width: '100%', margin: '0 auto' }}>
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
              marginBottom: '1rem',
              fontSize: '0.85rem',
            }}
          >
            <AlertTriangle size={16} />
            <span>{wsError}</span>
          </div>
        )}

        <section
          style={{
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
              marginBottom: '1rem',
            }}
          >
            <h2 style={{ margin: 0, fontSize: '1rem' }}>Agent Event Stream (/ws/agents)</h2>
            <span style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
              {events.length} event{events.length === 1 ? '' : 's'}
            </span>
          </div>

          {loading ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', color: 'var(--text-secondary)' }}>
              <RefreshCw size={16} />
              <span>Connecting to agent stream and replaying history...</span>
            </div>
          ) : events.length === 0 ? (
            <p style={{ color: 'var(--text-secondary)', margin: 0, fontSize: '0.9rem' }}>
              No pipeline events received yet. Active runs will stream here automatically.
            </p>
          ) : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: '0.5rem' }}>
              {events.map((ev) => (
                <li
                  key={`${ev.run_id}:${ev.seq}`}
                  style={{
                    padding: '0.65rem 0.85rem',
                    borderRadius: '8px',
                    background: 'var(--bg-primary)',
                    border: '1px solid var(--border-subtle)',
                    fontSize: '0.82rem',
                    display: 'flex',
                    justifyContent: 'space-between',
                    gap: '1rem',
                  }}
                >
                  <span>
                    <strong>[{ev.agent}]</strong> <code>{ev.type}</code> · run{' '}
                    <code>{ev.run_id}</code> · seq {ev.seq}
                  </span>
                  <span style={{ color: 'var(--text-secondary)' }}>{ev.created_at}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </main>
    </div>
  );
}
