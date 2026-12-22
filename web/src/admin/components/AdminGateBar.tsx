import { useEffect, useMemo, useState } from 'react';
import { Clock, Check, XCircle, Sliders, Pin, AlertTriangle } from 'lucide-react';
import type { OptionId, SolverOption } from '../../ws/events';
import type { AdminDecisionActionRequest, Offer, PendingDecisionState } from '../types';

export function AdminGateBar({
  runId,
  decision,
  proposedOptions,
  offers,
  onSubmitAction,
}: {
  runId: string;
  decision: PendingDecisionState;
  proposedOptions: SolverOption[];
  offers: Offer[];
  onSubmitAction: (
    runId: string,
    decisionId: string,
    payload: AdminDecisionActionRequest,
  ) => Promise<void>;
}) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [mode, setMode] = useState<'default' | 'override' | 'pin' | 'reject'>('default');
  const [selectedOption, setSelectedOption] = useState<OptionId>(decision.recommendedOptionId);
  const [pinnedProvider, setPinnedProvider] = useState<string>('');
  const [rejectReason, setRejectReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSelectedOption(decision.recommendedOptionId);
    setMode('default');
    setRejectReason('');
    setError(null);
  }, [decision.decisionId, decision.recommendedOptionId]);

  useEffect(() => {
    if (!decision.expiresAt) return;
    setNowMs(Date.now());
    const id = setInterval(() => setNowMs(Date.now()), 250);
    return () => clearInterval(id);
  }, [decision.expiresAt]);

  const expiresMs = useMemo(
    () => (decision.expiresAt ? Date.parse(decision.expiresAt) : null),
    [decision.expiresAt],
  );
  const remainingSec =
    expiresMs !== null && !Number.isNaN(expiresMs)
      ? Math.max(0, Math.ceil((expiresMs - nowMs) / 1000))
      : null;

  const isExpired = remainingSec !== null && remainingSec <= 0;
  const isWaitingForEvent = decision.submittedAction !== null;
  const actionsDisabled = submitting || isWaitingForEvent || isExpired;

  const providerChoices = useMemo(() => {
    const ids = new Set<string>();
    for (const opt of proposedOptions) {
      for (const a of opt.allocations) ids.add(a.provider_id);
    }
    for (const o of offers) ids.add(o.provider_id);
    return Array.from(ids);
  }, [offers, proposedOptions]);

  const submit = async (payload: AdminDecisionActionRequest) => {
    if (actionsDisabled) return;
    setError(null);
    setSubmitting(true);
    try {
      await onSubmitAction(runId, decision.decisionId, payload);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to submit decision');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section
      aria-label="A8 Admin Gate"
      style={{
        background: 'var(--bg-elevated)',
        border: '2px solid var(--accent-blue)',
        borderRadius: '12px',
        padding: '1rem 1.25rem',
        display: 'grid',
        gap: '0.75rem',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '0.5rem',
        }}
      >
        <div>
          <strong style={{ fontSize: '0.95rem' }}>
            A8 Review Gate · Attempt {decision.attempt} · Recommended:{' '}
            <code>{decision.recommendedOptionId}</code>
          </strong>
          <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', marginTop: '0.2rem' }}>
            {decision.reasoning}
          </div>
        </div>

        <div
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.4rem',
            padding: '0.35rem 0.75rem',
            borderRadius: '999px',
            background: isExpired ? 'rgba(245, 158, 11, 0.2)' : 'var(--bg-primary)',
            border: '1px solid var(--border-subtle)',
            color: isExpired ? '#fcd34d' : 'var(--text-primary)',
            fontSize: '0.82rem',
            fontWeight: 600,
          }}
        >
          <Clock size={14} />
          {remainingSec === null
            ? 'No expiry'
            : isExpired
              ? 'Waiting for server...'
              : `${remainingSec}s remaining`}
        </div>
      </div>

      {isWaitingForEvent && (
        <div
          role="status"
          style={{
            padding: '0.55rem 0.75rem',
            borderRadius: '8px',
            background: 'rgba(59, 130, 246, 0.15)',
            border: '1px solid rgba(59, 130, 246, 0.4)',
            color: '#93c5fd',
            fontSize: '0.82rem',
          }}
        >
          Submitted ({decision.submittedAction}) — awaiting pipeline confirmation...
        </div>
      )}

      {error && (
        <div
          role="alert"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.55rem 0.75rem',
            borderRadius: '8px',
            background: 'rgba(239, 68, 68, 0.15)',
            border: '1px solid rgba(239, 68, 68, 0.45)',
            color: '#fca5a5',
            fontSize: '0.82rem',
          }}
        >
          <AlertTriangle size={15} />
          <span>{error}</span>
        </div>
      )}

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
        <button
          type="button"
          disabled={actionsDisabled}
          onClick={() => void submit({ action: 'approve' })}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.35rem',
            padding: '0.5rem 0.9rem',
            borderRadius: '8px',
            border: 'none',
            background: actionsDisabled ? '#334155' : 'var(--accent-emerald)',
            color: '#fff',
            fontWeight: 600,
            cursor: actionsDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          <Check size={15} />
          Approve
        </button>

        <button
          type="button"
          disabled={actionsDisabled}
          onClick={() => setMode(mode === 'override' ? 'default' : 'override')}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.35rem',
            padding: '0.5rem 0.85rem',
            borderRadius: '8px',
            border: '1px solid var(--border-subtle)',
            background: 'var(--bg-surface)',
            color: 'var(--text-primary)',
            cursor: actionsDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          <Sliders size={15} />
          Override Plan
        </button>

        <button
          type="button"
          disabled={actionsDisabled}
          onClick={() => setMode(mode === 'pin' ? 'default' : 'pin')}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.35rem',
            padding: '0.5rem 0.85rem',
            borderRadius: '8px',
            border: '1px solid var(--border-subtle)',
            background: 'var(--bg-surface)',
            color: 'var(--text-primary)',
            cursor: actionsDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          <Pin size={15} />
          Pin Provider
        </button>

        <button
          type="button"
          disabled={actionsDisabled}
          onClick={() => setMode(mode === 'reject' ? 'default' : 'reject')}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '0.35rem',
            padding: '0.5rem 0.85rem',
            borderRadius: '8px',
            border: '1px solid rgba(239, 68, 68, 0.5)',
            background: 'rgba(239, 68, 68, 0.14)',
            color: '#fca5a5',
            cursor: actionsDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          <XCircle size={15} />
          Reject
        </button>
      </div>

      {mode === 'override' && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
          <label style={{ fontSize: '0.82rem' }}>
            Select Plan:{' '}
            <select
              value={selectedOption}
              onChange={(e) => setSelectedOption(e.target.value as OptionId)}
              disabled={actionsDisabled}
              style={{
                padding: '0.4rem 0.6rem',
                borderRadius: '6px',
                background: 'var(--bg-primary)',
                color: 'var(--text-primary)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              {(proposedOptions.length > 0
                ? proposedOptions.map((o) => o.option_id)
                : (['fastest', 'max_coverage', 'least_depleting'] as OptionId[])
              ).map((optId) => (
                <option key={optId} value={optId}>
                  {optId}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={actionsDisabled}
            onClick={() =>
              void submit({ action: 'override', selected_option_id: selectedOption })
            }
            style={{
              padding: '0.45rem 0.85rem',
              borderRadius: '6px',
              border: 'none',
              background: 'var(--accent-blue)',
              color: '#fff',
              cursor: actionsDisabled ? 'not-allowed' : 'pointer',
            }}
          >
            Confirm Override
          </button>
        </div>
      )}

      {mode === 'pin' && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
          <label style={{ fontSize: '0.82rem' }}>
            Pin Provider:{' '}
            <select
              value={pinnedProvider}
              onChange={(e) => setPinnedProvider(e.target.value)}
              disabled={actionsDisabled}
              style={{
                padding: '0.4rem 0.6rem',
                borderRadius: '6px',
                background: 'var(--bg-primary)',
                color: 'var(--text-primary)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              <option value="">-- Choose provider --</option>
              {providerChoices.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={actionsDisabled || !pinnedProvider}
            onClick={() =>
              void submit({
                action: 'override',
                selected_option_id: selectedOption,
                pinned_provider_id: pinnedProvider,
              })
            }
            style={{
              padding: '0.45rem 0.85rem',
              borderRadius: '6px',
              border: 'none',
              background: 'var(--accent-blue)',
              color: '#fff',
              cursor: actionsDisabled || !pinnedProvider ? 'not-allowed' : 'pointer',
            }}
          >
            Confirm Pin
          </button>
        </div>
      )}

      {mode === 'reject' && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
          <input
            type="text"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            maxLength={500}
            placeholder="Reason for rejecting plan (triggers A11 replan)"
            disabled={actionsDisabled}
            style={{
              flex: '1 1 260px',
              padding: '0.45rem 0.65rem',
              borderRadius: '6px',
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-primary)',
              color: 'var(--text-primary)',
            }}
          />
          <button
            type="button"
            disabled={actionsDisabled || !rejectReason.trim()}
            onClick={() =>
              void submit({ action: 'reject', reason: rejectReason.trim() })
            }
            style={{
              padding: '0.45rem 0.85rem',
              borderRadius: '6px',
              border: 'none',
              background: 'var(--accent-red)',
              color: '#fff',
              cursor: actionsDisabled || !rejectReason.trim() ? 'not-allowed' : 'pointer',
            }}
          >
            Confirm Reject
          </button>
        </div>
      )}
    </section>
  );
}
