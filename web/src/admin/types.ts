import type {
  AgentId,
  Allocation,
  Attempt,
  MaskedLocation,
  OptionId,
  ResourceCode,
  SituationKey,
  SolverOption,
  StatusKey,
  UrgencyKey,
} from '../ws/events';

export const RESOURCE_LABELS: Record<ResourceCode, string> = {
  F: 'Food Kits',
  W: 'Water Kits',
  M: 'Medical Kits',
  T: 'Tents / Shelter',
  B: 'Blankets / Warmth',
  H: 'Hygiene Kits',
  X: 'Search & Rescue Squad',
  V: 'Evacuation Transport',
  P: 'Power / Generator Kits',
  I: 'Infant & Baby Kits',
  D: 'Doctor / Medical Field Team',
  E: 'Heavy Clearance Equipment',
};

export const AGENT_LABELS: Record<AgentId, string> = {
  A0: 'Intake',
  A1: 'Dedupe',
  A2: 'Triage',
  A3: 'Geo',
  A4: 'Advocates',
  A5: 'Solver',
  A6: 'Arbiter',
  A7: 'Redactor',
  A8: 'Admin Gate',
  A9: 'Narrator',
  A10: 'Commit',
  A11: 'Replan',
};

export const ALL_AGENTS: readonly AgentId[] = [
  'A0',
  'A1',
  'A2',
  'A3',
  'A4',
  'A5',
  'A6',
  'A7',
  'A8',
  'A9',
  'A10',
  'A11',
];

export interface ResourceQuantityItem {
  resource: ResourceCode;
  quantity: number;
}

export interface Offer {
  offer_id: string;
  provider_id: string;
  org_type: string;
  resources: ResourceQuantityItem[];
  resource_bitfield: string;
  capacity_bucket?: string;
  radius_km?: number;
  eta_hours?: number;
  availability: 'available' | 'limited' | 'unavailable';
  location_code?: string;
  lat?: number;
  lon?: number;
  updated_at: string;
}

export interface ProjectedRequest {
  request_id: string;
  run_id?: string;
  uid: string;
  org_id?: string;
  sender_hash: string;
  transport?: 'http' | 'sms';
  situation: SituationKey;
  headcount_estimate: number;
  injury: string;
  mobility: string;
  urgency: UrgencyKey;
  needs: ResourceQuantityItem[];
  vulnerabilities?: string[];
  location_code?: string;
  lat: number;
  lon: number;
  geo_masked: true;
  status: StatusKey;
  created_at: string;
}

export interface AdminDecisionActionRequest {
  action: 'approve' | 'override' | 'reject';
  selected_option_id?: OptionId;
  pinned_provider_id?: string;
  reason?: string;
}

export interface AdminDecisionActionResponse {
  action_id: string;
  decision_id: string;
  action: 'approve' | 'override' | 'reject';
  signal: 'send_task_success' | 'send_task_failure';
  selected_option_id?: OptionId;
  pinned_provider_id?: string;
  created_at: string;
}

export interface RouteInspectionTarget {
  runId: string;
  optionId: OptionId;
  allocation: Allocation;
  etaMin: number;
  coverageRatio?: number;
  depotLocation: MaskedLocation;
  sosLocation: MaskedLocation;
  isSimulated: boolean;
}

export type StageStatus = 'idle' | 'active' | 'completed';

export interface AgentStageState {
  status: StageStatus;
  attempt: Attempt | null;
  summary: string | null;
  simulated: boolean;
  updatedAt: string | null;
}

export interface PendingDecisionState {
  decisionId: string;
  attempt: Attempt;
  recommendedOptionId: OptionId;
  reasoning: string;
  autopilot: boolean;
  expiresAt: string | null;
  submittedAction: 'approve' | 'override' | 'reject' | null;
}

export interface RunState {
  runId: string;
  lastSeq: number;
  createdAt: string;
  uid: string | null;
  transport: 'http' | 'sms' | null;
  situation: SituationKey | null;
  urgency: UrgencyKey | null;
  headcountEstimate: number | null;
  needs: ResourceCode[];
  location: MaskedLocation | null;
  currentAttempt: Attempt;
  stages: Record<AgentId, AgentStageState>;
  streams: Record<string, { agent: AgentId; text: string }>;
  debateTurns: Array<{
    attempt: Attempt;
    round: 1 | 2;
    provider_id: string;
    text: string;
    created_at: string;
  }>;
  proposedOptions: SolverOption[];
  proposedAttempt: Attempt | null;
  pendingDecision: PendingDecisionState | null;
  replans: Array<{
    decision_id: string;
    attempt: Attempt;
    excluded_provider_ids: string[];
    reason: string;
    created_at: string;
  }>;
  committed: {
    match_id: string;
    uid: string;
    option_id: OptionId;
    decided_by: 'admin' | 'autopilot';
    allocations: Allocation[];
    eta_min: number;
    bulletin: string;
  } | null;
  notifications: Array<{
    outbox_id: string;
    frame_type: 'C' | 'A';
    match_id: string | null;
    recipient_id: string;
    delivery: 'queued' | 'pushed';
    created_at: string;
  }>;
  outcome: 'committed' | 'rejected' | 'no_match' | 'failed' | null;
  error: string | null;
  anySimulated: boolean;
}
