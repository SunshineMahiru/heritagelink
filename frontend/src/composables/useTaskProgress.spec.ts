import { effectScope, type EffectScope } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AnalysisTask } from "../api/types";
import { useTaskProgress } from "./useTaskProgress";

vi.mock("../api/works", () => ({
  worksApi: {
    getAnalysisTask: vi.fn(),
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

import { worksApi } from "../api/works";
import { wsApi } from "../api/ws";

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  url: string;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closeCalls = 0;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(): void {
    // no-op for tests
  }

  close(): void {
    this.closeCalls += 1;
  }
}

function makeTask(overrides: Partial<AnalysisTask> = {}): AnalysisTask {
  return {
    task_id: 42,
    work_id: 1,
    session_id: 88,
    status: "running",
    phase: "analyzing",
    progress: 0.35,
    current_step: "图像分类与 Grad-CAM 分析",
    result_work_id: null,
    error: null,
    created_at: "2026-12-28T02:00:00Z",
    started_at: "2026-12-28T02:00:01Z",
    finished_at: null,
    ...overrides,
  };
}

const scopes: EffectScope[] = [];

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

function createProgress(options?: Parameters<typeof useTaskProgress>[0]) {
  const scope = effectScope();
  scopes.push(scope);
  const progress = scope.run(() => useTaskProgress(options));
  if (!progress) {
    throw new Error("failed to create task progress composable");
  }
  return progress;
}

describe("useTaskProgress", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.mocked(wsApi.createTicket).mockResolvedValue({
      ticket: "ticket-1",
      expires_in: 300,
      websocket_url: "ws://preview/ws/analysis",
    });
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
  });

  afterEach(() => {
    for (const scope of scopes.splice(0)) {
      scope.stop();
    }
    vi.useRealTimers();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
  });

  it("fetches an initial snapshot and completes even when the websocket sends no events", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(
      makeTask({ status: "succeeded", phase: "completed", progress: 1, current_step: "分析完成" }),
    );
    const onCompleted = vi.fn();
    const progress = createProgress({ onCompleted });

    await progress.start(42);

    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);
    expect(worksApi.getAnalysisTask).toHaveBeenCalledWith(42);
    expect(progress.state.status).toBe("completed");
    expect(progress.state.phase).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("allows retrying after a failed snapshot instead of returning early forever", async () => {
    vi.mocked(worksApi.getAnalysisTask)
      .mockResolvedValueOnce(
        makeTask({ status: "failed", phase: "failed", progress: 0.2, error: { message: "模型服务异常" } }),
      )
      .mockResolvedValueOnce(makeTask({ status: "succeeded", phase: "completed", progress: 1 }));
    const onFailed = vi.fn();
    const onCompleted = vi.fn();
    const progress = createProgress({ onFailed, onCompleted });

    await progress.start(42);
    expect(progress.state.status).toBe("failed");
    expect(onFailed).toHaveBeenCalledWith("模型服务异常");

    await progress.retry();

    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(2);
    expect(progress.state.status).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("does not let a slow initial snapshot regress a websocket-completed task", async () => {
    const slowSnapshot = createDeferred<AnalysisTask>();
    vi.mocked(worksApi.getAnalysisTask).mockReturnValue(slowSnapshot.promise);
    const onCompleted = vi.fn();
    const progress = createProgress({ onCompleted });

    const starting = progress.start(42);
    await flushMicrotasks();
    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    ws.onmessage?.({
      data: JSON.stringify({
        type: "completed",
        sequence: 1,
        status: "completed",
        phase: "completed",
        progress: 1,
      }),
    } as MessageEvent);
    expect(progress.state.status).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(onCompleted).toHaveBeenCalledTimes(1);

    slowSnapshot.resolve(
      makeTask({
        status: "running",
        phase: "analyzing",
        progress: 0.2,
        current_step: "慢快照",
      }),
    );
    await starting;
    await flushMicrotasks();

    expect(progress.state.status).toBe("completed");
    expect(progress.state.phase).toBe("completed");
    expect(progress.state.progress).toBe(1);
    expect(progress.state.currentStep).toBe("分析完成");
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("ignores a stale task snapshot after switching to a newer taskId", async () => {
    const slow301 = createDeferred<AnalysisTask>();
    vi.mocked(worksApi.getAnalysisTask).mockImplementation((taskId: number) => {
      if (taskId === 301) {
        return slow301.promise;
      }
      return Promise.resolve(
        makeTask({
          task_id: taskId,
          status: "running",
          phase: "analyzing",
          progress: 0.88,
          current_step: "NEW_TASK_302_STEP",
        }),
      );
    });
    const progress = createProgress();

    const start301 = progress.start(301);
    await flushMicrotasks();
    await progress.start(302);
    expect(progress.state.progress).toBe(0.88);
    expect(progress.state.currentStep).toBe("NEW_TASK_302_STEP");

    slow301.resolve(
      makeTask({
        task_id: 301,
        status: "running",
        phase: "analyzing",
        progress: 0.11,
        current_step: "OLD_TASK_301_STEP",
      }),
    );
    await start301;
    await flushMicrotasks();

    expect(progress.state.progress).toBe(0.88);
    expect(progress.state.currentStep).toBe("NEW_TASK_302_STEP");
    expect(progress.state.errorMessage).toBe("");
  });

  it("falls back to polling on ticket failure without sending duplicate initial snapshots", async () => {
    vi.useFakeTimers();
    vi.mocked(wsApi.createTicket).mockRejectedValue(new Error("ticket unavailable"));
    const progress = createProgress({ pollIntervalMs: 2000 });

    const starting = progress.start(42);
    await vi.advanceTimersByTimeAsync(0);
    await starting;

    expect(progress.state.transport).toBe("polling");
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(2000);
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(2);
  });

  it("times out a pending websocket ticket after 5 seconds and starts polling fallback", async () => {
    vi.useFakeTimers();
    vi.mocked(wsApi.createTicket).mockImplementation(() => new Promise(() => {}));
    const progress = createProgress({ pollIntervalMs: 2000 });

    const starting = progress.start(42);
    await vi.advanceTimersByTimeAsync(0);
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(5000);
    await starting;
    expect(progress.state.transport).toBe("polling");
    expect(progress.state.degradedReason).toContain("实时连接不可用");
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(2000);
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(2);
  });
});
