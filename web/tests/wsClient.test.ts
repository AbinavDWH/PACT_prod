import { describe, expect, it, vi } from 'vitest';
import { AgentWsClient, type WsConnectionStatus, type WsLike } from '../src/ws/client';
import type { AgentEvent } from '../src/ws/events';
import { MOCK_AGENT_EVENTS, MOCK_RUN_ID } from '../src/mocks/mockEvents';

class MockWebSocket implements WsLike {
  readyState = 0;
  onopen: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent<string>) => void) | null = null;
  sent: string[] = [];

  open(): void {
    this.readyState = 1;
    this.onopen?.(new Event('open'));
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
  }

  dropConnection(): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent('close', { code: 1006 }));
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.readyState = 3;
  }
}

describe('AgentWsClient reconnect and replay', () => {
  it('replays missed events without duplicates or out-of-order delivery and refreshes expired tokens', async () => {
    vi.useFakeTimers();

    const sockets: MockWebSocket[] = [];
    const connectedUrls: string[] = [];
    let tokenCounter = 0;
    const getFreshToken = vi.fn(async () => {
      tokenCounter += 1;
      return `jwt-token-${tokenCounter}`;
    });

    // Server store starts with seq 1..2
    const serverEvents: AgentEvent[] = [...MOCK_AGENT_EVENTS.slice(0, 2)];

    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      const runId = url.searchParams.get('run_id');
      const since = Number(url.searchParams.get('since') ?? '0');

      const items = serverEvents.filter(
        (ev) => (!runId || ev.run_id === runId) && ev.seq > since,
      );
      return new Response(JSON.stringify({ items }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });

    const received: AgentEvent[] = [];

    const client = new AgentWsClient({
      wsUrl: 'wss://example.test/staging',
      apiBaseUrl: 'https://api.example.test',
      getFreshToken,
      onEvent: (ev) => received.push(ev),
      createWebSocket: (url) => {
        connectedUrls.push(url);
        const ws = new MockWebSocket();
        sockets.push(ws);
        return ws;
      },
      fetchFn: fetchFn as unknown as typeof fetch,
      baseReconnectMs: 50,
      maxReconnectMs: 100,
    });

    client.start();
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(connectedUrls[0]).toContain('token=jwt-token-1');

    // Open socket 1 -> replays seq 1, 2
    sockets[0]!.open();
    await vi.waitFor(() => expect(received.map((e) => e.seq)).toEqual([1, 2]));

    // Live event seq 3 arrives (and also exists in server store)
    serverEvents.push(MOCK_AGENT_EVENTS[2]!);
    sockets[0]!.emitMessage(MOCK_AGENT_EVENTS[2]!);
    expect(received.map((e) => e.seq)).toEqual([1, 2, 3]);

    // Disconnect! While offline, server generates seq 4 and 5 (and a second concurrent run seq 1)
    sockets[0]!.dropConnection();
    const secondRunEv: AgentEvent = {
      ...MOCK_AGENT_EVENTS[0]!,
      run_id: 'run_01JFQ8Z6M3K9T2V7X4B5N6P999',
      seq: 1,
      created_at: '2026-12-22T09:00:03.500Z',
    };
    serverEvents.push(MOCK_AGENT_EVENTS[3]!, MOCK_AGENT_EVENTS[4]!, secondRunEv);

    // Advance timer to trigger reconnect with refreshed token
    await vi.advanceTimersByTimeAsync(200);
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(connectedUrls[1]).toContain('token=jwt-token-2');

    // Open socket 2 and also send a duplicate seq 5 + new seq 6 during replay
    sockets[1]!.open();
    sockets[1]!.emitMessage(MOCK_AGENT_EVENTS[4]!); // duplicate of replay
    sockets[1]!.emitMessage(MOCK_AGENT_EVENTS[5]!); // live seq 6 during replay

    await vi.waitFor(() => expect(received.length).toBe(7));

    const primaryRunSeqs = received
      .filter((e) => e.run_id === MOCK_RUN_ID)
      .map((e) => e.seq);
    expect(primaryRunSeqs).toEqual([1, 2, 3, 4, 5, 6]);

    const secondRunSeqs = received
      .filter((e) => e.run_id === 'run_01JFQ8Z6M3K9T2V7X4B5N6P999')
      .map((e) => e.seq);
    expect(secondRunSeqs).toEqual([1]);

    client.stop();
    vi.useRealTimers();
  });

  it('requests limit=200 and follows next_cursor until null', async () => {
    const sockets: MockWebSocket[] = [];
    const requestedUrls: string[] = [];

    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const urlStr = String(input);
      requestedUrls.push(urlStr);
      const url = new URL(urlStr);
      expect(Number(url.searchParams.get('limit'))).toBeLessThanOrEqual(200);
      expect(url.searchParams.get('limit')).toBe('200');

      const cursor = url.searchParams.get('cursor');
      if (!cursor) {
        return new Response(
          JSON.stringify({
            items: MOCK_AGENT_EVENTS.slice(0, 2),
            next_cursor: 'page-2-token',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(
        JSON.stringify({
          items: MOCK_AGENT_EVENTS.slice(2, 4),
          next_cursor: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    });

    const received: AgentEvent[] = [];
    const client = new AgentWsClient({
      wsUrl: 'wss://example.test/staging',
      apiBaseUrl: 'https://api.example.test',
      getFreshToken: async () => 'jwt-token',
      onEvent: (ev) => received.push(ev),
      createWebSocket: () => {
        const ws = new MockWebSocket();
        sockets.push(ws);
        return ws;
      },
      fetchFn: fetchFn as unknown as typeof fetch,
    });

    client.start();
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    sockets[0]!.open();

    await vi.waitFor(() => expect(received.map((e) => e.seq)).toEqual([1, 2, 3, 4]));
    expect(requestedUrls).toHaveLength(2);
    expect(requestedUrls[1]).toContain('cursor=page-2-token');

    client.stop();
  });

  it('keeps WS status connected when history replay fails while socket is open', async () => {
    const sockets: MockWebSocket[] = [];
    const statuses: Array<{ status: WsConnectionStatus; err: string | null | undefined }> = [];

    const fetchFn = vi.fn(async () => {
      return new Response(
        JSON.stringify({ code: 'BAD_REQUEST', message: 'Invalid limit' }),
        { status: 400, headers: { 'Content-Type': 'application/json' } },
      );
    });

    const received: AgentEvent[] = [];
    const client = new AgentWsClient({
      wsUrl: 'wss://example.test/staging',
      apiBaseUrl: 'https://api.example.test',
      getFreshToken: async () => 'jwt-token',
      onEvent: (ev) => received.push(ev),
      onStatusChange: (status, err) => statuses.push({ status, err }),
      createWebSocket: () => {
        const ws = new MockWebSocket();
        sockets.push(ws);
        return ws;
      },
      fetchFn: fetchFn as unknown as typeof fetch,
    });

    client.start();
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    sockets[0]!.open();

    await vi.waitFor(() =>
      expect(statuses.some((s) => s.status === 'connected' && s.err?.includes('400'))).toBe(true),
    );
    expect(statuses.some((s) => s.status === 'error')).toBe(false);

    // Live events still arrive on the open socket
    sockets[0]!.emitMessage(MOCK_AGENT_EVENTS[0]!);
    expect(received).toHaveLength(1);

    client.stop();
  });
});
