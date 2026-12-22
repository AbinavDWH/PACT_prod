import type { AgentEvent, AgentId } from '../ws/events';
import { ALL_AGENTS, type AgentStageState, type RunState } from './types';

function createInitialStages(): Record<AgentId, AgentStageState> {
  const stages = {} as Record<AgentId, AgentStageState>;
  for (const id of ALL_AGENTS) {
    stages[id] = {
      status: 'idle',
      attempt: null,
      summary: null,
      simulated: false,
      updatedAt: null,
    };
  }
  return stages;
}

function createEmptyRun(runId: string, createdAt: string): RunState {
  return {
    runId,
    lastSeq: 0,
    createdAt,
    uid: null,
    transport: null,
    situation: null,
    urgency: null,
    headcountEstimate: null,
    needs: [],
    location: null,
    currentAttempt: 1,
    stages: createInitialStages(),
    streams: {},
    debateTurns: [],
    proposedOptions: [],
    proposedAttempt: null,
    pendingDecision: null,
    replans: [],
    committed: null,
    notifications: [],
    outcome: null,
    error: null,
    anySimulated: false,
  };
}

export function applyEventToRuns(
  prevRuns: Record<string, RunState>,
  ev: AgentEvent,
): Record<string, RunState> {
  const existing = prevRuns[ev.run_id] ?? createEmptyRun(ev.run_id, ev.created_at);
  if (ev.seq <= existing.lastSeq) {
    return prevRuns;
  }

  const next: RunState = {
    ...existing,
    lastSeq: ev.seq,
    stages: { ...existing.stages },
    streams: { ...existing.streams },
    debateTurns: [...existing.debateTurns],
    replans: [...existing.replans],
    notifications: [...existing.notifications],
  };

  switch (ev.type) {
    case 'run.started': {
      next.uid = ev.payload.uid;
      next.transport = ev.payload.transport;
      next.situation = ev.payload.situation;
      next.urgency = ev.payload.urgency;
      next.headcountEstimate = ev.payload.headcount_estimate;
      next.needs = [...ev.payload.needs];
      next.location = ev.payload.location;
      next.stages.A0 = {
        status: 'completed',
        attempt: 1,
        summary: `${ev.payload.situation} (${ev.payload.urgency})`,
        simulated: false,
        updatedAt: ev.created_at,
      };
      break;
    }

    case 'agent.entered': {
      next.currentAttempt = ev.payload.attempt;
      next.stages[ev.agent] = {
        ...next.stages[ev.agent],
        status: 'active',
        attempt: ev.payload.attempt,
        updatedAt: ev.created_at,
      };
      break;
    }

    case 'agent.completed': {
      next.currentAttempt = ev.payload.attempt;
      if (ev.payload.simulated) {
        next.anySimulated = true;
      }
      next.stages[ev.agent] = {
        status: 'completed',
        attempt: ev.payload.attempt,
        summary: ev.payload.summary,
        simulated: ev.payload.simulated,
        updatedAt: ev.created_at,
      };
      break;
    }

    case 'agent.token': {
      const prevStream = next.streams[ev.payload.stream_id];
      next.streams[ev.payload.stream_id] = {
        agent: ev.agent,
        text: (prevStream?.text ?? '') + ev.payload.text,
      };
      break;
    }

    case 'debate.turn': {
      next.debateTurns.push({
        attempt: ev.payload.attempt,
        round: ev.payload.round,
        provider_id: ev.payload.provider_id,
        text: ev.payload.text,
        created_at: ev.created_at,
      });
      break;
    }

    case 'options.proposed': {
      next.proposedAttempt = ev.payload.attempt;
      next.proposedOptions = [...ev.payload.options];
      break;
    }

    case 'awaiting_admin': {
      next.currentAttempt = ev.payload.attempt;
      next.stages.A8 = {
        ...next.stages.A8,
        status: 'active',
        attempt: ev.payload.attempt,
        summary: `Awaiting review (${ev.payload.recommended_option_id})`,
        updatedAt: ev.created_at,
      };
      next.pendingDecision = {
        decisionId: ev.payload.decision_id,
        attempt: ev.payload.attempt,
        recommendedOptionId: ev.payload.recommended_option_id,
        reasoning: ev.payload.reasoning,
        autopilot: ev.payload.autopilot,
        expiresAt: ev.payload.expires_at,
        submittedAction: null,
      };
      break;
    }

    case 'replan.triggered': {
      next.currentAttempt = ev.payload.attempt;
      next.stages.A8 = {
        ...next.stages.A8,
        status: 'completed',
        summary: 'Rejected — replanning',
        updatedAt: ev.created_at,
      };
      next.stages.A11 = {
        status: 'completed',
        attempt: ev.payload.attempt,
        summary: ev.payload.reason,
        simulated: false,
        updatedAt: ev.created_at,
      };
      next.replans.push({
        decision_id: ev.payload.decision_id,
        attempt: ev.payload.attempt,
        excluded_provider_ids: [...ev.payload.excluded_provider_ids],
        reason: ev.payload.reason,
        created_at: ev.created_at,
      });
      // Close pending gate bar when replan triggers
      if (
        next.pendingDecision &&
        (next.pendingDecision.decisionId === ev.payload.decision_id ||
          ev.payload.attempt > next.pendingDecision.attempt)
      ) {
        next.pendingDecision = null;
      }
      break;
    }

    case 'decision.committed': {
      next.stages.A8 = {
        ...next.stages.A8,
        status: 'completed',
        summary: `Decided by ${ev.payload.decided_by}`,
        updatedAt: ev.created_at,
      };
      next.committed = { ...ev.payload };
      // Close pending gate bar ONLY on decision.committed
      next.pendingDecision = null;
      break;
    }

    case 'notify.sent': {
      next.notifications.push({
        outbox_id: ev.payload.outbox_id,
        frame_type: ev.payload.frame_type,
        match_id: ev.payload.match_id,
        recipient_id: ev.payload.recipient_id,
        delivery: ev.payload.delivery,
        created_at: ev.created_at,
      });
      break;
    }

    case 'match.status_updated': {
      break;
    }

    case 'run.completed': {
      next.outcome = ev.payload.outcome;
      next.error = ev.payload.error;
      // Terminal state also closes any pending gate bar
      next.pendingDecision = null;
      break;
    }
  }

  return {
    ...prevRuns,
    [ev.run_id]: next,
  };
}

export function markDecisionSubmitted(
  prevRuns: Record<string, RunState>,
  runId: string,
  decisionId: string,
  action: 'approve' | 'override' | 'reject',
): Record<string, RunState> {
  const run = prevRuns[runId];
  if (!run || !run.pendingDecision || run.pendingDecision.decisionId !== decisionId) {
    return prevRuns;
  }
  return {
    ...prevRuns,
    [runId]: {
      ...run,
      pendingDecision: {
        ...run.pendingDecision,
        submittedAction: action,
      },
    },
  };
}
