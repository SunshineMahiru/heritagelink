import { effectScope, type EffectScope } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentSession } from "../api/types";
import { useAgentSessionProgress } from "./useAgentSessionProgress";

vi.mock("../api/agent", () => ({
  agentApi: {
    getSession: vi.fn(),
  },
}));

vi.mock("../api/ws", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/ws")>();
  return {
    ...actual,
    wsApi: {
      createTicket: vi.fn(),
    },
  };
});

import { agentApi } from "../api/agent";
import { wsApi } from "../api/ws";

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  url: string;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(): void {
    // no-op for tests
  }

  close(): void {
    this.closed = true;
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

function makeSession(overrides: Partial<AgentSession> = {}): AgentSession {
  return {
    session_id: 10,
    session_type: "copywriting",
    work_id: 1,
    status: "active",
    phase: "generating",
    resumable_phase: null,
    current_step: "生成营销文案",
    progress: 0.4,
    last_message_preview: "文案生成中",
    total_tokens: 120,
    total_latency: 2.4,
    created_at: "2026-12-28T01:00:00Z",
    updated_at: "2026-12-28T01:00:05Z",
    ...overrides,
  };
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

async function flushMicrotasks(times = 10): Promise<void> {
  for (let i = 0; i < times; i += 1) {
    await Promise.resolve();
  }
}

const scopes: EffectScope[] = [];

function createProgress(options?: Parameters<typeof useAgentSessionProgress>[0]) {
  const scope = effectScope();
  scopes.push(scope);
  const progress = scope.run(() => useAgentSessionProgress(options));
  if (!progress) {
    throw new Error("failed to create agent session progress composable");
  }
  return progress;
}

describe("useAgentSessionProgress", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.mocked(wsApi.createTicket).mockResolvedValue({
      ticket: "ticket-1",
      expires_in: 300,
      websocket_url: "ws://preview/ws/agent",
    });
    vi.mocked(agentApi.getSession).mockResolvedValue(makeSession());
  });

  afterEach(() => {
    for (const scope of scopes.splice(0)) {
      scope.stop();
    }
    vi.useRealTimers();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
  });

  it("ignores a slow snapshot from an old session after a newer session starts", async () => {
    const slowSessionA = createDeferred<AgentSession>();
    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) => {
      if (sessionId === 1) {
        return slowSessionA.promise;
      }
      return Promise.resolve(
        makeSession({
          session_id: 2,
          status: "active",
          phase: "generating",
          progress: 0.8,
          current_step: "会话 B 进度 80%",
        }),
      );
    });
    const progress = createProgress();

    const startA = progress.start(1);
    await flushMicrotasks();
    expect(agentApi.getSession).toHaveBeenCalledWith(1);
    await progress.start(2);
    expect(progress.state.progress).toBe(0.8);
    expect(progress.state.currentStep).toBe("会话 B 进度 80%");

    slowSessionA.resolve(
      makeSession({
        session_id: 1,
        status: "active",
        phase: "generating",
        progress: 0.1,
        current_step: "旧会话 A 进度 10%",
      }),
    );
    await startA;
    await flushMicrotasks();

    expect(progress.state.progress).toBe(0.8);
    expect(progress.state.currentStep).toBe("会话 B 进度 80%");
    expect(progress.state.errorMessage).toBe("");
  });

  it("does not regress a completed session when a late running snapshot arrives and does not duplicate onCompleted", async () => {
    const slowSnapshot = createDeferred<AgentSession>();
    vi.mocked(agentApi.getSession).mockReturnValue(slowSnapshot.promise);
    const onCompleted = vi.fn();
    const progress = createProgress({ onCompleted });

    const starting = progress.start(10);
    await flushMicrotasks();
    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    ws.emitMessage({
      type: "completed",
      sequence: 1,
      status: "completed",
      phase: "completed",
      progress: 1,
    });
    expect(progress.state.status).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(onCompleted).toHaveBeenCalledTimes(1);

    slowSnapshot.resolve(
      makeSession({
        session_id: 10,
        status: "active",
        phase: "generating",
        progress: 0.2,
        current_step: "迟到快照",
      }),
    );
    await starting;
    await flushMicrotasks();

    expect(progress.state.status).toBe("completed");
    expect(progress.state.phase).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(progress.state.currentStep).toBe("生成完成");
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("falls back to polling after a ticket hangs past 5 seconds and stops polling after stop", async () => {
    vi.mocked(wsApi.createTicket).mockImplementation(() => new Promise(() => {}));
    const progress = createProgress({ pollIntervalMs: 2000 });

    const starting = progress.start(10);
    await vi.advanceTimersByTimeAsync(0);
    expect(agentApi.getSession).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(5100);
    await starting;
    expect(progress.state.transport).toBe("polling");
    expect(progress.state.degradedReason).toContain("实时连接不可用");
    expect(agentApi.getSession).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(2000);
    expect(agentApi.getSession).toHaveBeenCalledTimes(2);

    progress.stop();
    const callsAfterStop = vi.mocked(agentApi.getSession).mock.calls.length;
    await vi.advanceTimersByTimeAsync(6000);
    expect(vi.mocked(agentApi.getSession).mock.calls.length).toBe(callsAfterStop);
  });
});
