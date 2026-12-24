import { describe, expect, it } from 'vitest';
import { applyEventToRuns } from '../../web/src/admin/runState';
import type { RunState } from '../../web/src/admin/types';
import {
  buildSignedQFrame,
  describeLivePlan,
  DryRunCoordinator,
  type SimulatedNeedInput,
} from '../src/e2eRaceHarness';

describe('KEH-09 E2E & Race Suite (Dry Run)', () => {
  it('handles 10 concurrent mixed HTTP/SMS requests against one depot with zero double allocation', async () => {
    // Depot has 24 W kits; 10 concurrent users each request 6 W kits -> at most 4 can succeed (24 W)
    const coordinator = new DryRunCoordinator({
      provider_id: 'NGO_TN_RED_CROSS',
      available_w: 24,
    });

    const inputs: SimulatedNeedInput[] = Array.from({ length: 10 }, (_, idx) => {
      const uid = `Q9${String(idx).padStart(2, '0')}`;
      const isSms = idx % 2 === 0;
      return {
        kind: isSms ? 'sms' : 'http',
        uid,
        seq: idx + 1,
        senderKey: `sender_${idx}`,
        quantityW: 6,
        frame: isSms ? buildSignedQFrame(idx + 1, uid) : undefined,
      };
    });

    const results = await coordinator.submitConcurrent(inputs);
    const allocated = results.filter((r) => r.allocatedQuantity > 0);
    const noStock = results.filter((r) => r.status === 'no_stock');

    expect(allocated).toHaveLength(4);
    expect(noStock).toHaveLength(6);
    expect(coordinator.getRemainingStock()).toBe(0);

    const totalAllocated = coordinator
      .getAllocations()
      .reduce((sum, a) => sum + a.quantity, 0);
    expect(totalAllocated).toBe(24);
  });

  it('returns DUP ack_frame on duplicate SMS submission without double-allocating', async () => {
    const coordinator = new DryRunCoordinator({
      provider_id: 'NGO_TN_RED_CROSS',
      available_w: 20,
    });

    const frame = buildSignedQFrame(101, 'DUP1');
    const first: SimulatedNeedInput = {
      kind: 'sms',
      uid: 'DUP1',
      seq: 101,
      senderKey: 'hash_dup_sender',
      quantityW: 6,
      frame,
    };

    const [r1] = await coordinator.submitConcurrent([first]);
    const [r2] = await coordinator.submitConcurrent([first]);

    expect(r1?.status).toBe('accepted');
    expect(r1?.ackFrame).toContain('|ACK|');
    expect(r2?.status).toBe('duplicate');
    expect(r2?.ackFrame).toContain('|DUP|');
    expect(r2?.allocatedQuantity).toBe(0);
    expect(coordinator.getRemainingStock()).toBe(14);
  });

  it('handles manual reject -> A11 replan excluding rejected depot -> attempt 2', () => {
    const runId = 'run_01JFQ8Z6M3K9T2V7X4B5N6PRCE';
    let runs: Record<string, RunState> = {};

    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: runId,
      seq: 1,
      created_at: '2026-12-24T00:00:00Z',
      agent: 'A0',
      type: 'run.started',
      payload: {
        uid: 'RCE1',
        transport: 'http',
        situation: 'flood',
        urgency: 'critical',
        headcount_estimate: 3,
        needs: ['W'],
        location: { lat: 13.08, lon: 80.27 },
      },
    });
    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: runId,
      seq: 2,
      created_at: '2026-12-24T00:00:01Z',
      agent: 'A8',
      type: 'awaiting_admin',
      payload: {
        decision_id: 'dec_race_1',
        attempt: 1,
        recommended_option_id: 'fastest',
        reasoning: 'Initial plan uses NGO_TN_RED_CROSS',
        autopilot: true,
        expires_at: '2026-12-24T00:02:01Z',
      },
    });

    expect(runs[runId]?.pendingDecision?.attempt).toBe(1);

    // Admin rejects -> backend emits replan.triggered -> attempt 2 awaiting_admin
    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: runId,
      seq: 3,
      created_at: '2026-12-24T00:00:05Z',
      agent: 'A11',
      type: 'replan.triggered',
      payload: {
        decision_id: 'dec_race_1',
        attempt: 2,
        excluded_provider_ids: ['NGO_TN_RED_CROSS'],
        reason: 'Depot access road flooded',
      },
    });

    expect(runs[runId]?.pendingDecision).toBeNull();
    expect(runs[runId]?.replans[0]?.excluded_provider_ids).toEqual(['NGO_TN_RED_CROSS']);

    runs = applyEventToRuns(runs, {
      v: 2,
      run_id: runId,
      seq: 4,
      created_at: '2026-12-24T00:00:08Z',
      agent: 'A8',
      type: 'awaiting_admin',
      payload: {
        decision_id: 'dec_race_2',
        attempt: 2,
        recommended_option_id: 'max_coverage',
        reasoning: 'Replanned with GOV_TN_NDRF',
        autopilot: true,
        expires_at: '2026-12-24T00:02:08Z',
      },
    });

    expect(runs[runId]?.pendingDecision?.attempt).toBe(2);
    expect(runs[runId]?.pendingDecision?.decisionId).toBe('dec_race_2');
  });

  it('provides an explicit dry-run manifest before any live staging execution', () => {
    const manifest = describeLivePlan();
    expect(manifest.length).toBeGreaterThanOrEqual(4);
  });
});

