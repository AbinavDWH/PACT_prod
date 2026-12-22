import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { Offer } from '../../admin/types';
import type { ExactLocation, ProjectedMatch } from '../types';

const MASKED_AREA_RADIUS_M = 1100;

function textTooltip(text: string): HTMLElement {
  const span = document.createElement('span');
  span.appendChild(document.createTextNode(text));
  return span;
}

export function ProviderMap({
  offers,
  matches,
  selectedMatchId,
  revealedLocations,
}: {
  offers: Offer[];
  matches: ProjectedMatch[];
  selectedMatchId: string | null;
  revealedLocations: Record<string, ExactLocation>;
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

    for (const offer of offers) {
      if (offer.lat === undefined || offer.lon === undefined) continue;
      const pos: L.LatLngExpression = [offer.lat, offer.lon];
      boundsPoints.push(pos);
      L.circleMarker(pos, {
        radius: 7,
        color: '#10b981',
        fillColor: '#10b981',
        fillOpacity: 0.85,
      })
        .bindTooltip(() => textTooltip(`Depot: ${offer.provider_id}`))
        .addTo(group);
    }

    for (const match of matches) {
      const exact = revealedLocations[match.match_id];
      const isSelected = match.match_id === selectedMatchId;
      const destPos: L.LatLngExpression = exact
        ? [exact.lat, exact.lon]
        : [match.lat, match.lon];
      boundsPoints.push(destPos);

      if (exact) {
        L.circleMarker(destPos, {
          radius: 8,
          color: '#ef4444',
          fillColor: '#ef4444',
          fillOpacity: 0.9,
        })
          .bindTooltip(() => textTooltip(`Exact SOS Pin: ${match.uid} (revealed)`))
          .addTo(group);
      } else {
        L.circle(destPos, {
          radius: MASKED_AREA_RADIUS_M,
          color: isSelected ? '#f59e0b' : '#ef4444',
          weight: isSelected ? 2.5 : 1.5,
          fillColor: '#ef4444',
          fillOpacity: 0.18,
        })
          .bindTooltip(() => textTooltip(`Approximate SOS Area: ${match.uid} (masked)`))
          .addTo(group);
      }

      const depot = offers.find((o) => o.provider_id === match.provider_id);
      if (depot?.lat !== undefined && depot?.lon !== undefined) {
        L.polyline([[depot.lat, depot.lon], destPos], {
          color: isSelected ? '#3b82f6' : '#64748b',
          weight: isSelected ? 2.5 : 1.5,
          dashArray: '5 5',
        })
          .bindTooltip(() =>
            textTooltip(`${match.provider_id} → ${match.uid} (Straight-line vector, not road route)`),
          )
          .addTo(group);
      }
    }

    if (boundsPoints.length > 0) {
      map.fitBounds(L.latLngBounds(boundsPoints), { padding: [30, 30], maxZoom: 13 });
    }
  }, [matches, offers, revealedLocations, selectedMatchId]);

  return (
    <section
      aria-label="Provider Mission Map"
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
        <h2 style={{ margin: 0, fontSize: '0.95rem' }}>Provider Map</h2>
        <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
          Green: Depot · Red circle: Masked area · Red pin: Exact (after 2-party reveal) · Dashed:
          Straight-line vector (not road route)
        </span>
      </div>
      <div
        ref={containerRef}
        style={{
          width: '100%',
          height: '280px',
          borderRadius: '8px',
          overflow: 'hidden',
          border: '1px solid var(--border-subtle)',
          background: '#0f172a',
        }}
      />
    </section>
  );
}
