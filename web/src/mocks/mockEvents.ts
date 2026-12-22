import type { AgentEvent } from '../ws/events';

export const MOCK_RUN_ID = 'run_01JFQ8Z6M3K9T2V7X4B5N6P8RD';

export const MOCK_AGENT_EVENTS: AgentEvent[] = [
  {
    v: 2,
    run_id: MOCK_RUN_ID,
    seq: 1,
    created_at: '2026-12-22T09:00:00.000Z',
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
    created_at: '2026-12-22T09:00:01.000Z',
    agent: 'A2',
    type: 'agent.entered',
    payload: { attempt: 1 },
  },
  {
    v: 2,
    run_id: MOCK_RUN_ID,
    seq: 3,
    created_at: '2026-12-22T09:00:02.000Z',
    agent: 'A2',
    type: 'agent.completed',
    payload: { attempt: 1, summary: 'Priority P1, risk 8.5', simulated: false },
  },
  {
    v: 2,
    run_id: MOCK_RUN_ID,
    seq: 4,
    created_at: '2026-12-22T09:00:03.000Z',
    agent: 'A4',
    type: 'debate.turn',
    payload: {
      attempt: 1,
      round: 1,
      provider_id: 'NGO_TN_RED_CROSS',
      text: 'We are 4 km away with water in stock.',
    },
  },
  {
    v: 2,
    run_id: MOCK_RUN_ID,
    seq: 5,
    created_at: '2026-12-22T09:00:04.000Z',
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
          allocations: [{ provider_id: 'NGO_TN_RED_CROSS', resource: 'W', quantity: 6 }],
          coverage_ratio: 1.0,
          eta_min: 36,
        },
      ],
    },
  },
  {
    v: 2,
    run_id: MOCK_RUN_ID,
    seq: 6,
    created_at: '2026-12-22T09:00:05.000Z',
    agent: 'A8',
    type: 'awaiting_admin',
    payload: {
      decision_id: 'dec_01JFQ8Z6M3K9T2V7X4B5N6P8RD_1',
      attempt: 1,
      recommended_option_id: 'fastest',
      reasoning: 'P1 request, so the shortest ETA wins.',
      autopilot: true,
      expires_at: '2026-12-22T09:02:05.000Z',
    },
  },
];
