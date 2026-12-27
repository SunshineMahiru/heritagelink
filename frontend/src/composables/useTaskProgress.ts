import { onScopeDispose, reactive } from "vue";

import { worksApi } from "../api/works";
import { buildTicketWebSocketUrl, wsApi } from "../api/ws";
import {
  applyTaskEvent,
  createInitialTaskState,
  getReconnectDelay,
  hasSequenceGap,
  isTerminalTaskStatus,
  mergeTaskSnapshot,
  type TaskProgressState,
  type WsTaskEvent,
} from "../utils/taskEvents";

export interface UseTaskProgressOptions {
  onCompleted?: () => void;
  onFailed?: (message: string) => void;
  pollIntervalMs?: number;
  maxPollFailures?: number;
}

export function useTaskProgress(options: UseTaskProgressOptions = {}) {
  const state = reactive<TaskProgressState>(createInitialTaskState());
  let socket: WebSocket | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let currentTaskId: number | null = null;
  let stopped = true;
  let reconnectAttempt = 0;
  let pollFailures = 0;
  let finished = false;

  const pollIntervalMs = options.pollIntervalMs ?? 2000;
  const maxPollFailures = options.maxPollFailures ?? 3;

  function clearTimers(): void {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function closeSocket(): void {
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      try {
        socket.close();
      } catch {
        // 忽略关闭异常
      }
      socket = null;
    }
  }

  function finish(status: "succeeded" | "failed", message = ""): void {
    if (finished) {
      return;
    }
    finished = true;
    clearTimers();
    closeSocket();
    if (status === "succeeded") {
      state.status = "completed";
      state.phase = "completed";
      state.progress = 1;
      state.currentStep = "分析完成";
      state.connected = false;
      options.onCompleted?.();
    } else {
      state.status = "failed";
      state.phase = "failed";
      state.errorMessage = message || state.errorMessage || "分析任务失败，请稍后重试。";
      state.connected = false;
      options.onFailed?.(state.errorMessage);
    }
  }

  async function pollOnce(): Promise<void> {
    if (currentTaskId === null || stopped || finished) {
      return;
    }
    try {
      const snapshot = await worksApi.getAnalysisTask(currentTaskId);
      pollFailures = 0;
      Object.assign(state, mergeTaskSnapshot(state, snapshot));
      if (snapshot.status === "succeeded") {
        finish("succeeded");
      } else if (snapshot.status === "failed") {
        finish("failed", snapshot.error?.message);
      }
    } catch (error) {
      pollFailures += 1;
      if (pollFailures >= maxPollFailures) {
        finish("failed", error instanceof Error ? error.message : "无法获取任务进度，请稍后重试。");
      }
    }
  }

  function startPolling(reason: string): void {
    if (stopped || finished) {
      return;
    }
    state.transport = "polling";
    state.connected = false;
    state.degradedReason = reason;
    if (pollTimer !== null) {
      return;
    }
    void pollOnce();
    pollTimer = setInterval(() => {
      void pollOnce();
    }, pollIntervalMs);
  }

  async function connectWebSocket(taskId: number): Promise<void> {
    if (stopped || finished) {
      return;
    }
    try {
      const ticket = await wsApi.createTicket({ channel_type: "analysis_task", resource_id: taskId });
      if (stopped || finished) {
        return;
      }
      const url = buildTicketWebSocketUrl(ticket.websocket_url, ticket.ticket, state.lastSequence);
      const ws = new WebSocket(url);
      socket = ws;
      state.transport = "websocket";

      ws.onopen = () => {
        state.connected = true;
        state.degradedReason = "";
        reconnectAttempt = 0;
      };
      ws.onmessage = (messageEvent: MessageEvent) => {
        let event: WsTaskEvent;
        try {
          event = JSON.parse(String(messageEvent.data)) as WsTaskEvent;
        } catch {
          return;
        }
        if (typeof event.sequence === "number" && hasSequenceGap(state.lastSequence, event.sequence)) {
          void pollOnce();
        }
        Object.assign(state, applyTaskEvent(state, event));
        if (event.type === "completed") {
          finish("succeeded");
        } else if (event.type === "error") {
          finish("failed", event.error?.message);
        }
      };
      ws.onclose = () => {
        if (stopped || finished) {
          return;
        }
        state.connected = false;
        reconnectAttempt += 1;
        if (reconnectAttempt <= 2) {
          const delay = getReconnectDelay(reconnectAttempt - 1);
          reconnectTimer = setTimeout(() => {
            void connectWebSocket(taskId);
          }, delay);
        } else {
          startPolling("WebSocket 断线，已切换为按 task_id 轮询补偿");
        }
      };
      ws.onerror = () => {
        ws.close();
      };
    } catch {
      startPolling("实时连接不可用，已切换为按 task_id 轮询补偿");
    }
  }

  async function start(taskId: number): Promise<void> {
    stop();
    Object.assign(state, createInitialTaskState());
    currentTaskId = taskId;
    stopped = false;
    finished = false;
    reconnectAttempt = 0;
    pollFailures = 0;
    const initialPoll = pollOnce();
    await connectWebSocket(taskId);
    await initialPoll;
  }

  async function retry(): Promise<void> {
    if (currentTaskId === null) {
      return;
    }
    await start(currentTaskId);
  }

  function stop(): void {
    stopped = true;
    clearTimers();
    closeSocket();
  }

  onScopeDispose(stop);

  return {
    state,
    start,
    retry,
    stop,
    pollOnce,
  };
}

export function isTaskFinished(state: TaskProgressState): boolean {
  return isTerminalTaskStatus(state.status) || state.status === "completed";
}
