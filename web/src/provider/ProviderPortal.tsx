import { useCallback, useEffect, useMemo, useState } from 'react';
import { Package, LogOut, AlertTriangle, RefreshCw, Eye, ShieldCheck, Clock } from 'lucide-react';
import { fetchOffers } from '../admin/api';
import { RESOURCE_LABELS, type Offer } from '../admin/types';
import { useAuth } from '../auth/AuthContext';
import { getAppConfig } from '../config/env';
import { fetchMatches, revealMatchLocation, upsertOffer } from './api';
import { ProviderMap } from './components/ProviderMap';
import { RevealConfirmModal } from './components/RevealConfirmModal';
import { StockpileGrid } from './components/StockpileGrid';
import type {
  ExactLocation,
  ProjectedMatch,
  RevealMatchResult,
  UpsertOfferPayload,
} from './types';

export function ProviderPortal({
  initialMatches,
  initialOffers,
  onRevealOverride,
  onSaveOfferOverride,
}: {
  initialMatches?: ProjectedMatch[];
  initialOffers?: Offer[];
  onRevealOverride?: (matchId: string, reason?: string) => Promise<RevealMatchResult>;
  onSaveOfferOverride?: (payload: UpsertOfferPayload) => Promise<Offer>;
} = {}) {
  const { user, logout, getFreshToken, isMockMode } = useAuth();
  const config = useMemo(() => getAppConfig(), []);
  const orgId = user?.orgId ?? null;

  const [matches, setMatches] = useState<ProjectedMatch[]>(initialMatches ?? []);
  const [offers, setOffers] = useState<Offer[]>(initialOffers ?? []);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(
    () => initialMatches?.[0]?.match_id ?? null,
  );
  // Exact revealed coordinates are kept strictly in React memory — NEVER persisted to browser storage.
  const [revealedLocations, setRevealedLocations] = useState<Record<string, ExactLocation>>({});
  const [awaitingPartyByMatch, setAwaitingPartyByMatch] = useState<
    Record<string, 'provider' | 'dispatcher'>
  >({});

  const [loading, setLoading] = useState(!initialMatches && Boolean(orgId));
  const [error, setError] = useState<string | null>(null);

  const [revealTarget, setRevealTarget] = useState<ProjectedMatch | null>(null);
  const [revealSubmitting, setRevealSubmitting] = useState(false);
  const [revealError, setRevealError] = useState<string | null>(null);

  useEffect(() => {
    if (initialMatches || !orgId) {
      setLoading(false);
      return;
    }
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);
      if (import.meta.env.DEV && isMockMode) {
        const { MOCK_PROVIDER_MATCHES, MOCK_PROVIDER_OFFERS } = await import(
          '../mocks/mockProviderAndGateways'
        );
        if (!cancelled) {
          setMatches(MOCK_PROVIDER_MATCHES);
          setOffers(MOCK_PROVIDER_OFFERS);
          setSelectedMatchId(MOCK_PROVIDER_MATCHES[0]?.match_id ?? null);
          setLoading(false);
        }
        return;
      }

      if (!config.apiBaseUrl) {
        if (!cancelled) {
          setError('Missing VITE_API_BASE_URL configuration.');
          setLoading(false);
        }
        return;
      }

      try {
        const token = await getFreshToken();
        const [loadedMatches, loadedOffers] = await Promise.all([
          fetchMatches(config.apiBaseUrl, token),
          fetchOffers(config.apiBaseUrl, token),
        ]);
        if (!cancelled) {
          setMatches(loadedMatches);
          setOffers(loadedOffers);
          setSelectedMatchId(loadedMatches[0]?.match_id ?? null);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load provider portal data');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [config.apiBaseUrl, getFreshToken, initialMatches, isMockMode, orgId]);

  const handleConfirmReveal = useCallback(
    async (reason?: string) => {
      if (!revealTarget) return;
      setRevealSubmitting(true);
      setRevealError(null);

      try {
        let result: RevealMatchResult;
        if (onRevealOverride) {
          result = await onRevealOverride(revealTarget.match_id, reason);
        } else if (import.meta.env.DEV && isMockMode) {
          const alreadyWaiting = awaitingPartyByMatch[revealTarget.match_id] === 'dispatcher';
          if (!alreadyWaiting) {
            result = {
              ...revealTarget,
              geo_masked: true,
              awaiting_party: 'dispatcher',
            };
          } else {
            result = {
              ...revealTarget,
              geo_masked: false,
              exact_location: {
                lat: Number((revealTarget.lat + 0.0042).toFixed(4)),
                lon: Number((revealTarget.lon + 0.0031).toFixed(4)),
                accuracy_m: 15,
              },
              revealed_at: new Date().toISOString(),
              revealed_by: user?.uid ?? 'provider',
            };
          }
        } else {
          const token = await getFreshToken();
          result = await revealMatchLocation(
            config.apiBaseUrl,
            token,
            revealTarget.match_id,
            reason,
          );
        }

        if (!result.geo_masked && result.exact_location) {
          setRevealedLocations((prev) => ({
            ...prev,
            [result.match_id]: result.exact_location!,
          }));
          setAwaitingPartyByMatch((prev) => {
            const copy = { ...prev };
            delete copy[result.match_id];
            return copy;
          });
        } else if (result.awaiting_party) {
          setAwaitingPartyByMatch((prev) => ({
            ...prev,
            [result.match_id]: result.awaiting_party!,
          }));
        }
        setRevealTarget(null);
      } catch (err) {
        setRevealError(err instanceof Error ? err.message : 'Failed to request reveal');
      } finally {
        setRevealSubmitting(false);
      }
    },
    [awaitingPartyByMatch, config.apiBaseUrl, getFreshToken, isMockMode, onRevealOverride, revealTarget, user?.uid],
  );

  const handleSaveOffer = useCallback(
    async (payload: UpsertOfferPayload) => {
      if (onSaveOfferOverride) {
        const saved = await onSaveOfferOverride(payload);
        setOffers([saved]);
        return;
      }
      if (import.meta.env.DEV && isMockMode) {
        setOffers((prev) => [
          {
            ...(prev[0] ?? {
              offer_id: 'OFFER_MOCK_01',
              provider_id: payload.provider_id,
              org_type: payload.org_type,
              resource_bitfield: '007',
              updated_at: new Date().toISOString(),
            }),
            resources: payload.resources,
            availability: payload.availability,
            updated_at: new Date().toISOString(),
          },
        ]);
        return;
      }
      const token = await getFreshToken();
      const saved = await upsertOffer(config.apiBaseUrl, token, payload);
      setOffers([saved]);
    },
    [config.apiBaseUrl, getFreshToken, isMockMode, onSaveOfferOverride],
  );

  const selectedMatch =
    matches.find((m) => m.match_id === selectedMatchId) ?? matches[0] ?? null;
  const selectedExact = selectedMatch ? revealedLocations[selectedMatch.match_id] : undefined;
  const selectedAwaiting = selectedMatch
    ? awaitingPartyByMatch[selectedMatch.match_id]
    : undefined;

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

      <main
        style={{
          padding: '1.25rem 1.5rem',
          maxWidth: '1200px',
          width: '100%',
          margin: '0 auto',
          display: 'grid',
          gap: '1rem',
        }}
      >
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
        ) : loading ? (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '0.5rem',
              padding: '2rem',
              color: 'var(--text-secondary)',
            }}
          >
            <RefreshCw size={16} />
            <span>Loading missions and depot stockpile...</span>
          </div>
        ) : (
          <>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))',
                gap: '1rem',
              }}
            >
              {/* Mission Queue */}
              <section
                aria-label="Mission Queue"
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: '12px',
                  padding: '1rem 1.25rem',
                }}
              >
                <h2 style={{ margin: '0 0 0.75rem', fontSize: '0.95rem' }}>
                  Mission Queue — {orgId}
                </h2>
                {matches.length === 0 ? (
                  <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: '0.88rem' }}>
                    No active missions assigned to {orgId} yet.
                  </p>
                ) : (
                  <div style={{ display: 'grid', gap: '0.5rem' }}>
                    {matches.map((m) => {
                      const active = m.match_id === selectedMatch?.match_id;
                      return (
                        <button
                          key={m.match_id}
                          type="button"
                          onClick={() => setSelectedMatchId(m.match_id)}
                          style={{
                            textAlign: 'left',
                            padding: '0.75rem',
                            borderRadius: '8px',
                            border: `1px solid ${
                              active ? 'var(--accent-blue)' : 'var(--border-subtle)'
                            }`,
                            background: active ? 'var(--bg-elevated)' : 'var(--bg-primary)',
                            color: 'var(--text-primary)',
                            cursor: 'pointer',
                            display: 'grid',
                            gap: '0.25rem',
                          }}
                        >
                          <div
                            style={{
                              display: 'flex',
                              justifyContent: 'space-between',
                              fontSize: '0.85rem',
                              fontWeight: 600,
                            }}
                          >
                            <span>UID {m.uid}</span>
                            <span style={{ textTransform: 'uppercase', fontSize: '0.75rem' }}>
                              {m.status}
                            </span>
                          </div>
                          <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                            {m.allocations
                              .map((a) => `${a.quantity}× ${RESOURCE_LABELS[a.resource]}`)
                              .join(', ')}{' '}
                            · ETA {m.eta_min}m
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>

              {/* Masked Victim Panel & Two-Party Reveal */}
              <section
                aria-label="Victim Location Panel"
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: '12px',
                  padding: '1rem 1.25rem',
                  display: 'grid',
                  gap: '0.75rem',
                  alignContent: 'start',
                }}
              >
                <h2 style={{ margin: 0, fontSize: '0.95rem' }}>Victim Panel</h2>
                {!selectedMatch ? (
                  <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: '0.88rem' }}>
                    Select a mission to inspect masked coordinates or request two-party reveal.
                  </p>
                ) : (
                  <>
                    <dl
                      style={{
                        margin: 0,
                        display: 'grid',
                        gridTemplateColumns: '130px 1fr',
                        gap: '0.4rem 0.75rem',
                        fontSize: '0.84rem',
                      }}
                    >
                      <dt style={{ color: 'var(--text-secondary)' }}>Match ID</dt>
                      <dd style={{ margin: 0 }}>
                        <code>{selectedMatch.match_id}</code>
                      </dd>

                      <dt style={{ color: 'var(--text-secondary)' }}>Victim UID</dt>
                      <dd style={{ margin: 0 }}>
                        <code>{selectedMatch.uid}</code>
                      </dd>

                      <dt style={{ color: 'var(--text-secondary)' }}>Status</dt>
                      <dd style={{ margin: 0, textTransform: 'capitalize' }}>
                        {selectedMatch.status.replace(/_/g, ' ')}
                      </dd>

                      <dt style={{ color: 'var(--text-secondary)' }}>Location</dt>
                      <dd style={{ margin: 0 }}>
                        {selectedExact ? (
                          <span style={{ color: '#6ee7b7', fontWeight: 600 }}>
                            {selectedExact.lat.toFixed(4)}, {selectedExact.lon.toFixed(4)} (Exact —
                            in-memory only)
                          </span>
                        ) : (
                          <span>
                            {selectedMatch.lat.toFixed(2)}, {selectedMatch.lon.toFixed(2)} (Masked
                            approximate area)
                          </span>
                        )}
                      </dd>
                    </dl>

                    {selectedExact ? (
                      <div
                        role="status"
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: '0.5rem',
                          padding: '0.6rem 0.75rem',
                          borderRadius: '8px',
                          background: 'rgba(16, 185, 129, 0.12)',
                          border: '1px solid rgba(16, 185, 129, 0.4)',
                          color: '#6ee7b7',
                          fontSize: '0.82rem',
                        }}
                      >
                        <ShieldCheck size={16} />
                        <span>
                          Two-party reveal complete. Coordinates are held in memory only and cleared
                          on page reload.
                        </span>
                      </div>
                    ) : selectedAwaiting ? (
                      <div
                        role="status"
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: '0.5rem',
                          padding: '0.65rem 0.85rem',
                          borderRadius: '8px',
                          background: 'rgba(245, 158, 11, 0.12)',
                          border: '1px solid rgba(245, 158, 11, 0.4)',
                          color: '#fcd34d',
                          fontSize: '0.82rem',
                        }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
                          <Clock size={15} />
                          Waiting for the other party ({selectedAwaiting}) to consent.
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            setRevealError(null);
                            setRevealTarget(selectedMatch);
                          }}
                          style={{
                            padding: '0.3rem 0.6rem',
                            borderRadius: '6px',
                            border: '1px solid rgba(245, 158, 11, 0.5)',
                            background: 'transparent',
                            color: '#fcd34d',
                            cursor: 'pointer',
                            fontSize: '0.75rem',
                          }}
                        >
                          Check / Re-submit
                        </button>
                      </div>
                    ) : (
                      <div>
                        <button
                          type="button"
                          onClick={() => {
                            setRevealError(null);
                            setRevealTarget(selectedMatch);
                          }}
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '0.4rem',
                            padding: '0.5rem 0.9rem',
                            borderRadius: '8px',
                            border: 'none',
                            background: 'var(--accent-blue)',
                            color: '#fff',
                            fontWeight: 600,
                            cursor: 'pointer',
                            fontSize: '0.84rem',
                          }}
                        >
                          <Eye size={15} />
                          Request Exact Location Reveal
                        </button>
                      </div>
                    )}
                  </>
                )}
              </section>
            </div>

            <ProviderMap
              offers={offers}
              matches={matches}
              selectedMatchId={selectedMatch?.match_id ?? null}
              revealedLocations={revealedLocations}
            />

            <StockpileGrid orgId={orgId} offers={offers} onSaveOffer={handleSaveOffer} />
          </>
        )}
      </main>

      {revealTarget && (
        <RevealConfirmModal
          matchId={revealTarget.match_id}
          uid={revealTarget.uid}
          submitting={revealSubmitting}
          error={revealError}
          onConfirm={handleConfirmReveal}
          onCancel={() => setRevealTarget(null)}
        />
      )}
    </div>
  );
}
