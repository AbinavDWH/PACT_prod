import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { Offer, ProjectedRequest, RouteInspectionTarget, RunState } from '../types';

const MASKED_AREA_RADIUS_M = 1100;

function textTooltip(text: string): HTMLElement {
  const span = document.createElement('span');
  span.appendChild(document.createTextNode(text));
  return span;
}

export function OperationsMap({
  offers,
  requests,
  activeRun,
  onInspectRoute,
}: {
  offers: Offer[];
  requests: ProjectedRequest[];
  activeRun: RunState | null;
  onInspectRoute: (target: RouteInspectionTarget) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerGroupRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = L.map(containerRef.current, {
      center: [13.08, 80.27],
      zoom: 10,
      attributionControl: true,
    });

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '© OpenStreetMap contributors',
      maxZoom: 18,
    }).addTo(map);

    const group = L.layerGroup().addTo(map);
    mapRef.current = map;
    layerGroupRef.current = group;

    return () => {
      map.remove();
      mapRef.current = null;
      layerGroupRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    const group = layerGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    const boundsPoints: L.LatLngExpression[] = [];

    // 1. Depot markers & search rings (only from backend Offer data)
    for (const offer of offers) {
      if (offer.lat === undefined || offer.lon === undefined) continue;
      const pos: L.LatLngExpression = [offer.lat, offer.lon];
      boundsPoints.push(pos);

      if (offer.radius_km && offer.radius_km > 0) {
        L.circle(pos, {
          radius: offer.radius_km * 1000,
          color: '#3b82f6',
          weight: 1,
          dashArray: '4 4',
          fillOpacity: 0.04,
        })
          .bindTooltip(() => textTooltip(`Depot ${offer.provider_id} search ring (${offer.radius_km} km)`))
          .addTo(group);
      }

      L.circleMarker(pos, {
        radius: 7,
        color: '#10b981',
        fillColor: '#10b981',
        fillOpacity: 0.85,
      })
        .bindTooltip(() =>
          textTooltip(`Depot: ${offer.provider_id} (${offer.availability})`),
        )
        .addTo(group);
    }

    // 2. Masked SOS areas from requests + active run
    const sosLocations = new Map<string, { lat: number; lon: number; label: string }>();
    for (const req of requests) {
      sosLocations.set(req.uid, {
        lat: req.lat,
        lon: req.lon,
        label: `Approximate SOS area: ${req.uid} (${req.situation}, ${req.urgency})`,
      });
    }
    if (activeRun?.location) {
      sosLocations.set(activeRun.uid ?? activeRun.runId, {
        lat: activeRun.location.lat,
        lon: activeRun.location.lon,
        label: `Approximate SOS area: ${activeRun.uid ?? activeRun.runId} (masked)`,
      });
    }

    for (const sos of sosLocations.values()) {
      const pos: L.LatLngExpression = [sos.lat, sos.lon];
      boundsPoints.push(pos);
      L.circle(pos, {
        radius: MASKED_AREA_RADIUS_M,
        color: '#ef4444',
        weight: 2,
        fillColor: '#ef4444',
        fillOpacity: 0.2,
      })
        .bindTooltip(() => textTooltip(sos.label))
        .addTo(group);
    }

    // 3. Straight-line dispatch vectors (explicitly labeled not road routes)
    if (activeRun?.location) {
      const dest: L.LatLngExpression = [activeRun.location.lat, activeRun.location.lon];
      const optionsToDraw = activeRun.committed
        ? [
            {
              option_id: activeRun.committed.option_id,
              allocations: activeRun.committed.allocations,
              eta_min: activeRun.committed.eta_min,
              coverage_ratio: undefined as number | undefined,
            },
          ]
        : activeRun.proposedOptions;

      for (const opt of optionsToDraw) {
        const isPrimary =
          opt.option_id ===
          (activeRun.committed?.option_id ?? activeRun.pendingDecision?.recommendedOptionId);

        for (const alloc of opt.allocations) {
          const depot = offers.find((o) => o.provider_id === alloc.provider_id);
          if (depot?.lat === undefined || depot?.lon === undefined) continue;

          const line = L.polyline([[depot.lat, depot.lon], dest], {
            color: isPrimary ? '#f59e0b' : '#94a3b8',
            weight: isPrimary ? 3 : 1.5,
            dashArray: isPrimary ? undefined : '6 4',
          });

          line.bindTooltip(() =>
            textTooltip(
              `${alloc.provider_id} → SOS (${opt.option_id}) — Straight-line vector, not a road route`,
            ),
          );
          line.on('click', () => {
            onInspectRoute({
              runId: activeRun.runId,
              optionId: opt.option_id,
              allocation: alloc,
              etaMin: opt.eta_min,
              coverageRatio: opt.coverage_ratio,
              depotLocation: { lat: depot.lat!, lon: depot.lon! },
              sosLocation: activeRun.location!,
              isSimulated: activeRun.anySimulated,
            });
          });
          line.addTo(group);
        }
      }
    }

    if (boundsPoints.length > 0) {
      map.fitBounds(L.latLngBounds(boundsPoints), { padding: [30, 30], maxZoom: 12 });
    }
  }, [activeRun, offers, onInspectRoute, requests]);

  return (
    <section
      aria-label="Operations Map"
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '12px',
        padding: '1rem',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '0.5rem',
          marginBottom: '0.65rem',
        }}
      >
        <h2 style={{ margin: 0, fontSize: '0.95rem' }}>Operations Map</h2>
        <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', display: 'flex', gap: '0.9rem', flexWrap: 'wrap' }}>
          <span>Green: Depot</span>
          <span>Blue dashed: Search ring (km)</span>
          <span>Red circle: Approximate SOS area (masked)</span>
          <span>Amber/Gray line: Straight-line vector (not road route)</span>
        </div>
      </div>

      <div
        ref={containerRef}
        style={{
          width: '100%',
          height: '320px',
          borderRadius: '8px',
          overflow: 'hidden',
          border: '1px solid var(--border-subtle)',
          background: '#0f172a',
        }}
      />
    </section>
  );
}
