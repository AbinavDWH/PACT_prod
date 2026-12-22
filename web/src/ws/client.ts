import { isAgentEvent, type AgentEvent } from './events';

export type WsConnectionStatus =
  | 'disconnected'
  | 'connecting'
  | 'replaying'
  | 'connected'
  | 'error';

export interface WsLike {
  readonly readyState: number;
  onopen: ((ev: Event) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent<string>) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface AgentWsClientOptions {
  wsUrl: string;
  apiBaseUrl: string;
  getFreshToken: () => Promise<string>;
  onEvent: (event: AgentEvent) => void;
  onStatusChange?: (status: WsConnectionStatus, errorMessage?: string | null) => void;
  createWebSocket?: (url: string) => WsLike;
  fetchFn?: typeof fetch;
  baseReconnectMs?: number;
  maxReconnectMs?: number;
  pingIntervalMs?: number;
}

interface EventListResponse {
  items: unknown[];
  next_cursor?: string | null;
}

const DEFAULT_BASE_RECONNECT_MS = 1000;
const DEFAULT_MAX_RECONNECT_MS = 30_000;
const DEFAULT_PING_INTERVAL_MS = 240_000; // 4 minutes (within 15-min ws_connections TTL)
const MAX_EVENTS_LIMIT = 200;

export function eventKey(runId: string, seq: number): string {
  return `${runId}:${seq}`;
}

export class AgentWsClient {
  private readonly options: AgentWsClientOptions;
  private ws: WsLike | null = null;
  private stopped = false;
  private reconnectAttempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;

  private readonly seenKeys = new Set<string>();
  private readonly lastSeqByRunId = new Map<string, number>();
  private readonly pendingLiveBuffer: AgentEvent[] = [];
  private isReplaying = false;

  constructor(options: AgentWsClientOptions) {
    this.options = options;
  }

  start(): void {
    this.stopped = false;
    void this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.clearTimers();
    if (this.ws) {
      this.ws.onopen = null;
      this.ws.onclose = null;
      this.ws.onerror = null;
      this.ws.onmessage = null;
      this.ws.close(1000, 'Client closed');
      this.ws = null;
    }
    this.setStatus('disconnected');
  }

  getLastSeqByRunId(): ReadonlyMap<string, number> {
    return this.lastSeqByRunId;
  }

  private setStatus(status: WsConnectionStatus, errorMessage: string | null = null): void {
    this.options.onStatusChange?.(status, errorMessage);
  }

