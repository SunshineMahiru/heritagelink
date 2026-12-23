import { onScopeDispose, reactive } from "vue";

import { agentApi } from "../api/agent";
import { buildTicketWebSocketUrl, wsApi } from "../api/ws";
import {
  applyTaskEvent,
  createInitialTaskState,
  getReconnectDelay,
  hasSequenceGap,
  mergeTaskSnapshot,
  type TaskProgressState,
  type WsTaskEvent,
} from "../utils/taskEvents";

export interface UseAgentSessionProgressOptions {
  onCompleted?: () => void;
  onFailed?: (message: string) => void;
  pollIntervalMs?: number;
  maxPollFailures?: number;
}

/**
 * 智能体会话（如文案生成）进度：先申请一次性票据连接 /ws/agent/{session_id}，
 * 断线按指数退避重连，多次失败后切换 GET /agent/sessions/{session_id} 轮询补偿。
 */
export function useAgentSessionProgress(options: UseAgentSessionProgressOptions = {}) {
  const state = reactive<TaskProgressState>(createInitialTaskState());
  let socket: WebSocket | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let currentSessionId: number | null = null;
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
      state.currentStep = "生成完成";
      state.connected = false;
      options.onCompleted?.();
    } else {
      state.status = "failed";
      state.phase = "failed";
      state.errorMessage = message || state.errorMessage || "智能体会话失败，请稍后重试。";
      state.connected = false;
      options.onFailed?.(state.errorMessage);
    }
  }

  async function pollOnce(): Promise<void> {
    if (currentSessionId === null || stopped || finished) {
      return;
    }
    try {
      const session = await agentApi.getSession(currentSessionId);
      pollFailures = 0;
      Object.assign(
        state,
        mergeTaskSnapshot(state, {
          status: session.status,
          phase: session.phase,
          progress: session.progress,
          current_step: session.current_step,
          error: null,
        }),
      );
      if (session.status === "completed") {
        finish("succeeded");
      } else if (session.status === "failed") {
        finish("failed", "智能体会话执行失败，请稍后重试。");
      }
    } catch (error) {
      pollFailures += 1;
      if (pollFailures >= maxPollFailures) {
        finish("failed", error instanceof Error ? error.message : "无法获取会话进度，请稍后重试。");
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

  async function connectWebSocket(sessionId: number): Promise<void> {
    if (stopped || finished) {
      return;
    }
    try {
      const ticket = await wsApi.createTicket({ channel_type: "agent_session", resource_id: sessionId });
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
            void connectWebSocket(sessionId);
          }, delay);
        } else {
          startPolling("WebSocket 断线，已切换为按 session_id 轮询补偿");
        }
      };
      ws.onerror = () => {
        ws.close();
      };
    } catch {
      startPolling("实时连接不可用，已切换为按 session_id 轮询补偿");
    }
  }

  async function start(sessionId: number): Promise<void> {
    stop();
    Object.assign(state, createInitialTaskState());
    currentSessionId = sessionId;
    stopped = false;
    finished = false;
    reconnectAttempt = 0;
    pollFailures = 0;
    await connectWebSocket(sessionId);
  }

  function stop(): void {
    stopped = true;
    clearTimers();
    closeSocket();
  }

  onScopeDispose(stop);

  return { state, start, stop, pollOnce };
}
