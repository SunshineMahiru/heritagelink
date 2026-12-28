import { computed, onScopeDispose, ref } from "vue";
import { ElMessage } from "element-plus";

import { agentApi } from "../api/agent";
import { generateIdempotencyKey } from "../api/http";
import { buildTicketWebSocketUrl, wsApi } from "../api/ws";
import type { AgentMessage, AgentSession, AgentToolCall } from "../api/types";
import { getChatInputPlaceholder, getChatSendStrategy } from "../utils/chat";
import { isApiError, toUserMessage } from "../utils/error";
import { getReconnectDelay, hasSequenceGap } from "../utils/taskEvents";

export type ChatErrorKind = "budget" | "quota" | "idempotency" | "conflict" | "timeout" | "network" | "http";

export interface ChatErrorNotice {
  kind: ChatErrorKind;
  message: string;
}

export interface RetryableChatRequest {
  scope: "create" | "message";
  sessionId: number | null;
  message: string;
  idempotencyKey: string;
}

export interface WsChatEvent {
  type: string;
  event_id?: string;
  sequence?: number;
  status?: string;
  phase?: string;
  current_step?: string;
  progress?: number;
  content_delta?: string | null;
  error?: { code?: number | string; message?: string } | null;
  total_tokens?: number;
  total_latency?: number;
}

export interface UseChatSessionOptions {
  pollIntervalMs?: number;
  postTimeoutMs?: number;
  getTimeoutMs?: number;
  replyTimeoutMs?: number;
  maxReconnectAttempts?: number;
}

class RequestTimeoutError extends Error {
  constructor() {
    super("请求超时");
    this.name = "RequestTimeoutError";
  }
}

const WS_TICKET_TIMEOUT_MS = 5000;

function createTicketWithTimeout<T>(requestPromise: Promise<T>, timeoutMs: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  const timeoutPromise = new Promise<T>((_, reject) => {
    timer = setTimeout(() => reject(new Error("获取实时连接票据超时")), timeoutMs);
  });
  return Promise.race([requestPromise, timeoutPromise]).finally(() => {
    if (timer !== null) {
      clearTimeout(timer);
    }
  });
}

function sortMessages(list: AgentMessage[]): AgentMessage[] {
  const byId = new Map<number, AgentMessage>();
  for (const item of list) {
    byId.set(item.message_id, item);
  }
  return [...byId.values()].sort((a, b) => {
    if (a.sequence !== b.sequence) {
      return a.sequence - b.sequence;
    }
    return a.message_id - b.message_id;
  });
}

function isHighCostConcurrencyLimit(error: unknown): boolean {
  if (!isApiError(error) || error.code !== 40903) {
    return false;
  }
  const message = error.message ?? "";
  return message.includes("高成本任务") || (message.includes("并发") && message.includes("上限"));
}

