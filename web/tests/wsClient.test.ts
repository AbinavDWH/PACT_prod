import { describe, expect, it, vi } from 'vitest';
import { AgentWsClient, type WsLike } from '../src/ws/client';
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
});
