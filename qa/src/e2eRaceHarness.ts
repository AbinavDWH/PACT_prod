/**
 * KEH-09 E2E & Concurrency Race Harness.
 * Defaults to a deterministic in-memory dry run so shared staging inventory
 * and SMS outbox are never mutated unless PACT_E2E_LIVE=true is explicitly set.
 */

export interface DepotStock {
  provider_id: string;
  available_w: number;
}

export interface SimulatedNeedInput {
  kind: 'http' | 'sms';
  uid: string;
  seq: number;
  senderKey: string;
  quantityW: number;
  frame?: string;
}

export interface SimulatedSubmissionResult {
  uid: string;
  status: 'accepted' | 'duplicate' | 'no_stock';
  allocatedProviderId: string | null;
  allocatedQuantity: number;
  ackFrame?: string;
}

export function crc16CcittFalse(input: string): string {
  let crc = 0xffff;
  for (let i = 0; i < input.length; i += 1) {
    crc ^= input.charCodeAt(i) << 8;
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1) & 0xffff;
    }
  }
  return crc.toString(16).toUpperCase().padStart(4, '0');
}

export function buildSignedQFrame(seq: number, uid: string): string {
  const seqStr = String(seq).padStart(3, '0');
  // Q|seq|uid|situation(1=flood)|headcount(2=3-4)|injury(0)|mobility(3)|urgency(C)|needs(02=W)|CRC
  const body = `Q|${seqStr}|${uid}|1|2|0|3|C|02`;
  return `${body}|${crc16CcittFalse(body)}`;
}

export function buildAckFrame(seq: number, uid: string, state: 'ACK' | 'DUP'): string {
  const seqStr = String(seq).padStart(3, '0');
  const body = `C|${seqStr}|${uid}|${state}`;
  return `${body}|${crc16CcittFalse(body)}`;
}

export class DryRunCoordinator {
  private stockW: number;
  private readonly providerId: string;
  private readonly seenDedupeKeys = new Map<string, string>();
  private readonly allocations: Array<{ uid: string; provider_id: string; quantity: number }> = [];

  constructor(depot: DepotStock) {
    this.providerId = depot.provider_id;
    this.stockW = depot.available_w;
  }

  async submitConcurrent(inputs: SimulatedNeedInput[]): Promise<SimulatedSubmissionResult[]> {
    // Simulate concurrent arrival with randomized micro-delays
    return Promise.all(
      inputs.map(async (item, idx) => {
        await new Promise((r) => setTimeout(r, (idx % 3) * 2));
        const dedupeKey = `${item.senderKey}#${item.seq}#${item.frame ?? item.uid}`;
        if (this.seenDedupeKeys.has(dedupeKey)) {
          return {
            uid: item.uid,
            status: 'duplicate',
            allocatedProviderId: null,
            allocatedQuantity: 0,
            ackFrame: item.kind === 'sms' ? buildAckFrame(item.seq, item.uid, 'DUP') : undefined,
          };
        }
        this.seenDedupeKeys.set(dedupeKey, `run_${item.uid}`);

        // Atomic conditional reservation (mirrors DynamoDB ConditionExpression stock >= qty)
        if (this.stockW < item.quantityW) {
          return {
            uid: item.uid,
            status: 'no_stock',
            allocatedProviderId: null,
            allocatedQuantity: 0,
            ackFrame: item.kind === 'sms' ? buildAckFrame(item.seq, item.uid, 'ACK') : undefined,
          };
        }

        this.stockW -= item.quantityW;
        this.allocations.push({
          uid: item.uid,
          provider_id: this.providerId,
          quantity: item.quantityW,
        });

        return {
          uid: item.uid,
          status: 'accepted',
          allocatedProviderId: this.providerId,
          allocatedQuantity: item.quantityW,
          ackFrame: item.kind === 'sms' ? buildAckFrame(item.seq, item.uid, 'ACK') : undefined,
        };
      }),
    );
  }

  getRemainingStock(): number {
    return this.stockW;
  }

  getAllocations(): ReadonlyArray<{ uid: string; provider_id: string; quantity: number }> {
    return this.allocations;
  }
}

export function describeLivePlan(): string[] {
  return [
    '5x POST /api/v1/needs (HTTP SOS requests, 4W each)',
    '5x POST /api/v1/sms/inbound (SMS Q-frames, 4W each)',
    '1x duplicate POST /api/v1/sms/inbound (verifies DUP ack_frame)',
    '1x POST /api/v1/admin/decisions/{id}/action with action="reject" (verifies A11 replan.triggered)',
    'Side effects: decrements depot inventory in staging and may queue outbound C|/A| SMS items.',
  ];
}