export function useChatSession(options: UseChatSessionOptions = {}) {
  const pollIntervalMs = options.pollIntervalMs ?? 2000;
  const postTimeoutMs = options.postTimeoutMs ?? 20000;
  const getTimeoutMs = options.getTimeoutMs ?? 15000;
  const replyTimeoutMs = options.replyTimeoutMs ?? 90000;
  const maxReconnectAttempts = options.maxReconnectAttempts ?? 2;
  const sessionsPageSize = 20;

  const sessions = ref<AgentSession[]>([]);
  const sessionsTotal = ref(0);
  const sessionsPage = ref(1);
  const sessionsLoading = ref(false);
  const sessionsError = ref("");
  const currentSession = ref<AgentSession | null>(null);
  const messages = ref<AgentMessage[]>([]);
  const toolCalls = ref<AgentToolCall[]>([]);
  const detailLoading = ref(false);
  const detailError = ref("");
  const draft = ref("");
  const sending = ref(false);
  const awaitingReply = ref(false);
  const replyTimedOut = ref(false);
  const transport = ref<"idle" | "websocket" | "polling">("idle");
  const wsConnected = ref(false);
  const transportHint = ref("");
  const infoNotice = ref("");
  const errorNotice = ref<ChatErrorNotice | null>(null);
  const retryableRequest = ref<RetryableChatRequest | null>(null);

  const inputLocked = computed(() => sending.value || awaitingReply.value);
  const isSelectedRunning = computed(
    () => currentSession.value !== null && currentSession.value.status === "active" && awaitingReply.value,
  );
  const canSubmit = computed(() => {
    if (sending.value || awaitingReply.value) {
      return false;
    }
    const length = draft.value.trim().length;
    return length > 0 && length <= 4000;
  });
  const inputPlaceholder = computed(() => getChatInputPlaceholder(currentSession.value, awaitingReply.value));
  const retryPendingPreview = computed(() => {
    const message = retryableRequest.value?.message;
    if (!message) {
      return null;
    }
    const trimmed = message.trim();
    if (!trimmed) {
      return null;
    }
    return trimmed.length > 30 ? `${trimmed.slice(0, 30)}…` : trimmed;
  });

  let actionSeq = 0;
  let sessionsRequestSeq = 0;
  let watchGeneration = 0;
  let isDisposed = false;
  let watchFinished = false;
  let reconnectAttempt = 0;
  let pollFailures = 0;
  let refreshInFlight = false;
  let refreshAgain = false;
  let toolRefreshInFlight = false;
  let toolRefreshAgain = false;

  let socket: WebSocket | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let fallbackTimer: ReturnType<typeof setInterval> | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let refreshDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let toolDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let replyTimeoutTimer: ReturnType<typeof setTimeout> | null = null;
  const delayedTokenTimers = new Set<ReturnType<typeof setTimeout>>();
  const controllers = new Set<AbortController>();
  const lastSequenceBySession = new Map<number, number>();
  const lastEventIdBySession = new Map<number, string>();

  function setInfo(message: string): void {
    infoNotice.value = message;
    errorNotice.value = null;
  }

  function setError(notice: ChatErrorNotice | null): void {
    errorNotice.value = notice;
    infoNotice.value = "";
  }

  function getLastSequence(sessionId: number): number {
    return lastSequenceBySession.get(sessionId) ?? 0;
  }

  function setLastSequence(sessionId: number, sequence: number): void {
    lastSequenceBySession.set(sessionId, sequence);
  }

  async function callWithTimeout<T>(invoke: (signal: AbortSignal) => Promise<T>, timeoutMs: number): Promise<T> {
    const controller = new AbortController();
    controllers.add(controller);
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    try {
      return await invoke(controller.signal);
    } catch (error) {
      if (timedOut) {
        throw new RequestTimeoutError();
      }
      throw error;
    } finally {
      clearTimeout(timer);
      controllers.delete(controller);
    }
  }

  function abortControllers(): void {
    for (const controller of controllers) {
      try {
        controller.abort();
      } catch {
        // ignore abort errors
      }
    }
    controllers.clear();
  }

  function clearReplyTimeout(): void {
    if (replyTimeoutTimer !== null) {
      clearTimeout(replyTimeoutTimer);
      replyTimeoutTimer = null;
    }
  }

  function clearDelayedTokenTimers(): void {
    for (const timer of delayedTokenTimers) {
      clearTimeout(timer);
    }
    delayedTokenTimers.clear();
  }

  function closeSocket(): void {
    if (!socket) {
      return;
    }
    const ws = socket;
    socket = null;
    ws.onopen = null;
    ws.onmessage = null;
    ws.onclose = null;
    ws.onerror = null;
    try {
      ws.close();
    } catch {
      // ignore close errors
    }
  }

  function clearWatchTimers(): void {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (fallbackTimer !== null) {
      clearInterval(fallbackTimer);
      fallbackTimer = null;
    }
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (refreshDebounceTimer !== null) {
      clearTimeout(refreshDebounceTimer);
      refreshDebounceTimer = null;
    }
    if (toolDebounceTimer !== null) {
      clearTimeout(toolDebounceTimer);
      toolDebounceTimer = null;
    }
    refreshInFlight = false;
    refreshAgain = false;
    toolRefreshInFlight = false;
    toolRefreshAgain = false;
  }

  function clearWatchResources(): void {
    clearWatchTimers();
    closeSocket();
    clearDelayedTokenTimers();
  }

  function disposeWatchForFinish(): void {
    clearWatchResources();
    wsConnected.value = false;
    transport.value = "idle";
  }

  async function fetchAllMessagesTimed(sessionId: number): Promise<AgentMessage[]> {
    const collected: AgentMessage[] = [];
    for (let page = 1; page <= 10; page += 1) {
      const result = await callWithTimeout(
        (signal) => agentApi.listMessages(sessionId, { page, page_size: 200, after_sequence: 0 }, signal),
        getTimeoutMs,
      );
      const items = result.items ?? [];
      collected.push(...items);
      if (items.length === 0) {
        break;
      }
      if (typeof result.total === "number" && collected.length >= result.total) {
        break;
      }
      if (typeof result.total !== "number" && items.length < 200) {
        break;
      }
    }
    return sortMessages(collected);
  }

  async function fetchToolCallsTimed(sessionId: number): Promise<AgentToolCall[]> {
    const result = await callWithTimeout(
      (signal) => agentApi.listToolCalls(sessionId, { page: 1, page_size: 50 }, signal),
      getTimeoutMs,
    );
    return result.items ?? [];
  }

  function classifySendError(error: unknown): { kind: ChatErrorKind; message: string; retryable: boolean } {
    if (error instanceof RequestTimeoutError) {
      return {
        kind: "timeout",
        message: "请求超时或网络尚未确认，服务端可能已受理；请勿连续点击发送，可点击“重试上次提问”或刷新对话列表确认",
        retryable: true,
      };
    }
    if (isApiError(error)) {
      if (error.code === 42901) {
        return {
          kind: "quota",
          message:
            error.retryAfter != null
              ? `${error.message}（约 ${error.retryAfter} 秒后重试）`
              : error.message || "当前请求次数已达上限，请稍后再试",
          retryable: false,
        };
      }
      if (error.code === 40901) {
        return {
          kind: "idempotency",
          message: `本次请求重复或已受理，请勿重复提交；如页面状态未更新，可刷新对话列表确认。（${error.message}）`,
          retryable: false,
        };
      }
      if (error.code === 40903 && isHighCostConcurrencyLimit(error)) {
        return {
          kind: "quota",
          message:
            "当前账号还有多个未完成的挂起任务占用并发额度，本次输入已为您保留草稿；可先结束或完成其他任务后再试，页面不会自动重发。",
          retryable: false,
        };
      }
      if (error.code === 40903) {
        return {
          kind: "conflict",
          message: error.message || "对话状态已更新，请刷新后再试",
          retryable: false,
        };
      }
      return { kind: "http", message: toUserMessage(error), retryable: false };
    }
    return {
      kind: "network",
      message: "网络请求失败或连接中断，服务端可能未收到；请检查网络后可点击“重试上次提问”或刷新对话列表确认",
      retryable: true,
    };
  }

  function setSendError(error: unknown, requestInfo: RetryableChatRequest): void {
    const classified = classifySendError(error);
    retryableRequest.value = classified.retryable ? requestInfo : null;
    setError({ kind: classified.kind, message: classified.message });
  }

  async function loadSessions(page?: number): Promise<void> {
    if (isDisposed) {
      return;
    }
    const targetPage = typeof page === "number" && page > 0 ? page : sessionsPage.value || 1;
    const seq = ++sessionsRequestSeq;
    sessionsLoading.value = true;
    sessionsError.value = "";
    try {
      const result = await callWithTimeout(
        (signal) =>
          agentApi.listSessions({ session_type: "chat", page: targetPage, page_size: sessionsPageSize }, signal),
        getTimeoutMs,
      );
      if (seq !== sessionsRequestSeq || isDisposed) {
        return;
      }
      sessions.value = result.items ?? [];
      sessionsTotal.value = result.total ?? sessions.value.length;
      sessionsPage.value = targetPage;
    } catch (error) {
      if (seq !== sessionsRequestSeq || isDisposed) {
        return;
      }
      sessionsError.value = toUserMessage(error);
    } finally {
      if (seq === sessionsRequestSeq) {
        sessionsLoading.value = false;
      }
    }
  }

  function scheduleDelayedTokenRefresh(sessionId: number, generation: number): void {
    const timer = setTimeout(() => {
      delayedTokenTimers.delete(timer);
      if (isDisposed || generation !== watchGeneration || awaitingReply.value || sending.value) {
        return;
      }
      if (currentSession.value?.session_id !== sessionId) {
        return;
      }
      void (async () => {
        try {
          const session = await callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs);
          if (
            isDisposed ||
            generation !== watchGeneration ||
            awaitingReply.value ||
            sending.value ||
            currentSession.value?.session_id !== sessionId
          ) {
            return;
          }
          currentSession.value = session;
        } catch {
          // ignore delayed token refresh failure
        }
      })();
    }, 500);
    delayedTokenTimers.add(timer);
  }

  function finalizeFailureFromSession(
    sessionId: number,
    generation: number,
    session: AgentSession,
    nextMessages: AgentMessage[],
    nextTools: AgentToolCall[],
    notice?: ChatErrorNotice,
  ): void {
    if (isDisposed || generation !== watchGeneration) {
      return;
    }
    watchFinished = true;
    clearReplyTimeout();
    disposeWatchForFinish();
    if (currentSession.value?.session_id === sessionId) {
      currentSession.value = session;
      messages.value = nextMessages;
      toolCalls.value = nextTools;
    }
    awaitingReply.value = false;
    replyTimedOut.value = false;
    if (notice) {
      setError(notice);
    } else {
      const hasBudget = nextMessages.some((m) => m.sender === "system" && m.content.includes("预算熔断"));
      if (hasBudget) {
        setError({ kind: "budget", message: "本轮问答已达预算上限，已暂停生成。" });
      } else {
        setError({ kind: "http", message: "本轮问答未能完成，可重新发送或开启新对话。" });
      }
    }
    void loadSessions(sessionsPage.value);
  }

  async function finalizeSuccess(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    watchFinished = true;
    clearReplyTimeout();
    disposeWatchForFinish();
    try {
      const session = await callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      const nextMessages = await fetchAllMessagesTimed(sessionId);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      const nextTools = await fetchToolCallsTimed(sessionId);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      let latestSession = session;
      try {
        const refreshedSession = await callWithTimeout(
          (signal) => agentApi.getSession(sessionId, signal),
          getTimeoutMs,
        );
        if (isDisposed || generation !== watchGeneration) {
          return;
        }
        latestSession = refreshedSession;
      } catch {
        if (isDisposed || generation !== watchGeneration) {
          return;
        }
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = latestSession;
        messages.value = nextMessages;
        toolCalls.value = nextTools;
      }
      if (latestSession.status === "failed") {
        await finalizeFailureFromSession(sessionId, generation, latestSession, nextMessages, nextTools);
        return;
      }
    } catch {
      // keep current view data when final refresh fails
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
    }
    awaitingReply.value = false;
    replyTimedOut.value = false;
    transportHint.value = "";
    void loadSessions(sessionsPage.value);
    scheduleDelayedTokenRefresh(sessionId, generation);
  }

  async function finalizeFailedByFetch(sessionId: number, generation: number, session: AgentSession): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    watchFinished = true;
    clearReplyTimeout();
    disposeWatchForFinish();
    let nextMessages: AgentMessage[] = messages.value;
    let nextTools: AgentToolCall[] = toolCalls.value;
    try {
      nextMessages = await fetchAllMessagesTimed(sessionId);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      nextTools = await fetchToolCallsTimed(sessionId);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
    } catch {
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
    }
    finalizeFailureFromSession(sessionId, generation, session, nextMessages, nextTools);
  }

  function startReplyTimeout(sessionId: number, generation: number): void {
    clearReplyTimeout();
    replyTimeoutTimer = setTimeout(() => {
      replyTimeoutTimer = null;
      if (isDisposed || generation !== watchGeneration || !awaitingReply.value) {
        return;
      }
      watchGeneration += 1;
      watchFinished = true;
      disposeWatchForFinish();
      transportHint.value = "";
      replyTimedOut.value = true;
    }, replyTimeoutMs);
  }

  async function checkSessionOnce(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    try {
      const session = await callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs);
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = session;
      }
      if (session.status === "completed") {
        await finalizeSuccess(sessionId, generation);
      } else if (session.status === "failed") {
        await finalizeFailedByFetch(sessionId, generation, session);
      }
    } catch {
      // fallback check tolerates transient errors
    }
  }

  function startFallbackTimer(sessionId: number, generation: number): void {
    if (fallbackTimer !== null) {
      clearInterval(fallbackTimer);
    }
    fallbackTimer = setInterval(() => {
      void checkSessionOnce(sessionId, generation);
    }, 5000);
  }

  async function pollTick(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    const [sessionResult, messageResult, toolResult] = await Promise.allSettled([
      callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs),
      callWithTimeout(
        (signal) => agentApi.listMessages(sessionId, { page: 1, page_size: 200, after_sequence: 0 }, signal),
        getTimeoutMs,
      ),
      callWithTimeout((signal) => agentApi.listToolCalls(sessionId, { page: 1, page_size: 50 }, signal), getTimeoutMs),
    ]);
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    if (sessionResult.status === "rejected") {
      pollFailures += 1;
      if (pollFailures >= 3) {
        if (pollTimer !== null) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
        transportHint.value = "网络连接不稳定，自动更新已暂停";
        setError({
          kind: "network",
          message: "网络连接不稳定，自动更新已暂停，请点击“重新获取状态”重试",
        });
      }
      return;
    }
    pollFailures = 0;
    const session = sessionResult.value;
    const nextMessages = messageResult.status === "fulfilled" ? sortMessages(messageResult.value.items ?? []) : null;
    const nextTools = toolResult.status === "fulfilled" ? (toolResult.value.items ?? []) : null;
    if (currentSession.value?.session_id === sessionId) {
      currentSession.value = session;
      if (nextMessages) {
        messages.value = nextMessages;
      }
      if (nextTools) {
        toolCalls.value = nextTools;
      }
    }
    if (session.status === "completed") {
      await finalizeSuccess(sessionId, generation);
    } else if (session.status === "failed") {
      watchFinished = true;
      clearReplyTimeout();
      disposeWatchForFinish();
      finalizeFailureFromSession(
        sessionId,
        generation,
        session,
        nextMessages ?? messages.value,
        nextTools ?? toolCalls.value,
      );
    }
  }

  function startPolling(sessionId: number, generation: number, reason: string): void {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    transport.value = "polling";
    wsConnected.value = false;
    transportHint.value = reason;
    if (fallbackTimer !== null) {
      clearInterval(fallbackTimer);
      fallbackTimer = null;
    }
    if (pollTimer !== null) {
      return;
    }
    pollFailures = 0;
    void pollTick(sessionId, generation);
    pollTimer = setInterval(() => {
      void pollTick(sessionId, generation);
    }, pollIntervalMs);
  }

  function handleSocketClose(sessionId: number, generation: number): void {
    if (isDisposed || generation !== watchGeneration || watchFinished || !awaitingReply.value) {
      return;
    }
    wsConnected.value = false;
    if (reconnectAttempt < maxReconnectAttempts) {
      reconnectAttempt += 1;
      transportHint.value = `实时连接中断，正在重新连接（第 ${reconnectAttempt} 次）…`;
      const delay = getReconnectDelay(reconnectAttempt - 1);
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void connectWebSocket(sessionId, generation);
      }, delay);
    } else {
      startPolling(sessionId, generation, "实时通知暂不可用，已改为定时同步会话状态");
    }
  }

  async function connectWebSocket(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    try {
      const ticket = await createTicketWithTimeout(
        wsApi.createTicket({ channel_type: "agent_session", resource_id: sessionId }),
        WS_TICKET_TIMEOUT_MS,
      );
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      const url = buildTicketWebSocketUrl(ticket.websocket_url, ticket.ticket, getLastSequence(sessionId));
      const ws = new WebSocket(url);
      socket = ws;
      transport.value = "websocket";
      ws.onopen = () => {
        if (isDisposed || generation !== watchGeneration || watchFinished) {
          return;
        }
        transport.value = "websocket";
        wsConnected.value = true;
        transportHint.value = "";
        reconnectAttempt = 0;
      };
      ws.onmessage = (messageEvent: MessageEvent) => {
        if (isDisposed || generation !== watchGeneration || watchFinished) {
          return;
        }
        handleSocketMessage(sessionId, generation, messageEvent);
      };
      ws.onclose = () => {
        if (socket === ws) {
          socket = null;
        }
        handleSocketClose(sessionId, generation);
      };
      ws.onerror = () => {
        try {
          ws.close();
        } catch {
          // ignore close errors
        }
      };
    } catch {
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      startPolling(sessionId, generation, "实时通知暂不可用，已改为定时同步会话状态");
    }
  }

  function scheduleRefresh(sessionId: number, generation: number, delay = 500): void {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    if (refreshDebounceTimer !== null) {
      return;
    }
    refreshDebounceTimer = setTimeout(() => {
      refreshDebounceTimer = null;
      void runRefresh(sessionId, generation);
    }, delay);
  }

  async function runRefresh(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    if (refreshInFlight) {
      refreshAgain = true;
      return;
    }
    refreshInFlight = true;
    try {
      const [session, messagePage] = await Promise.all([
        callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs),
        callWithTimeout(
          (signal) => agentApi.listMessages(sessionId, { page: 1, page_size: 200, after_sequence: 0 }, signal),
          getTimeoutMs,
        ),
      ]);
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = session;
        messages.value = sortMessages(messagePage.items ?? []);
      }
      if (session.status === "completed") {
        await finalizeSuccess(sessionId, generation);
      } else if (session.status === "failed") {
        await finalizeFailedByFetch(sessionId, generation, session);
      }
    } catch {
      // ignore refresh errors; fallback/polling will compensate
    } finally {
      refreshInFlight = false;
      if (refreshAgain) {
        refreshAgain = false;
        void runRefresh(sessionId, generation);
      }
    }
  }

  function scheduleToolRefresh(sessionId: number, generation: number): void {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    if (toolDebounceTimer !== null) {
      return;
    }
    toolDebounceTimer = setTimeout(() => {
      toolDebounceTimer = null;
      void runToolRefresh(sessionId, generation);
    }, 200);
  }

  async function runToolRefresh(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    if (toolRefreshInFlight) {
      toolRefreshAgain = true;
      return;
    }
    toolRefreshInFlight = true;
    try {
      const [session, toolPage] = await Promise.all([
        callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs),
        callWithTimeout(
          (signal) => agentApi.listToolCalls(sessionId, { page: 1, page_size: 50 }, signal),
          getTimeoutMs,
        ),
      ]);
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = session;
        toolCalls.value = toolPage.items ?? [];
      }
      if (session.status === "completed") {
        await finalizeSuccess(sessionId, generation);
      } else if (session.status === "failed") {
        await finalizeFailedByFetch(sessionId, generation, session);
      }
    } catch {
      // ignore tool refresh errors
    } finally {
      toolRefreshInFlight = false;
      if (toolRefreshAgain) {
        toolRefreshAgain = false;
        void runToolRefresh(sessionId, generation);
      }
    }
  }

  async function handleCompletedEvent(sessionId: number, generation: number): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    try {
      const session = await callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs);
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = session;
      }
      if (session.status === "completed") {
        await finalizeSuccess(sessionId, generation);
      } else if (session.status === "failed") {
        await finalizeFailedByFetch(sessionId, generation, session);
      }
      // 仍为 active：忽略本次 completed 信号，继续监听（通常是旧轮次重放或新一轮已紧接发出）
    } catch {
      // ignore transient getSession errors; fallback tick will retry
    }
  }

  async function handleErrorEvent(sessionId: number, generation: number, event: WsChatEvent): Promise<void> {
    if (isDisposed || generation !== watchGeneration || watchFinished) {
      return;
    }
    try {
      const session = await callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs);
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      let nextMessages: AgentMessage[] | null = null;
      let nextTools: AgentToolCall[] | null = null;
      try {
        const [messagePage, toolPage] = await Promise.all([
          callWithTimeout(
            (signal) => agentApi.listMessages(sessionId, { page: 1, page_size: 200, after_sequence: 0 }, signal),
            getTimeoutMs,
          ),
          callWithTimeout(
            (signal) => agentApi.listToolCalls(sessionId, { page: 1, page_size: 50 }, signal),
            getTimeoutMs,
          ),
        ]);
        nextMessages = sortMessages(messagePage.items ?? []);
        nextTools = toolPage.items ?? [];
      } catch {
        nextMessages = null;
        nextTools = null;
      }
      if (isDisposed || generation !== watchGeneration || watchFinished) {
        return;
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = session;
        if (nextMessages) {
          messages.value = nextMessages;
        }
        if (nextTools) {
          toolCalls.value = nextTools;
        }
      }
      const errorCode = Number(event.error?.code);
      const errorMessage = event.error?.message;
      if (session.status === "active") {
        if (errorCode === 42901) {
          setError({ kind: "budget", message: errorMessage || "本轮问答已达预算上限，已暂停生成。" });
        } else {
          setError({ kind: "http", message: errorMessage || "本轮问答未能完成，可重新发送或开启新对话。" });
        }
        return;
      }
      if (session.status === "failed") {
        const notice: ChatErrorNotice =
          errorCode === 42901
            ? { kind: "budget", message: errorMessage || "本轮问答已达预算上限，已暂停生成。" }
            : { kind: "http", message: errorMessage || "本轮问答未能完成，可重新发送或开启新对话。" };
        finalizeFailureFromSession(
          sessionId,
          generation,
          session,
          nextMessages ?? messages.value,
          nextTools ?? toolCalls.value,
          notice,
        );
      }
    } catch {
      // ignore transient getSession errors while handling error event
    }
  }

  function handleSocketMessage(sessionId: number, generation: number, messageEvent: MessageEvent): void {
    let event: WsChatEvent;
    try {
      event = JSON.parse(String(messageEvent.data)) as WsChatEvent;
    } catch {
      return;
    }
    if (!event || typeof event.type !== "string" || event.type === "heartbeat") {
      return;
    }
    const previousSequence = getLastSequence(sessionId);
    if (typeof event.sequence === "number") {
      if (event.sequence <= previousSequence) {
        return;
      }
      setLastSequence(sessionId, event.sequence);
      if (event.event_id) {
        lastEventIdBySession.set(sessionId, event.event_id);
      }
      if (hasSequenceGap(previousSequence, event.sequence)) {
        scheduleRefresh(sessionId, generation, 500);
      }
    } else if (event.event_id && event.event_id === lastEventIdBySession.get(sessionId)) {
      return;
    } else if (event.event_id) {
      lastEventIdBySession.set(sessionId, event.event_id);
    }
    if (event.type === "progress") {
      scheduleRefresh(sessionId, generation, 500);
    } else if (event.type === "tool_call") {
      scheduleToolRefresh(sessionId, generation);
    } else if (event.type === "completed") {
      void handleCompletedEvent(sessionId, generation);
    } else if (event.type === "error") {
      void handleErrorEvent(sessionId, generation, event);
    }
  }

  async function watchSessionUntilSettled(sessionId: number): Promise<void> {
    if (isDisposed) {
      return;
    }
    clearWatchResources();
    clearReplyTimeout();
    watchFinished = false;
    reconnectAttempt = 0;
    pollFailures = 0;
    const generation = ++watchGeneration;
    startReplyTimeout(sessionId, generation);
    startFallbackTimer(sessionId, generation);
    await connectWebSocket(sessionId, generation);
  }

  async function acceptCreatedSession(created: AgentSession, text: string, myActionId: number): Promise<void> {
    currentSession.value = created;
    messages.value = [];
    toolCalls.value = [];
    try {
      const [nextMessages, nextTools] = await Promise.all([
        fetchAllMessagesTimed(created.session_id),
        fetchToolCallsTimed(created.session_id),
      ]);
      if (isDisposed || actionSeq !== myActionId) {
        return;
      }
      messages.value = nextMessages;
      toolCalls.value = nextTools;
    } catch {
      if (isDisposed || actionSeq !== myActionId) {
        return;
      }
    }
    if (isDisposed || actionSeq !== myActionId) {
      return;
    }
    if (draft.value.trim() === text) {
      draft.value = "";
    }
    void loadSessions(1);
    awaitingReply.value = true;
    sending.value = false;
    replyTimedOut.value = false;
    void watchSessionUntilSettled(created.session_id);
  }

  async function acceptSentMessage(
    sessionId: number,
    session: AgentSession,
    text: string,
    myActionId: number,
  ): Promise<void> {
    currentSession.value = session;
    try {
      const [nextMessages, nextTools] = await Promise.all([
        fetchAllMessagesTimed(sessionId),
        fetchToolCallsTimed(sessionId),
      ]);
      if (isDisposed || actionSeq !== myActionId) {
        return;
      }
      messages.value = nextMessages;
      toolCalls.value = nextTools;
    } catch {
      if (isDisposed || actionSeq !== myActionId) {
        return;
      }
    }
    if (isDisposed || actionSeq !== myActionId) {
      return;
    }
    if (draft.value.trim() === text) {
      draft.value = "";
    }
    void loadSessions(1);
    awaitingReply.value = true;
    sending.value = false;
    replyTimedOut.value = false;
    void watchSessionUntilSettled(sessionId);
  }

  async function submitDraft(): Promise<void> {
    if (!canSubmit.value) {
      return;
    }
    const text = draft.value.trim();
    if (text.length < 1 || text.length > 4000) {
      ElMessage.warning("问题长度需在 1～4000 字之间");
      return;
    }
    sending.value = true;
    setInfo("");
    setError(null);
    retryableRequest.value = null;
    replyTimedOut.value = false;
    const myActionId = ++actionSeq;
    const isStale = () => isDisposed || actionSeq !== myActionId;
    const session = currentSession.value;
    const strategy = getChatSendStrategy(session);
    try {
      if (strategy === "send" && session) {
        const key = generateIdempotencyKey("agent-chat");
        try {
          const response = await callWithTimeout(
            (signal) => agentApi.sendMessage(session.session_id, { message: text }, { idempotencyKey: key, signal }),
            postTimeoutMs,
          );
          if (isStale()) {
            return;
          }
          await acceptSentMessage(session.session_id, response.session, text, myActionId);
        } catch (error) {
          if (isStale()) {
            return;
          }
          if (isApiError(error) && error.code === 40903 && !isHighCostConcurrencyLimit(error)) {
            setInfo("已为您另启新对话继续追问，原对话记录已保留");
            const fallbackKey = generateIdempotencyKey("agent-chat");
            try {
              const created = await callWithTimeout(
                (signal) =>
                  agentApi.createSession(
                    { session_type: "chat", message: text },
                    { idempotencyKey: fallbackKey, signal },
                  ),
                postTimeoutMs,
              );
              if (isStale()) {
                return;
              }
              await acceptCreatedSession(created, text, myActionId);
            } catch (fallbackError) {
              if (isStale()) {
                return;
              }
              setSendError(fallbackError, {
                scope: "create",
                sessionId: null,
                message: text,
                idempotencyKey: fallbackKey,
              });
            }
            return;
          }
          setSendError(error, {
            scope: "message",
            sessionId: session.session_id,
            message: text,
            idempotencyKey: key,
          });
          return;
        }
      } else {
        const key = generateIdempotencyKey("agent-chat");
        try {
          const created = await callWithTimeout(
            (signal) =>
              agentApi.createSession({ session_type: "chat", message: text }, { idempotencyKey: key, signal }),
            postTimeoutMs,
          );
          if (isStale()) {
            return;
          }
          await acceptCreatedSession(created, text, myActionId);
        } catch (error) {
          if (isStale()) {
            return;
          }
          setSendError(error, {
            scope: "create",
            sessionId: null,
            message: text,
            idempotencyKey: key,
          });
        }
      }
    } finally {
      if (actionSeq === myActionId && !awaitingReply.value) {
        sending.value = false;
      }
    }
  }

  async function retryLastRequest(): Promise<void> {
    const pending = retryableRequest.value;
    if (!pending || inputLocked.value || isDisposed) {
      return;
    }
    sending.value = true;
    setInfo("");
    setError(null);
    retryableRequest.value = null;
    replyTimedOut.value = false;
    const myActionId = ++actionSeq;
    const isStale = () => isDisposed || actionSeq !== myActionId;
    try {
      if (pending.scope === "message" && pending.sessionId !== null) {
        try {
          const response = await callWithTimeout(
            (signal) =>
              agentApi.sendMessage(
                pending.sessionId as number,
                { message: pending.message },
                { idempotencyKey: pending.idempotencyKey, signal },
              ),
            postTimeoutMs,
          );
          if (isStale()) {
            return;
          }
          await acceptSentMessage(pending.sessionId, response.session, pending.message, myActionId);
          if (!isStale() && draft.value.trim().length > 0 && draft.value.trim() !== pending.message.trim()) {
            setInfo("上次提问已重新发送，您的新草稿已为您保留");
          }
        } catch (error) {
          if (isStale()) {
            return;
          }
          setSendError(error, pending);
          if (isApiError(error)) {
            retryableRequest.value = null;
            if (errorNotice.value) {
              setError({
                kind: errorNotice.value.kind,
                message: `${errorNotice.value.message}。可先刷新左侧对话列表确认是否已创建`,
              });
            }
          }
        }
      } else {
        try {
          const created = await callWithTimeout(
            (signal) =>
              agentApi.createSession(
                { session_type: "chat", message: pending.message },
                { idempotencyKey: pending.idempotencyKey, signal },
              ),
            postTimeoutMs,
          );
          if (isStale()) {
            return;
          }
          await acceptCreatedSession(created, pending.message, myActionId);
          if (!isStale() && draft.value.trim().length > 0 && draft.value.trim() !== pending.message.trim()) {
            setInfo("上次提问已重新发送，您的新草稿已为您保留");
          }
        } catch (error) {
          if (isStale()) {
            return;
          }
          setSendError(error, pending);
          if (isApiError(error)) {
            retryableRequest.value = null;
            if (errorNotice.value) {
              setError({
                kind: errorNotice.value.kind,
                message: `${errorNotice.value.message}。可先刷新左侧对话列表确认是否已创建`,
              });
            }
          }
        }
      }
    } finally {
      if (actionSeq === myActionId && !awaitingReply.value) {
        sending.value = false;
      }
    }
  }

  async function sendEditedDraftInsteadOfRetry(): Promise<void> {
    if (isDisposed || inputLocked.value || !canSubmit.value) {
      return;
    }
    retryableRequest.value = null;
    replyTimedOut.value = false;
    await submitDraft();
  }

  async function startNewSessionWithDraft(messageText?: string): Promise<void> {
    if (isDisposed) {
      return;
    }
    if (sending.value || (awaitingReply.value && !replyTimedOut.value)) {
      return;
    }
    const text = (messageText ?? draft.value).trim();
    if (text.length < 1 || text.length > 4000) {
      startNewDraftSession();
      return;
    }
    actionSeq += 1;
    const myActionId = actionSeq;
    watchGeneration += 1;
    clearWatchResources();
    clearReplyTimeout();
    awaitingReply.value = false;
    replyTimedOut.value = false;
    sending.value = true;
    setInfo("");
    setError(null);
    retryableRequest.value = null;
    const isStale = () => isDisposed || actionSeq !== myActionId;
    const key = generateIdempotencyKey("agent-chat");
    try {
      const created = await callWithTimeout(
        (signal) => agentApi.createSession({ session_type: "chat", message: text }, { idempotencyKey: key, signal }),
        postTimeoutMs,
      );
      if (isStale()) {
        return;
      }
      await acceptCreatedSession(created, text, myActionId);
    } catch (error) {
      if (isStale()) {
        return;
      }
      setSendError(error, { scope: "create", sessionId: null, message: text, idempotencyKey: key });
    } finally {
      if (actionSeq === myActionId && !awaitingReply.value) {
        sending.value = false;
      }
    }
  }

  async function renameSessionTitle(sessionId: number, title: string): Promise<boolean> {
    if (isDisposed) {
      return false;
    }
    try {
      const updated = await agentApi.updateSessionTitle(sessionId, title);
      if (isDisposed) {
        return false;
      }
      sessions.value = sessions.value.map((item) => (item.session_id === sessionId ? updated : item));
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value = updated;
      }
      return true;
    } catch {
      return false;
    }
  }

  async function refreshCurrent(): Promise<void> {
    if (isDisposed) {
      return;
    }
    const target = currentSession.value;
    if (!target) {
      return;
    }
    const sessionId = target.session_id;
    actionSeq += 1;
    const seq = actionSeq;
    clearWatchResources();
    clearReplyTimeout();
    const generation = ++watchGeneration;
    replyTimedOut.value = false;
    try {
      const [session, nextMessages, nextTools] = await Promise.all([
        callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs),
        fetchAllMessagesTimed(sessionId),
        fetchToolCallsTimed(sessionId),
      ]);
      if (isDisposed || generation !== watchGeneration || currentSession.value?.session_id !== sessionId) {
        return;
      }
      currentSession.value = session;
      messages.value = nextMessages;
      toolCalls.value = nextTools;
      const lastMessage = nextMessages.length > 0 ? nextMessages[nextMessages.length - 1] : null;
      if (session.status === "active" && lastMessage?.sender === "user") {
        awaitingReply.value = true;
        sending.value = false;
        if (errorNotice.value?.kind === "network") {
          setError(null);
        }
        void watchSessionUntilSettled(sessionId);
      } else if (session.status === "failed") {
        awaitingReply.value = false;
        transport.value = "idle";
        wsConnected.value = false;
        const hasBudget = nextMessages.some((m) => m.sender === "system" && m.content.includes("预算熔断"));
        if (hasBudget) {
          setError({ kind: "budget", message: "本轮问答已达预算上限，已暂停生成。" });
        } else if (!errorNotice.value) {
          setError({ kind: "http", message: "本轮问答未能完成，可重新发送或开启新对话。" });
        }
        void loadSessions(sessionsPage.value);
      } else {
        awaitingReply.value = false;
        transport.value = "idle";
        wsConnected.value = false;
        if (errorNotice.value?.kind === "network") {
          setError(null);
        }
      }
    } catch {
      if (isDisposed || generation !== watchGeneration || seq !== actionSeq) {
        return;
      }
      awaitingReply.value = false;
      sending.value = false;
      setError({ kind: "network", message: "未能获取最新进度，您可以重新获取状态或继续输入提问" });
    }
  }

  function startNewDraftSession(): void {
    if (isDisposed) {
      return;
    }
    actionSeq += 1;
    watchGeneration += 1;
    clearWatchResources();
    clearReplyTimeout();
    sending.value = false;
    awaitingReply.value = false;
    replyTimedOut.value = false;
    currentSession.value = null;
    messages.value = [];
    toolCalls.value = [];
    detailLoading.value = false;
    detailError.value = "";
    transport.value = "idle";
    wsConnected.value = false;
    transportHint.value = "";
    setInfo("");
    setError(null);
    retryableRequest.value = null;
    draft.value = "";
  }

  async function selectSession(sessionId: number): Promise<void> {
    if (isDisposed) {
      return;
    }
    actionSeq += 1;
    const generation = ++watchGeneration;
    clearWatchResources();
    clearReplyTimeout();
    abortControllers();
    sending.value = false;
    awaitingReply.value = false;
    replyTimedOut.value = false;
    setInfo("");
    setError(null);
    retryableRequest.value = null;
    detailLoading.value = true;
    detailError.value = "";
    currentSession.value = null;
    messages.value = [];
    toolCalls.value = [];
    transport.value = "idle";
    wsConnected.value = false;
    transportHint.value = "";
    try {
      const [session, nextMessages, nextTools] = await Promise.all([
        callWithTimeout((signal) => agentApi.getSession(sessionId, signal), getTimeoutMs),
        fetchAllMessagesTimed(sessionId),
        fetchToolCallsTimed(sessionId),
      ]);
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      detailLoading.value = false;
      currentSession.value = session;
      messages.value = nextMessages;
      toolCalls.value = nextTools;
      const lastMessage = nextMessages.length > 0 ? nextMessages[nextMessages.length - 1] : null;
      if (session.status === "active" && lastMessage?.sender === "user") {
        awaitingReply.value = true;
        sending.value = false;
        void watchSessionUntilSettled(sessionId);
      }
    } catch (error) {
      if (isDisposed || generation !== watchGeneration) {
        return;
      }
      currentSession.value = null;
      messages.value = [];
      toolCalls.value = [];
      detailError.value = toUserMessage(error);
    } finally {
      if (!isDisposed && generation === watchGeneration) {
        detailLoading.value = false;
      }
    }
  }

  function stop(): void {
    isDisposed = true;
    actionSeq += 1;
    watchGeneration += 1;
    clearReplyTimeout();
    clearWatchResources();
    abortControllers();
    wsConnected.value = false;
    transport.value = "idle";
  }

  onScopeDispose(stop);

  return {
    sessions,
    sessionsTotal,
    sessionsPage,
    sessionsPageSize,
    sessionsLoading,
    sessionsError,
    currentSession,
    messages,
    toolCalls,
    detailLoading,
    detailError,
    draft,
    sending,
    awaitingReply,
    replyTimedOut,
    transport,
    wsConnected,
    transportHint,
    infoNotice,
    errorNotice,
    retryableRequest,
    retryPendingPreview,
    inputLocked,
    isSelectedRunning,
    canSubmit,
    inputPlaceholder,
    loadSessions,
    selectSession,
    startNewDraftSession,
    submitDraft,
    retryLastRequest,
    sendEditedDraftInsteadOfRetry,
    startNewSessionWithDraft,
    renameSessionTitle,
    refreshCurrent,
    stop,
  };
}