  private clearTimers(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.pingTimer !== null) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private async connect(): Promise<void> {
    if (this.stopped) return;
    this.clearTimers();
    this.setStatus('connecting');

    let token: string;
    try {
      token = await this.options.getFreshToken();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Token refresh failed';
      this.setStatus('error', msg);
      this.scheduleReconnect();
      return;
    }

    if (this.stopped) return;

    // Cognito JWT is passed via `token` query parameter on $connect per openapi_gateway.yaml
    const separator = this.options.wsUrl.includes('?') ? '&' : '?';
    const url = `${this.options.wsUrl}${separator}token=${encodeURIComponent(token)}`;
    const factory = this.options.createWebSocket ?? ((u: string) => new WebSocket(u));
    const ws = factory(url);
    this.ws = ws;

    ws.onopen = () => {
      if (this.stopped) return;
      this.reconnectAttempts = 0;
      this.startPingLoop();
      void this.replayMissedEvents(token);
    };

    ws.onmessage = (ev: MessageEvent<string>) => {
      if (this.stopped) return;
      let parsed: unknown;
      try {
        parsed = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (!isAgentEvent(parsed)) return;

      if (this.isReplaying) {
        this.pendingLiveBuffer.push(parsed);
        return;
      }
      this.emitIfNew(parsed);
    };

    ws.onerror = () => {
      if (this.stopped) return;
      this.setStatus('error', 'WebSocket connection error');
    };

    ws.onclose = () => {
      if (this.stopped) return;
      this.clearTimers();
      this.ws = null;
      this.setStatus('disconnected');
      this.scheduleReconnect();
    };
  }

  private startPingLoop(): void {
    const interval = this.options.pingIntervalMs ?? DEFAULT_PING_INTERVAL_MS;
    this.pingTimer = setInterval(() => {
      if (this.ws && this.ws.readyState === 1) {
        this.ws.send(JSON.stringify({ action: 'ping' }));
      }
    }, interval);
  }

  private scheduleReconnect(): void {
    if (this.stopped) return;
    const base = this.options.baseReconnectMs ?? DEFAULT_BASE_RECONNECT_MS;
    const max = this.options.maxReconnectMs ?? DEFAULT_MAX_RECONNECT_MS;
    const exp = Math.min(max, base * 2 ** this.reconnectAttempts);
    const jitter = Math.floor(Math.random() * Math.min(500, exp * 0.25));
    this.reconnectAttempts += 1;
    this.reconnectTimer = setTimeout(() => {
      void this.connect();
    }, exp + jitter);
  }

  private async replayMissedEvents(token: string): Promise<void> {
    this.isReplaying = true;
    this.setStatus('replaying');

    const fetchImpl = this.options.fetchFn ?? fetch;
    const collected: AgentEvent[] = [];

    try {
      // 1) Replay per known run_id with its last seen seq so nothing is skipped
      const runIds = Array.from(this.lastSeqByRunId.keys());
      for (const runId of runIds) {
        const since = this.lastSeqByRunId.get(runId) ?? 0;
        const events = await this.fetchEvents(fetchImpl, token, { runId, since });
        collected.push(...events);
      }

      // 2) Also query since=0 (no run_id) to discover any runs started while disconnected
      const discoveryEvents = await this.fetchEvents(fetchImpl, token, { since: 0 });
      collected.push(...discoveryEvents);

      // Merge any live events that arrived while replay was in flight
      collected.push(...this.pendingLiveBuffer.splice(0, this.pendingLiveBuffer.length));

      // Sort deterministically by (created_at, run_id, seq) and emit unseen events
      collected.sort((a, b) => {
        if (a.run_id === b.run_id) {
          return a.seq - b.seq;
        }
        return a.created_at.localeCompare(b.created_at) || a.seq - b.seq;
      });

      for (const ev of collected) {
        this.emitIfNew(ev);
      }

      if (!this.stopped) {
        const socketOpen = this.ws?.readyState === 1;
        this.setStatus(socketOpen ? 'connected' : 'disconnected', null);
      }
    } catch (err) {
      // Flush any buffered live events even if replay failed, and keep WS status 'connected' if socket is open
      for (const ev of this.pendingLiveBuffer.splice(0, this.pendingLiveBuffer.length)) {
        this.emitIfNew(ev);
      }
      if (!this.stopped) {
        const socketOpen = this.ws?.readyState === 1;
        const msg = err instanceof Error ? err.message : 'History replay failed';
        this.setStatus(socketOpen ? 'connected' : 'error', msg);
      }
    } finally {
      this.isReplaying = false;
    }
  }

  private async fetchEvents(
    fetchImpl: typeof fetch,
    token: string,
    params: { runId?: string; since: number },
  ): Promise<AgentEvent[]> {
    const allEvents: AgentEvent[] = [];
    let cursor: string | null = null;
    const seenCursors = new Set<string>();

    do {
      const query = new URLSearchParams();
      if (params.runId) {
        query.set('run_id', params.runId);
      }
      query.set('since', String(params.since));
      query.set('limit', String(MAX_EVENTS_LIMIT));
      if (cursor) {
        query.set('cursor', cursor);
      }

      const url = `${this.options.apiBaseUrl}/api/v1/events?${query.toString()}`;
      const resp = await fetchImpl(url, {
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'application/json',
        },
      });

      if (!resp.ok) {
        throw new Error(`Event replay failed (${resp.status})`);
      }

      const body = (await resp.json()) as EventListResponse;
      if (body && Array.isArray(body.items)) {
        allEvents.push(...body.items.filter(isAgentEvent));
      }

      const nextCursor =
        typeof body?.next_cursor === 'string' && body.next_cursor.length > 0
          ? body.next_cursor
          : null;
      if (nextCursor && seenCursors.has(nextCursor)) {
        break;
      }
      if (nextCursor) {
        seenCursors.add(nextCursor);
      }
      cursor = nextCursor;
    } while (cursor !== null && !this.stopped);

    return allEvents;
  }

  private emitIfNew(ev: AgentEvent): void {
    const key = eventKey(ev.run_id, ev.seq);
    if (this.seenKeys.has(key)) {
      return;
    }
    const prevSeq = this.lastSeqByRunId.get(ev.run_id) ?? 0;
    if (ev.seq <= prevSeq) {
      return;
    }
    this.seenKeys.add(key);
    this.lastSeqByRunId.set(ev.run_id, ev.seq);
    this.options.onEvent(ev);
  }
}
