import type { Allocation, OptionId, ResourceCode, StatusKey } from '../ws/events';

export interface ExactLocation {
  lat: number;
  lon: number;
  accuracy_m?: number | null;
}

export interface ProjectedMatch {
  match_id: string;
  request_id: string;
  run_id?: string;
  uid: string;
  provider_id: string;
  option_id?: OptionId;
  status: StatusKey;
  status_code?: string;
  status_seq?: number;
  allocations: Allocation[];
  eta_min: number;
  lat: number;
  lon: number;
  geo_masked: boolean;
  created_at: string;
  updated_at: string;
}

/**
 * matches_api.py returns either:
 * 1) Intermediate two-party consent response: geo_masked: true + awaiting_party
 * 2) Full reveal response: geo_masked: false + exact_location + revealed_at + revealed_by
 */
export interface RevealMatchResult extends ProjectedMatch {
  awaiting_party?: 'provider' | 'dispatcher';
  exact_location?: ExactLocation;
  revealed_at?: string;
  revealed_by?: string;
}

export interface UpsertOfferPayload {
  offer_id?: string;
  provider_id: string;
  org_type: string;
  resources: Array<{ resource: ResourceCode; quantity: number }>;
  capacity_bucket?: string;
  radius_km?: number;
  eta_hours?: number;
  availability: 'available' | 'limited' | 'unavailable';
  location_code?: string;
  lat?: number;
  lon?: number;
}

export interface GatewayRow {
  gateway_id: string;
  uid: string;
  region: 'tamil_nadu' | 'bhopal';
  device_label: string;
  carrier?: string | null;
  gateway_status: 'pending' | 'active' | 'suspended';
  connection_state: 'online' | 'offline';
  battery_pct: number | null;
  inbound_count: number;
  outbound_count: number;
  failed_count?: number;
  last_ping_at?: string | null;
  reason?: string | null;
  created_at: string;
}
