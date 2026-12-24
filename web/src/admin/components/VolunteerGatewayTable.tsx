import { useState } from 'react';
import { Radio, CheckCircle2, Ban, RefreshCw } from 'lucide-react';
import type { GatewayRow } from '../../provider/types';

export function VolunteerGatewayTable({
  gateways,
  loading = false,
  loadError = null,
  isMockMode,
  onModerate,
}: {
  gateways: GatewayRow[];
  loading?: boolean;
  loadError?: string | null;
  isMockMode: boolean;
  onModerate: (gatewayId: string, status: 'active' | 'suspended', reason?: string) => Promise<void>;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleAction = async (gatewayId: string, status: 'active' | 'suspended') => {
    setError(null);
    setBusyId(gatewayId);
    try {
      await onModerate(
        gatewayId,
        status,
        status === 'suspended' ? 'Suspended by admin' : undefined,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update gateway status');
    } finally {
      setBusyId(null);
    }
  };

  const activeError = error ?? loadError;

  return (
    <section
      aria-label="Volunteer SMS Gateways"
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '12px',
        padding: '1rem 1.25rem',
        display: 'grid',
        gap: '0.75rem',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '0.5rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Radio size={18} color="#3b82f6" />
          <h2 style={{ margin: 0, fontSize: '0.95rem' }}>Volunteer SMS Gateways</h2>
        </div>

        {isMockMode && (
          <span
            style={{
              fontSize: '0.74rem',
              padding: '0.2rem 0.6rem',
              borderRadius: '999px',
              background: 'rgba(245, 158, 11, 0.14)',
              border: '1px solid rgba(245, 158, 11, 0.4)',
              color: '#fcd34d',
            }}
          >
            Mock Data
          </span>
        )}
      </div>

      {activeError && (
        <div role="alert" style={{ color: '#fca5a5', fontSize: '0.82rem' }}>
          {activeError}
        </div>
      )}

      {loading ? (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            color: 'var(--text-secondary)',
            fontSize: '0.85rem',
          }}
        >
          <RefreshCw size={14} />
          <span>Loading volunteer gateways...</span>
        </div>
      ) : gateways.length === 0 ? (
        <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: '0.85rem' }}>
          No volunteer gateways registered.
        </p>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table
            style={{
              width: '100%',
              borderCollapse: 'collapse',
              fontSize: '0.82rem',
              textAlign: 'left',
            }}
          >
            <thead>
              <tr style={{ borderBottom: '1px solid var(--border-subtle)', color: 'var(--text-secondary)' }}>
                <th style={{ padding: '0.5rem' }}>Gateway</th>
                <th style={{ padding: '0.5rem' }}>Region</th>
                <th style={{ padding: '0.5rem' }}>Status</th>
                <th style={{ padding: '0.5rem' }}>Connection</th>
                <th style={{ padding: '0.5rem' }}>Battery</th>
                <th style={{ padding: '0.5rem' }}>Last Ping</th>
                <th style={{ padding: '0.5rem' }}>In / Out / Failed</th>
                <th style={{ padding: '0.5rem' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {gateways.map((gw) => {
                const busy = busyId === gw.gateway_id;
                return (
                  <tr
                    key={gw.gateway_id}
                    style={{ borderBottom: '1px solid var(--border-subtle)' }}
                  >
                    <td style={{ padding: '0.55rem 0.5rem' }}>
                      <div style={{ fontWeight: 600 }}>{gw.device_label}</div>
                      <div style={{ fontSize: '0.74rem', color: 'var(--text-secondary)' }}>
                        <code>{gw.gateway_id}</code>
                        {gw.carrier ? ` · ${gw.carrier}` : ''}
                      </div>
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem' }}>{gw.region}</td>
                    <td style={{ padding: '0.55rem 0.5rem', textTransform: 'capitalize' }}>
                      {gw.gateway_status}
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem' }}>
                      <span
                        style={{
                          color: gw.connection_state === 'online' ? '#10b981' : '#94a3b8',
                          fontWeight: 600,
                        }}
                      >
                        {gw.connection_state}
                      </span>
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem' }}>
                      {gw.battery_pct !== null ? `${gw.battery_pct}%` : '—'}
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem', color: 'var(--text-secondary)' }}>
                      {gw.last_ping_at ?? '—'}
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem' }}>
                      {gw.inbound_count} / {gw.outbound_count} / {gw.failed_count ?? 0}
                    </td>
                    <td style={{ padding: '0.55rem 0.5rem' }}>
                      <div style={{ display: 'flex', gap: '0.4rem' }}>
                        {gw.gateway_status !== 'active' && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleAction(gw.gateway_id, 'active')}
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '0.25rem',
                              padding: '0.3rem 0.55rem',
                              borderRadius: '6px',
                              border: 'none',
                              background: 'var(--accent-emerald)',
                              color: '#fff',
                              fontSize: '0.75rem',
                              cursor: busy ? 'not-allowed' : 'pointer',
                            }}
                          >
                            <CheckCircle2 size={13} />
                            Approve
                          </button>
                        )}
                        {gw.gateway_status !== 'suspended' && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleAction(gw.gateway_id, 'suspended')}
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '0.25rem',
                              padding: '0.3rem 0.55rem',
                              borderRadius: '6px',
                              border: '1px solid rgba(239, 68, 68, 0.5)',
                              background: 'rgba(239, 68, 68, 0.14)',
                              color: '#fca5a5',
                              fontSize: '0.75rem',
                              cursor: busy ? 'not-allowed' : 'pointer',
                            }}
                          >
                            <Ban size={13} />
                            Suspend
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
