export type TaskProgressTransport = "idle" | "websocket" | "polling";

export interface TaskProgressState {
  status: string;
  phase: string;
  progress: number;
  currentStep: string;
  streamText: string;
  lastSequence: number;
  lastEventId: string;
  transport: TaskProgressTransport;
  connected: boolean;
  degradedReason: string;
  errorMessage: string;
}

export interface WsTaskEvent {
  v?: number;
  type: string;
  event_id?: string;
  sequence?: number;
  status?: string;
  phase?: string;
  current_step?: string;
  progress?: number;
  content_delta?: string | null;
  error?: { code?: string; message?: string } | null;
}

export function createInitialTaskState(): TaskProgressState {
  return {
    status: "",
    phase: "",
    progress: 0,
    currentStep: "",
    streamText: "",
    lastSequence: 0,
    lastEventId: "",
    transport: "idle",
    connected: false,
    degradedReason: "",
    errorMessage: "",
  };
}

/**
 * 处理一条 WebSocket 事件：按 event_id / sequence 去重，按 sequence 追加增量文本，
 * 不把整段历史误作增量重复拼接。
 */
export function applyTaskEvent(state: TaskProgressState, event: WsTaskEvent): TaskProgressState {
  if (event.type === "heartbeat") {
    return state;
  }
  if (event.event_id && event.event_id === state.lastEventId) {
    return state;
  }
  if (typeof event.sequence === "number" && event.sequence <= state.lastSequence) {
    return state;
  }

  const next: TaskProgressState = {
    ...state,
    lastEventId: event.event_id ?? state.lastEventId,
    lastSequence: typeof event.sequence === "number" ? event.sequence : state.lastSequence,
  };

  if (event.type === "progress") {
    next.status = event.status ?? state.status;
    next.phase = event.phase ?? state.phase;
    if (typeof event.progress === "number") {
      next.progress = event.progress;
    }
    if (event.current_step) {
      next.currentStep = event.current_step;
    }
    if (event.content_delta) {
      next.streamText = state.streamText + event.content_delta;
    }
  } else if (event.type === "completed") {
    next.status = "completed";
    next.phase = "completed";
    next.progress = 1;
    next.currentStep = "分析完成";
  } else if (event.type === "error") {
    next.status = "failed";
    next.phase = "failed";
    next.errorMessage = event.error?.message ?? "分析任务失败，请稍后重试。";
  } else if (event.type === "confirm_required") {
    const phase = event.phase ?? "waiting_craft_confirmation";
    next.phase = phase;
    next.status = event.status ?? "active";
    if (phase === "reviewing") {
      next.currentStep = "请审阅生成的文案草稿并确认";
    } else if (phase === "confirming") {
      next.currentStep = "等待确认";
    } else {
      next.currentStep = "等待确认工艺类型";
    }
  }

  return next;
}

export function hasSequenceGap(previousSequence: number, nextSequence: number | undefined): boolean {
  if (typeof nextSequence !== "number" || previousSequence <= 0) {
    return false;
  }
  return nextSequence > previousSequence + 1;
}

export function isTerminalTaskStatus(status: string | null | undefined): boolean {
  return status === "succeeded" || status === "failed" || status === "completed";
}

export interface TaskSnapshotLike {
  status: string;
  phase: string;
  progress: number;
  current_step: string | null;
  error: { code?: string; message?: string } | null;
}

/** 轮询补偿时用 REST 快照恢复进度；保留已累积的流式文本（快照不重复返回历史增量）。 */
export function mergeTaskSnapshot(state: TaskProgressState, snapshot: TaskSnapshotLike): TaskProgressState {
  return {
    ...state,
    status: snapshot.status,
    phase: snapshot.phase,
    progress: typeof snapshot.progress === "number" ? snapshot.progress : state.progress,
    currentStep: snapshot.current_step ?? state.currentStep,
    errorMessage: snapshot.status === "failed" ? (snapshot.error?.message ?? "分析任务失败，请稍后重试。") : "",
  };
}

export function getReconnectDelay(attempt: number): number {
  const clamped = Math.min(Math.max(attempt, 0), 5);
  return Math.min(30000, 1000 * 2 ** clamped);
}
