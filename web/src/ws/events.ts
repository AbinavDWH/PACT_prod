/**
 * Strictly typed agent event definitions matching shared/events_schema.json (v2.0.0).
 * Never invent fields, roles, or event types not present in the locked schema.
 */

export type AgentId =
  | 'A0'
  | 'A1'
  | 'A2'
  | 'A3'
  | 'A4'
  | 'A5'
  | 'A6'
  | 'A7'
  | 'A8'
  | 'A9'
  | 'A10'
  | 'A11';

export type Attempt = 1 | 2 | 3 | 4;

export type OptionId = 'fastest' | 'max_coverage' | 'least_depleting';

export type ResourceCode =
  | 'F'
  | 'W'
  | 'M'
  | 'T'
  | 'B'
  | 'H'
  | 'X'
  | 'V'
  | 'P'
  | 'I'
  | 'D'
  | 'E';

export type SituationKey =
  | 'general'
  | 'flood'
  | 'earthquake'
  | 'building_collapse'
  | 'fire'
  | 'landslide'
  | 'cyclone'
  | 'medical_outbreak'
  | 'infrastructure_outage'
  | 'chemical_leak'
  | 'tsunami'
  | 'winter_storm';

export type UrgencyKey = 'low' | 'medium' | 'high' | 'critical';

export type StatusKey =
  | 'assigned'
  | 'dispatched'
  | 'in_transit'
  | 'delivered'
  | 'blocked'
  | 'cancelled'
  | 'self_resolved'
  | 'still_waiting';

export interface MaskedLocation {
  lat: number;
  lon: number;
}

export interface Allocation {
  provider_id: string;
  resource: ResourceCode;
  quantity: number;
}

export interface SolverOption {
  option_id: OptionId;
  allocations: Allocation[];
  coverage_ratio: number;
  eta_min: number;
}

interface BaseEvent<TAgent extends AgentId, TType extends string, TPayload> {
  v: 2;
  run_id: string;
  seq: number;
  created_at: string;
  agent: TAgent;
  type: TType;
  payload: TPayload;
}

export type RunStartedEvent = BaseEvent<
  'A0',
  'run.started',
  {
    uid: string;
    transport: 'http' | 'sms';
    situation: SituationKey;
    urgency: UrgencyKey;
    headcount_estimate: number;
    needs: ResourceCode[];
    location: MaskedLocation;
  }
>;

export type AgentEnteredEvent = BaseEvent<
  AgentId,
  'agent.entered',
  {
    attempt: Attempt;
  }
>;

export type AgentCompletedEvent = BaseEvent<
  AgentId,
  'agent.completed',
  {
    attempt: Attempt;
    summary: string;
    simulated: boolean;
  }
>;

export type AgentTokenEvent = BaseEvent<
  'A2' | 'A4' | 'A6' | 'A9',
  'agent.token',
  {
    stream_id: string;
    text: string;
  }
>;

export type DebateTurnEvent = BaseEvent<
  'A4',
  'debate.turn',
  {
    attempt: Attempt;
    round: 1 | 2;
    provider_id: string;
    text: string;
  }
>;

export type OptionsProposedEvent = BaseEvent<
  'A5',
  'options.proposed',
  {
    attempt: Attempt;
    options: SolverOption[];
  }
>;

export type AwaitingAdminEvent = BaseEvent<
  'A8',
  'awaiting_admin',
  {
    decision_id: string;
    attempt: Attempt;
    recommended_option_id: OptionId;
    reasoning: string;
    autopilot: boolean;
    expires_at: string | null;
  }
>;

export type ReplanTriggeredEvent = BaseEvent<
  'A11',
  'replan.triggered',
  {
    decision_id: string;
    attempt: Attempt;
    excluded_provider_ids: string[];
    reason: string;
  }
>;

export type DecisionCommittedEvent = BaseEvent<
  'A10',
  'decision.committed',
  {
    match_id: string;
    uid: string;
    option_id: OptionId;
    decided_by: 'admin' | 'autopilot';
    allocations: Allocation[];
    eta_min: number;
    bulletin: string;
  }
>;

export type NotifySentEvent = BaseEvent<
  'A1' | 'A10',
  'notify.sent',
  {
    outbox_id: string;
    frame_type: 'C' | 'A';
    match_id: string | null;
    recipient_id: string;
    delivery: 'queued' | 'pushed';
  }
>;

export type MatchStatusUpdatedEvent = BaseEvent<
  'A0',
  'match.status_updated',
  {
    match_id: string;
    status: StatusKey;
    previous_status: StatusKey;
    source: 'sms' | 'web' | 'app';
  }
>;

export type RunCompletedEvent = BaseEvent<
  AgentId,
  'run.completed',
  {
    outcome: 'committed' | 'rejected' | 'no_match' | 'failed';
    match_id: string | null;
    error: string | null;
  }
>;

export type AgentEvent =
  | RunStartedEvent
  | AgentEnteredEvent
  | AgentCompletedEvent
  | AgentTokenEvent
  | DebateTurnEvent
  | OptionsProposedEvent
  | AwaitingAdminEvent
  | ReplanTriggeredEvent
  | DecisionCommittedEvent
  | NotifySentEvent
  | MatchStatusUpdatedEvent
  | RunCompletedEvent;

export type AgentEventType = AgentEvent['type'];

const VALID_EVENT_TYPES = new Set<string>([
  'run.started',
  'agent.entered',
  'agent.completed',
  'agent.token',
  'debate.turn',
  'options.proposed',
  'awaiting_admin',
  'replan.triggered',
  'decision.committed',
  'notify.sent',
  'match.status_updated',
  'run.completed',
]);

export function isAgentEvent(value: unknown): value is AgentEvent {
  if (!value || typeof value !== 'object') return false;
  const obj = value as Record<string, unknown>;
  return (
    obj.v === 2 &&
    typeof obj.run_id === 'string' &&
    typeof obj.seq === 'number' &&
    Number.isInteger(obj.seq) &&
    obj.seq >= 1 &&
    typeof obj.created_at === 'string' &&
    typeof obj.agent === 'string' &&
    typeof obj.type === 'string' &&
    VALID_EVENT_TYPES.has(obj.type) &&
    obj.payload !== null &&
    typeof obj.payload === 'object'
  );
}
