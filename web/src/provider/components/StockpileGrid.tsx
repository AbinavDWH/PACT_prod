import { useState } from 'react';
import { Package, Save } from 'lucide-react';
import { RESOURCE_LABELS, type Offer } from '../../admin/types';
import type { ResourceCode } from '../../ws/events';
import type { UpsertOfferPayload } from '../types';

export function StockpileGrid({
  orgId,
  offers,
  onSaveOffer,
}: {
  orgId: string;
  offers: Offer[];
  onSaveOffer: (payload: UpsertOfferPayload) => Promise<void>;
}) {
  const primaryOffer = offers[0] ?? null;
  const [quantities, setQuantities] = useState<Partial<Record<ResourceCode, number>>>(() => {
    const map: Partial<Record<ResourceCode, number>> = {};
    for (const item of primaryOffer?.resources ?? []) {
      map[item.resource] = item.quantity;
    }
    return map;
  });
  const [availability, setAvailability] = useState<'available' | 'limited' | 'unavailable'>(
    primaryOffer?.availability ?? 'available',
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  const handleSave = async () => {
    setError(null);
    setSavedMsg(null);
    const resources = (Object.entries(quantities) as Array<[ResourceCode, number]>)
      .filter(([, qty]) => typeof qty === 'number' && qty > 0)
      .map(([resource, quantity]) => ({ resource, quantity }));

    if (resources.length === 0) {
      setError('At least one resource must have quantity > 0.');
      return;
    }

    setSaving(true);
    try {
      await onSaveOffer({
        offer_id: primaryOffer?.offer_id,
        provider_id: orgId,
        org_type: primaryOffer?.org_type ?? 'ngo',
        resources,
        availability,
        radius_km: primaryOffer?.radius_km,
        eta_hours: primaryOffer?.eta_hours,
        location_code: primaryOffer?.location_code,
        lat: primaryOffer?.lat,
        lon: primaryOffer?.lon,
      });
      setSavedMsg('Stockpile updated.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update stockpile');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section
      aria-label="Stockpile Grid"
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '12px',
        padding: '1rem 1.25rem',
        display: 'grid',
        gap: '0.85rem',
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
          <Package size={18} color="#10b981" />
          <h2 style={{ margin: 0, fontSize: '0.95rem' }}>Depot Stockpile Grid ({orgId})</h2>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
          <label style={{ fontSize: '0.8rem' }}>
            Availability:{' '}
            <select
              value={availability}
              onChange={(e) =>
                setAvailability(e.target.value as 'available' | 'limited' | 'unavailable')
              }
              disabled={saving}
              style={{
                padding: '0.35rem 0.55rem',
                borderRadius: '6px',
                background: 'var(--bg-primary)',
                color: 'var(--text-primary)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              <option value="available">Available</option>
              <option value="limited">Limited</option>
              <option value="unavailable">Unavailable</option>
            </select>
          </label>

          <button
            type="button"
            disabled={saving}
            onClick={() => void handleSave()}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '0.35rem',
              padding: '0.45rem 0.85rem',
              borderRadius: '8px',
              border: 'none',
              background: 'var(--accent-emerald)',
              color: '#fff',
              fontWeight: 600,
              fontSize: '0.82rem',
              cursor: saving ? 'not-allowed' : 'pointer',
            }}
          >
            <Save size={14} />
            {saving ? 'Saving...' : 'Save Stockpile'}
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" style={{ color: '#fca5a5', fontSize: '0.82rem' }}>
          {error}
        </div>
      )}
      {savedMsg && (
        <div role="status" style={{ color: '#6ee7b7', fontSize: '0.82rem' }}>
          {savedMsg}
        </div>
      )}

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(190px, 1fr))',
          gap: '0.6rem',
        }}
      >
        {(Object.keys(RESOURCE_LABELS) as ResourceCode[]).map((code) => (
          <label
            key={code}
            style={{
              background: 'var(--bg-primary)',
              border: '1px solid var(--border-subtle)',
              borderRadius: '8px',
              padding: '0.6rem 0.75rem',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: '0.5rem',
              fontSize: '0.8rem',
            }}
          >
            <span>
              <strong>{code}</strong> · {RESOURCE_LABELS[code]}
            </span>
            <input
              type="number"
              min={0}
              max={99999}
              aria-label={`${RESOURCE_LABELS[code]} quantity`}
              value={quantities[code] ?? 0}
              onChange={(e) => {
                const val = Math.max(0, Math.min(99999, Number(e.target.value) || 0));
                setQuantities((prev) => ({ ...prev, [code]: val }));
              }}
              disabled={saving}
              style={{
                width: '72px',
                padding: '0.3rem 0.45rem',
                borderRadius: '6px',
                border: '1px solid var(--border-subtle)',
                background: 'var(--bg-surface)',
                color: 'var(--text-primary)',
                textAlign: 'right',
              }}
            />
          </label>
        ))}
      </div>
    </section>
  );
}