// Live staging execution is strictly opt-in (requires PACT_E2E_LIVE=true + Abi approval).
const LIVE_ENABLED =
  process.env.PACT_E2E_LIVE === 'true' &&
  Boolean(process.env.PACT_API_BASE_URL) &&
  Boolean(process.env.PACT_TEST_FIELD_TOKEN) &&
  Boolean(process.env.PACT_TEST_VOLUNTEER_GW_TOKEN) &&
  Boolean(process.env.PACT_TEST_GATEWAY_ID) &&
  Boolean(process.env.PACT_TEST_SENDER_PHONE);

describe.skipIf(!LIVE_ENABLED)('KEH-09 Live Staging E2E & Race', () => {
  it('submits 10 concurrent mixed needs + SMS frames and verifies duplicate returns duplicate', async () => {
    const apiBase = process.env.PACT_API_BASE_URL!.replace(/\/+$/, '');
    const fieldToken = process.env.PACT_TEST_FIELD_TOKEN!;
    const gwToken = process.env.PACT_TEST_VOLUNTEER_GW_TOKEN!;
    const gatewayId = process.env.PACT_TEST_GATEWAY_ID!;
    const senderPhone = process.env.PACT_TEST_SENDER_PHONE!;
    const baseSeq = Math.floor(Date.now() / 1000) % 9000;

    const tasks = Array.from({ length: 10 }, async (_, idx) => {
      const seq = baseSeq + idx + 1;
      const uid = `Q9${String(idx).padStart(2, '0')}`;
      if (idx % 2 === 0) {
        const frame = buildSignedQFrame(seq, uid);
        const resp = await fetch(`${apiBase}/api/v1/sms/inbound`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${gwToken}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            frame,
            sender_phone: senderPhone,
            received_at: new Date().toISOString(),
            gateway_id: gatewayId,
          }),
        });
        return { kind: 'sms', status: resp.status, body: (await resp.json()) as Record<string, unknown> };
      }
      const resp = await fetch(`${apiBase}/api/v1/needs`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${fieldToken}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          uid,
          seq,
          situation: 'flood',
          headcount: '2',
          injury: '0',
          mobility: '3',
          urgency: 'C',
          resources: [{ resource: 'W', quantity: 6 }],
          lat: 13.08,
          lon: 80.27,
        }),
      });
      return { kind: 'http', status: resp.status, body: (await resp.json()) as Record<string, unknown> };
    });

    const settled = await Promise.all(tasks);
    for (const res of settled) {
      expect([202, 429]).toContain(res.status);
    }

    // Duplicate SMS probe
    const dupFrame = buildSignedQFrame(baseSeq + 1, 'Q900');
    const dupResp = await fetch(`${apiBase}/api/v1/sms/inbound`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${gwToken}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        frame: dupFrame,
        sender_phone: senderPhone,
        received_at: new Date().toISOString(),
        gateway_id: gatewayId,
      }),
    });
    expect(dupResp.status).toBe(202);
    const dupJson = (await dupResp.json()) as { status?: string; ack_frame?: string };
    expect(dupJson.status).toBe('duplicate');
    expect(dupJson.ack_frame).toContain('|DUP|');
  });
});
