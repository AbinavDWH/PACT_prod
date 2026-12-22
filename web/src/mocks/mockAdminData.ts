import type { AgentEvent } from '../ws/events';
import type { Offer, ProjectedRequest } from '../admin/types';
import { MOCK_RUN_ID } from './mockEvents';

export const MOCK_OFFERS: Offer[] = [
  {
    offer_id: 'OFFER_TN_RC_01',
    provider_id: 'NGO_TN_RED_CROSS',
    org_type: 'red_cross',
    resources: [
      { resource: 'W', quantity: 120 },
      { resource: 'F', quantity: 80 },
    ],
    resource_bitfield: '003',
    radius_km: 15,
    eta_hours: 1,
    availability: 'available',
    location_code: 'RA',
    lat: 13.0827,
    lon: 80.2707,
    updated_at: '2026-12-22T08:45:00.000Z',
  },
  {
    offer_id: 'OFFER_TN_NDRF_02',
    provider_id: 'GOV_TN_NDRF',
    org_type: 'government',
    resources: [
      { resource: 'W', quantity: 200 },
      { resource: 'X', quantity: 2 },
    ],
    resource_bitfield: '042',
    radius_km: 25,
    eta_hours: 1,
    availability: 'available',
    location_code: 'D1',
    lat: 13.23,
    lon: 80.31,
    updated_at: '2026-12-22T08:50:00.000Z',
  },
];

export const MOCK_REQUESTS: ProjectedRequest[] = [
  {
    request_id: 'REQ_01JFQ8Z6M3K9',
    run_id: MOCK_RUN_ID,
    uid: '7F3K',
    sender_hash: 'a1b2c3d4e5f60718',
    transport: 'sms',
    situation: 'flood',
    headcount_estimate: 3,
    injury: 'none',
    mobility: 'waterbound',
    urgency: 'critical',
    needs: [{ resource: 'W', quantity: 6 }],
    location_code: 'RA',
    lat: 13.08,
    lon: 80.27,
    geo_masked: true,
    status: 'assigned',
    created_at: '2026-12-22T09:00:00.000Z',
  },
];

export function buildFreshMockEvents(expiresInSeconds = 90): AgentEvent[] {
  const now = Date.now();
  const iso = (offsetMs: number) => new Date(now + offsetMs).toISOString();
  const expiresAt = iso(expiresInSeconds * 1000);

  return [
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 1,
      created_at: iso(-5000),
      agent: 'A0',
      type: 'run.started',
      payload: {
        uid: '7F3K',
        transport: 'sms',
        situation: 'flood',
        urgency: 'critical',
        headcount_estimate: 3,
        needs: ['W'],
        location: { lat: 13.08, lon: 80.27 },
      },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 2,
      created_at: iso(-4000),
      agent: 'A2',
      type: 'agent.entered',
      payload: { attempt: 1 },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 3,
      created_at: iso(-3500),
      agent: 'A2',
      type: 'agent.token',
      payload: { stream_id: 'A2-1', text: 'Triage P1: waterbound group of 3 in flood zone.' },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 4,
      created_at: iso(-3000),
      agent: 'A2',
      type: 'agent.completed',
      payload: { attempt: 1, summary: 'Priority P1, risk 8.5', simulated: false },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 5,
      created_at: iso(-2500),
      agent: 'A4',
      type: 'debate.turn',
      payload: {
        attempt: 1,
        round: 1,
        provider_id: 'NGO_TN_RED_CROSS',
        text: 'We are 4 km away with 120 water kits in stock.',
      },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 6,
      created_at: iso(-2000),
      agent: 'A5',
      type: 'options.proposed',
      payload: {
        attempt: 1,
        options: [
          {
            option_id: 'fastest',
            allocations: [{ provider_id: 'NGO_TN_RED_CROSS', resource: 'W', quantity: 6 }],
            coverage_ratio: 1.0,
            eta_min: 36,
          },
          {
            option_id: 'max_coverage',
            allocations: [{ provider_id: 'GOV_TN_NDRF', resource: 'W', quantity: 6 }],
            coverage_ratio: 1.0,
            eta_min: 48,
          },
        ],
      },
    },
    {
      v: 2,
      run_id: MOCK_RUN_ID,
      seq: 7,
      created_at: iso(-1000),
      agent: 'A8',
      type: 'awaiting_admin',
      payload: {
        decision_id: 'dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_1',
        attempt: 1,
        recommended_option_id: 'fastest',
        reasoning: 'P1 request, so the shortest ETA wins.',
        autopilot: true,
        expires_at: expiresAt,
      },
    },
  ];
}
