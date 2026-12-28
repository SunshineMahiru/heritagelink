import { effectScope, type EffectScope } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../utils/error";
import type { AgentMessage, AgentSession } from "../api/types";
import { useChatSession, type UseChatSessionOptions } from "./useChatSession";

vi.mock("../api/agent", () => ({
  agentApi: {
    getSession: vi.fn(),
    createSession: vi.fn(),
    updateSessionTitle: vi.fn(),
    listSessions: vi.fn(),
    sendMessage: vi.fn(),
    listMessages: vi.fn(),
    listToolCalls: vi.fn(),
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
  closeCalls = 0;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(): void {
    // no-op for tests
  }

  close(): void {
    this.closed = true;
    this.closeCalls += 1;
  }

  emitOpen(): void {
    this.onopen?.(new Event("open"));
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }

  emitClose(): void {
    this.onclose?.(new Event("close") as CloseEvent);
  }
}

function makeSession(overrides: Partial<AgentSession> = {}): AgentSession {
  return {
    session_id: 10,
    session_type: "chat",
    work_id: null,
    status: "active",
    phase: "generating",
    resumable_phase: null,
    current_step: "生成回复",
    progress: 0.4,
    last_message_preview: "问题",
    total_tokens: 100,
    total_latency: 2.5,
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makeMessage(overrides: Partial<AgentMessage> = {}): AgentMessage {
  return {
    message_id: 1,
    session_id: 10,
    sender: "user",
    content: "问题",
    content_type: "text",
    sequence: 1,
    created_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makePage<T>(items: T[], pageSize = 20) {
  return {
    items,
    page: 1,
    page_size: pageSize,
    total: items.length,
    total_pages: items.length > 0 ? 1 : 0,
  };
}

async function flushAsync(ms = 0): Promise<void> {
  await vi.advanceTimersByTimeAsync(ms);
}

const scopes: EffectScope[] = [];

function createChat(options?: UseChatSessionOptions) {
  const scope = effectScope();
  scopes.push(scope);
  const chat = scope.run(() => useChatSession(options));
  if (!chat) {
    throw new Error("failed to create chat composable");
  }
  return chat;
}

describe("useChatSession", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.mocked(wsApi.createTicket).mockResolvedValue({
      ticket: "ticket-1",
      expires_in: 300,
      websocket_url: "ws://preview/ws/agent",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(makeSession());
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));
  });

  afterEach(() => {
    for (const scope of scopes.splice(0)) {
      scope.stop();
    }
    vi.useRealTimers();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
  });

  it("creates a session on first send, trims draft and blocks duplicate clicks", async () => {
    const created = makeSession({ session_id: 10, status: "active" });
    const userMessage = makeMessage({ content: "青花瓷与粉彩瓷区别？" });
    vi.mocked(agentApi.createSession).mockResolvedValue(created);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage], 200));

    const chat = createChat();
    chat.draft.value = "  青花瓷与粉彩瓷区别？  ";
    const first = chat.submitDraft();
    const second = chat.submitDraft();
    await Promise.all([first, second]);
    await flushAsync();

    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
    const [payload, options] = vi.mocked(agentApi.createSession).mock.calls[0];
    expect(payload).toEqual({ session_type: "chat", message: "青花瓷与粉彩瓷区别？" });
    expect(Object.keys(payload).sort()).toEqual(["message", "session_type"]);
    expect(options?.idempotencyKey).toBeTruthy();
    expect(chat.draft.value).toBe("");
    expect(chat.currentSession.value?.session_id).toBe(10);
    expect(chat.awaitingReply.value).toBe(true);
    expect(chat.inputLocked.value).toBe(true);
    expect(chat.messages.value).toHaveLength(1);
  });

  it("sends a follow-up in the same completed session without expected_phase", async () => {
    const completed = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const m2 = makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "第一答" });
    const m3 = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "继续问粉彩" });

    vi.mocked(agentApi.getSession).mockResolvedValue(completed);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.sendMessage).mockResolvedValue({
      message: m3,
      session: makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0 }),
    });

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(false);

    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2, m3], 200));
    chat.draft.value = "继续问粉彩";
    await chat.submitDraft();
    await flushAsync();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    const [sessionId, payload, options] = vi.mocked(agentApi.sendMessage).mock.calls[0];
    expect(sessionId).toBe(10);
    expect(payload).toEqual({ message: "继续问粉彩" });
    expect(payload).not.toHaveProperty("expected_phase");
    expect(options?.idempotencyKey).toBeTruthy();
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(chat.draft.value).toBe("");
    expect(chat.currentSession.value?.session_id).toBe(10);
    expect(chat.awaitingReply.value).toBe(true);
    expect(chat.messages.value).toHaveLength(3);
    expect(chat.messages.value[2].content).toBe("继续问粉彩");
  });

  it("sends a follow-up in an active session when it is not awaiting a reply", async () => {
    const active = makeSession({ session_id: 10, status: "active" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const m2 = makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "第一答" });
    const m3 = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "继续追问" });

    vi.mocked(agentApi.getSession).mockResolvedValue(active);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.sendMessage).mockResolvedValue({
      message: m3,
      session: makeSession({ session_id: 10, status: "active" }),
    });

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(false);

    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2, m3], 200));
    chat.draft.value = "继续追问";
    await chat.submitDraft();
    await flushAsync();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(vi.mocked(agentApi.sendMessage).mock.calls[0][0]).toBe(10);
    expect(vi.mocked(agentApi.sendMessage).mock.calls[0][1]).toEqual({ message: "继续追问" });
    expect(chat.awaitingReply.value).toBe(true);
  });

  it("falls back to one createSession on 40903 without duplicate user bubbles", async () => {
    const completed = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const oldMessages = [
      makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" }),
      makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "旧回答" }),
    ];
    const newUserMessage = makeMessage({
      session_id: 99,
      message_id: 5,
      sequence: 1,
      sender: "user",
      content: "继续问粉彩",
    });
    const newSession = makeSession({ session_id: 99, status: "active" });

    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) =>
      Promise.resolve(sessionId === 99 ? newSession : completed),
    );
    vi.mocked(agentApi.listMessages).mockImplementation((sessionId: number) =>
      Promise.resolve(makePage(sessionId === 99 ? [newUserMessage] : oldMessages, 200)),
    );
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(
      new ApiError({ status: 409, code: 40903, message: "仅 active 会话可发送消息" }),
    );
    vi.mocked(agentApi.createSession).mockResolvedValue(newSession);

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    chat.draft.value = "继续问粉彩";
    await chat.submitDraft();
    await flushAsync(10000);

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(agentApi.sendMessage).toHaveBeenCalledWith(
      10,
      { message: "继续问粉彩" },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    );
    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
    const [createPayload, createOptions] = vi.mocked(agentApi.createSession).mock.calls[0];
    expect(createPayload).toEqual({ session_type: "chat", message: "继续问粉彩" });
    expect(Object.keys(createPayload).sort()).toEqual(["message", "session_type"]);
    expect(createOptions?.idempotencyKey).toBeTruthy();
    expect(chat.errorNotice.value).toBeNull();
    expect(chat.infoNotice.value).toBe("已为您另启新对话继续追问，原对话记录已保留");
    expect(chat.currentSession.value?.session_id).toBe(99);
    expect(chat.draft.value).toBe("");
    expect(chat.awaitingReply.value).toBe(true);
    expect(chat.messages.value.filter((m) => m.sender === "user" && m.content === "继续问粉彩")).toHaveLength(1);
  });

  it("keeps draft and stops when the 40903 fallback create itself fails", async () => {
    const completed = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    vi.mocked(agentApi.getSession).mockResolvedValue(completed);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" })], 200),
    );
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(
      new ApiError({ status: 409, code: 40903, message: "仅 active 会话可发送消息" }),
    );
    vi.mocked(agentApi.createSession).mockRejectedValueOnce(
      new ApiError({ status: 429, code: 42901, message: "高成本任务配额已用尽" }),
    );

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    chat.draft.value = "继续问粉彩";
    await chat.submitDraft();
    await flushAsync(10000);

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
    expect(chat.draft.value).toBe("继续问粉彩");
    expect(chat.currentSession.value?.session_id).toBe(10);
    expect(chat.errorNotice.value?.kind).toBe("quota");
    expect(chat.infoNotice.value).toBe("");
    expect(chat.awaitingReply.value).toBe(false);
    expect(chat.inputLocked.value).toBe(false);
  });

  it("does not create a fallback session when 40903 is a high-cost concurrency limit", async () => {
    const completed = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const oldMessages = [
      makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" }),
      makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "旧回答" }),
    ];
    vi.mocked(agentApi.getSession).mockResolvedValue(completed);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage(oldMessages, 200));
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(
      new ApiError({
        status: 409,
        code: 40903,
        message: "同时运行的高成本任务已达上限（3 个），请等待已有任务完成",
      }),
    );

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    chat.draft.value = "并发上限时保留的问题";
    await chat.submitDraft();
    await flushAsync(10000);

    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(chat.draft.value).toBe("并发上限时保留的问题");
    expect(chat.currentSession.value?.session_id).toBe(10);
    expect(chat.messages.value).toHaveLength(2);
    expect(chat.sending.value).toBe(false);
    expect(chat.awaitingReply.value).toBe(false);
    expect(chat.infoNotice.value).toBe("");
    expect(chat.retryableRequest.value).toBeNull();
    expect(chat.errorNotice.value?.kind).toBe("quota");
    expect(chat.errorNotice.value?.message).toContain("未完成的挂起任务");
    expect(chat.errorNotice.value?.message).toContain("保留草稿");
    expect(chat.errorNotice.value?.message).not.toContain("对话状态已更新");
  });

  it.each(["failed", "interrupted"] as const)(
    "creates a new session directly for %s sessions without pre-sending to the old one",
    async (status) => {
      const oldSession = makeSession({ session_id: 10, status, phase: "failed", progress: 0.2 });
      const newSession = makeSession({ session_id: 55, status: "active" });
      vi.mocked(agentApi.getSession).mockResolvedValue(oldSession);
      vi.mocked(agentApi.listMessages).mockImplementation((sessionId: number) =>
        Promise.resolve(
          makePage(
            sessionId === 55
              ? [makeMessage({ session_id: 55, message_id: 9, sequence: 1, sender: "user", content: "新问题" })]
              : [
                  makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" }),
                  makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "旧回答" }),
                ],
            200,
          ),
        ),
      );
      vi.mocked(agentApi.createSession).mockResolvedValue(newSession);

      const chat = createChat();
      await chat.selectSession(10);
      await flushAsync();
      chat.draft.value = "新问题";
      await chat.submitDraft();
      await flushAsync();

      expect(agentApi.sendMessage).not.toHaveBeenCalled();
      expect(agentApi.createSession).toHaveBeenCalledTimes(1);
      expect(chat.currentSession.value?.session_id).toBe(55);
      expect(chat.awaitingReply.value).toBe(true);
    },
  );

  it("does not retry automatically on 42901 quota and handles WS budget error", async () => {
    vi.mocked(agentApi.createSession).mockRejectedValueOnce(
      new ApiError({ status: 429, code: 42901, message: "高成本任务配额已用尽，请稍后再试" }),
    );
    const chat = createChat();
    chat.draft.value = "配额测试问题";
    await chat.submitDraft();
    await flushAsync(10000);

    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
    expect(chat.errorNotice.value?.kind).toBe("quota");
    expect(chat.sending.value).toBe(false);
    expect(chat.draft.value).toBe("配额测试问题");

    vi.resetAllMocks();
    vi.mocked(wsApi.createTicket).mockResolvedValue({
      ticket: "ticket-2",
      expires_in: 300,
      websocket_url: "ws://preview/ws/agent",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([], 20));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));
    vi.mocked(agentApi.getSession).mockResolvedValue(makeSession({ session_id: 10, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "预算问题" })], 200),
    );

    const chat2 = createChat();
    await chat2.selectSession(10);
    await flushAsync();
    expect(chat2.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    const messageCallsBeforeError = vi.mocked(agentApi.listMessages).mock.calls.length;

    vi.mocked(agentApi.getSession).mockResolvedValue(
      makeSession({ session_id: 10, status: "failed", phase: "failed" }),
    );
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage(
        [
          makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "预算问题" }),
          makeMessage({
            message_id: 2,
            sequence: 2,
            sender: "system",
            content: "预算熔断：本轮已停止",
          }),
        ],
        200,
      ),
    );
    ws.emitMessage({ type: "error", error: { code: 42901, message: "会话预算已达上限" } });
    await flushAsync();

    expect(chat2.errorNotice.value?.kind).toBe("budget");
    expect(chat2.awaitingReply.value).toBe(false);
    expect(vi.mocked(agentApi.listMessages).mock.calls.length).toBeGreaterThan(messageCallsBeforeError);
    expect(ws.closeCalls).toBeGreaterThanOrEqual(1);
  });

  it("reuses the same idempotency key on explicit timeout retry and uses a new key for a new question", async () => {
    let abortReject: ((error: Error) => void) | null = null;
    vi.mocked(agentApi.createSession).mockImplementationOnce(
      (_payload, options) =>
        new Promise<AgentSession>((_resolve, reject) => {
          abortReject = reject;
          options?.signal?.addEventListener("abort", () => {
            const error = new Error("Aborted");
            error.name = "AbortError";
            reject(error);
          });
        }),
    );

    const chat = createChat();
    chat.draft.value = "超时问题";
    const pending = chat.submitDraft();
    await vi.advanceTimersByTimeAsync(20000);
    await pending;
    await flushAsync();

    expect(abortReject).not.toBeNull();
    expect(chat.sending.value).toBe(false);
    expect(chat.inputLocked.value).toBe(false);
    expect(chat.draft.value).toBe("超时问题");
    expect(chat.retryableRequest.value?.scope).toBe("create");
    const firstKey = vi.mocked(agentApi.createSession).mock.calls[0][1]?.idempotencyKey;
    expect(firstKey).toBeTruthy();
    expect(chat.retryableRequest.value?.idempotencyKey).toBe(firstKey);

    const retriedSession = makeSession({ session_id: 77, status: "active" });
    vi.mocked(agentApi.createSession).mockResolvedValueOnce(retriedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ session_id: 77, message_id: 1, sequence: 1, sender: "user", content: "超时问题" })], 200),
    );
    await chat.retryLastRequest();
    await flushAsync();

    expect(agentApi.createSession).toHaveBeenCalledTimes(2);
    expect(vi.mocked(agentApi.createSession).mock.calls[1][1]?.idempotencyKey).toBe(firstKey);
    expect(chat.currentSession.value?.session_id).toBe(77);
    expect(chat.draft.value).toBe("");

    chat.startNewDraftSession();
    vi.mocked(agentApi.createSession).mockResolvedValueOnce(makeSession({ session_id: 78, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ session_id: 78, message_id: 1, sequence: 1, sender: "user", content: "新问题" })], 200),
    );
    chat.draft.value = "新问题";
    await chat.submitDraft();
    await flushAsync();

    expect(agentApi.createSession).toHaveBeenCalledTimes(3);
    const thirdKey = vi.mocked(agentApi.createSession).mock.calls[2][1]?.idempotencyKey;
    expect(thirdKey).toBeTruthy();
    expect(thirdKey).not.toBe(firstKey);
  });

  it("keeps a monotonic WS sequence cursor across turns and ignores stale completed replays", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active" });
    const completedSession = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const user1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const agent1 = makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "第一答" });
    const user2 = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "第二问" });
    const agent2 = makeMessage({ message_id: 4, sequence: 4, sender: "agent", content: "第二答" });

    vi.mocked(agentApi.createSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValueOnce(makePage([user1], 200));

    const chat = createChat();
    chat.draft.value = "第一问";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(1);
    const firstWs = FakeWebSocket.instances[0];
    firstWs.emitOpen();

    vi.mocked(agentApi.getSession).mockResolvedValue(completedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([user1, agent1], 200));
    firstWs.emitMessage({ type: "completed", sequence: 5 });
    await flushAsync();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(false);

    vi.mocked(agentApi.sendMessage).mockResolvedValue({
      message: user2,
      session: makeSession({ session_id: 10, status: "active" }),
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([user1, agent1, user2], 200));
    chat.draft.value = "第二问";
    await chat.submitDraft();
    await flushAsync();
    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(chat.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(2);
    const secondWs = FakeWebSocket.instances[1];
    expect(secondWs.url).toContain("after_sequence=5");

    secondWs.emitMessage({ type: "completed", sequence: 4 });
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);

    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    secondWs.emitMessage({ type: "completed", sequence: 8 });
    await flushAsync();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);

    vi.mocked(agentApi.getSession).mockResolvedValue(completedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([user1, agent1, user2, agent2], 200));
    await flushAsync(5000);
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(false);
  });

  it("updates the matching session title after a successful server rename and preserves siblings", async () => {
    const original = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      title: "旧标题",
    });
    const sibling = makeSession({ session_id: 11, title: null, last_message_preview: "另一条对话" });
    const updated = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      title: "新标题",
    });
    vi.mocked(agentApi.updateSessionTitle).mockResolvedValue(updated);

    const chat = createChat();
    chat.sessions.value = [original, sibling];
    chat.currentSession.value = original;

    const saved = await chat.renameSessionTitle(10, "新标题");

    expect(saved).toBe(true);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledTimes(1);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledWith(10, "新标题");
    expect(chat.sessions.value.map((item) => item.title)).toEqual(["新标题", null]);
    expect(chat.sessions.value[1]).toEqual(sibling);
    expect(chat.currentSession.value?.title).toBe("新标题");
  });

  it("keeps the old session title when the server rename fails", async () => {
    const original = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      title: "旧标题",
    });
    const sibling = makeSession({ session_id: 11, title: "另一条" });
    vi.mocked(agentApi.updateSessionTitle).mockRejectedValue(
      new ApiError({ status: 500, code: 50000, message: "保存失败" }),
    );

    const chat = createChat();
    chat.sessions.value = [original, sibling];
    chat.currentSession.value = original;

    const saved = await chat.renameSessionTitle(10, "新标题");

    expect(saved).toBe(false);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledTimes(1);
    expect(chat.sessions.value[0]).toEqual(original);
    expect(chat.sessions.value[0].title).toBe("旧标题");
    expect(chat.sessions.value[1]).toEqual(sibling);
    expect(chat.currentSession.value?.title).toBe("旧标题");
  });

  it("unlocks input when refreshCurrent fails and can recover on a later refresh", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0.4 });
    const userMessage = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "等待回复" });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "最终回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage], 200));

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);
    expect(chat.inputLocked.value).toBe(true);

    vi.mocked(agentApi.getSession).mockRejectedValueOnce(
      new ApiError({ status: 500, code: 50000, message: "服务异常" }),
    );
    await chat.refreshCurrent();
    await flushAsync();

    expect(chat.awaitingReply.value).toBe(false);
    expect(chat.sending.value).toBe(false);
    expect(chat.inputLocked.value).toBe(false);
    expect(chat.errorNotice.value?.kind).toBe("network");
    expect(chat.errorNotice.value?.message).toBe("未能获取最新进度，您可以重新获取状态或继续输入提问");
    chat.draft.value = "继续输入";
    expect(chat.canSubmit.value).toBe(true);

    vi.mocked(agentApi.getSession).mockResolvedValue(
      makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 }),
    );
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));
    await chat.refreshCurrent();
    await flushAsync();

    expect(chat.currentSession.value?.status).toBe("completed");
    expect(chat.awaitingReply.value).toBe(false);
    expect(chat.errorNotice.value).toBeNull();
  });

  it("keeps an edited draft when retrying the previous message and reports preservation", async () => {
    const completed = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const oldUser = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" });
    const oldAgent = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "旧回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    const newUser = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "旧问题" });
    vi.mocked(agentApi.getSession).mockResolvedValue(completed);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent], 200));

    const chat = createChat();
    await chat.selectSession(10);
    await flushAsync();
    chat.draft.value = "旧问题";
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(new Error("网络错误"));
    await chat.submitDraft();
    await flushAsync();
    expect(chat.retryableRequest.value?.message).toBe("旧问题");

    chat.draft.value = "新草稿";
    expect(chat.retryPendingPreview.value).toBe("旧问题");
    vi.mocked(agentApi.sendMessage).mockResolvedValueOnce({
      message: newUser,
      session: makeSession({ session_id: 10, status: "active" }),
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent, newUser], 200));
    await chat.retryLastRequest();
    await flushAsync();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(2);
    expect(vi.mocked(agentApi.sendMessage).mock.calls[1][1]).toEqual({ message: "旧问题" });
    expect(vi.mocked(agentApi.sendMessage).mock.calls[1][2]?.idempotencyKey).toBe(
      vi.mocked(agentApi.sendMessage).mock.calls[0][2]?.idempotencyKey,
    );
    expect(chat.draft.value).toBe("新草稿");
    expect(chat.infoNotice.value).toBe("上次提问已重新发送，您的新草稿已为您保留");
    expect(chat.retryPendingPreview.value).toBeNull();
  });

  it("sends the edited draft with a new idempotency key instead of retrying the stale create", async () => {
    vi.mocked(agentApi.createSession).mockRejectedValueOnce(new Error("网络错误"));

    const chat = createChat();
    chat.draft.value = "旧问题";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.retryableRequest.value?.scope).toBe("create");
    const oldKey = vi.mocked(agentApi.createSession).mock.calls[0][1]?.idempotencyKey;
    expect(oldKey).toBeTruthy();

    chat.draft.value = "新草稿";
    vi.mocked(agentApi.createSession).mockResolvedValueOnce(makeSession({ session_id: 88, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ session_id: 88, message_id: 1, sequence: 1, sender: "user", content: "新草稿" })], 200),
    );
    await chat.sendEditedDraftInsteadOfRetry();
    await flushAsync();

    expect(agentApi.createSession).toHaveBeenCalledTimes(2);
    const [payload, options] = vi.mocked(agentApi.createSession).mock.calls[1];
    expect(payload).toEqual({ session_type: "chat", message: "新草稿" });
    expect(options?.idempotencyKey).toBeTruthy();
    expect(options?.idempotencyKey).not.toBe(oldKey);
    expect(chat.retryableRequest.value).toBeNull();
    expect(chat.currentSession.value?.session_id).toBe(88);
    expect(chat.draft.value).toBe("");
  });

  it("falls back to polling when the Websocket ticket request hangs past 5 seconds", async () => {
    vi.mocked(wsApi.createTicket).mockImplementation(() => new Promise(() => {}));
    vi.mocked(agentApi.createSession).mockResolvedValue(makeSession({ session_id: 10, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "问题" })], 200),
    );
    const chat = createChat({ pollIntervalMs: 2000 });
    chat.draft.value = "问题";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(0);

    await flushAsync(5000);
    await flushAsync(0);

    expect(chat.transport.value).toBe("polling");
    expect(chat.transportHint.value).toContain("定时同步会话状态");
    expect(vi.mocked(agentApi.getSession).mock.calls.length).toBeGreaterThan(0);
  });

  it("refreshes session details after the reply is finalized and exposes updated totals", async () => {
    const activeSession = makeSession({
      session_id: 10,
      status: "active",
      phase: "generating",
      total_tokens: 100,
      total_latency: 2.5,
    });
    const completedBefore = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 100,
      total_latency: 2.5,
    });
    const completedRefreshed = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 2960,
      total_latency: 18.2,
    });
    const user1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const agent1 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "第一答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.createSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValueOnce(makePage([user1], 200));

    const chat = createChat();
    chat.draft.value = "第一问";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(1);

    let detailCalls = 0;
    vi.mocked(agentApi.getSession).mockImplementation(() => {
      detailCalls += 1;
      return Promise.resolve(detailCalls >= 3 ? completedRefreshed : completedBefore);
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([user1, agent1], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));

    FakeWebSocket.instances[0].emitMessage({ type: "completed", sequence: 5 });
    await flushAsync();
    await flushAsync();

    expect(chat.awaitingReply.value).toBe(false);
    expect(detailCalls).toBeGreaterThanOrEqual(3);
    expect(chat.currentSession.value?.total_tokens).toBe(2960);
    expect(chat.currentSession.value?.total_latency).toBe(18.2);
    expect(chat.messages.value).toHaveLength(2);
  });

  it("discards a slow post-reply detail refresh from the previous session after switching", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active", phase: "generating" });
    const completedBefore = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 100,
      total_latency: 2.5,
    });
    const staleRefreshed = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 9999,
      total_latency: 99.9,
    });
    const newSession = makeSession({
      session_id: 11,
      status: "completed",
      phase: "completed",
      progress: 1,
      title: "新会话",
      total_tokens: 777,
      total_latency: 7.7,
    });
    const user1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const agent1 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "第一答",
      created_at: "2026-12-27T10:00:05Z",
    });
    const newMessage = makeMessage({
      session_id: 11,
      message_id: 3,
      sequence: 1,
      sender: "user",
      content: "新会话问题",
    });
    vi.mocked(agentApi.createSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValueOnce(makePage([user1], 200));

    const chat = createChat();
    chat.draft.value = "第一问";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(1);

    let detailCalls = 0;
    let resolveSlow: ((session: AgentSession) => void) | null = null;
    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) => {
      if (sessionId === 11) {
        return Promise.resolve(newSession);
      }
      detailCalls += 1;
      if (detailCalls <= 2) {
        return Promise.resolve(completedBefore);
      }
      return new Promise<AgentSession>((resolve) => {
        resolveSlow = resolve;
      });
    });
    vi.mocked(agentApi.listMessages).mockImplementation((sessionId: number) =>
      Promise.resolve(makePage(sessionId === 11 ? [newMessage] : [user1, agent1], 200)),
    );
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));

    FakeWebSocket.instances[0].emitMessage({ type: "completed", sequence: 5 });
    await flushAsync();
    await flushAsync();
    expect(detailCalls).toBeGreaterThanOrEqual(3);
    expect(resolveSlow).not.toBeNull();

    await chat.selectSession(11);
    await flushAsync();
    expect(chat.currentSession.value?.session_id).toBe(11);
    expect(chat.currentSession.value?.total_tokens).toBe(777);
    expect(chat.messages.value.map((item) => item.content)).toEqual(["新会话问题"]);

    if (resolveSlow) {
      (resolveSlow as (session: AgentSession) => void)(staleRefreshed);
    }
    await flushAsync();
    await flushAsync();

    expect(chat.currentSession.value?.session_id).toBe(11);
    expect(chat.currentSession.value?.total_tokens).toBe(777);
    expect(chat.currentSession.value?.total_latency).toBe(7.7);
    expect(chat.messages.value.map((item) => item.content)).toEqual(["新会话问题"]);
  });

  it("keeps the previous session display without an error when the post-reply detail refresh fails", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active", phase: "generating" });
    const completedBefore = makeSession({
      session_id: 10,
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 100,
      total_latency: 2.5,
    });
    const user1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const agent1 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "第一答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.createSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValueOnce(makePage([user1], 200));

    const chat = createChat();
    chat.draft.value = "第一问";
    await chat.submitDraft();
    await flushAsync();
    expect(chat.awaitingReply.value).toBe(true);

    let detailCalls = 0;
    vi.mocked(agentApi.getSession).mockImplementation(() => {
      detailCalls += 1;
      if (detailCalls <= 2) {
        return Promise.resolve(completedBefore);
      }
      return Promise.reject(new ApiError({ status: 500, code: 50000, message: "详情服务异常" }));
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([user1, agent1], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));

    FakeWebSocket.instances[0].emitMessage({ type: "completed", sequence: 5 });
    await flushAsync();
    await flushAsync();

    expect(detailCalls).toBeGreaterThanOrEqual(3);
    expect(chat.awaitingReply.value).toBe(false);
    expect(chat.currentSession.value?.status).toBe("completed");
    expect(chat.currentSession.value?.total_tokens).toBe(100);
    expect(chat.messages.value).toHaveLength(2);
    expect(chat.errorNotice.value).toBeNull();
  });

  it("ignores stale selectSession responses and cleans up on stop", async () => {
    let resolveSlow: ((session: AgentSession) => void) | null = null;
    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) => {
      if (sessionId === 1) {
        return new Promise<AgentSession>((resolve) => {
          resolveSlow = resolve;
        });
      }
      return Promise.resolve(makeSession({ session_id: 2, status: "completed", phase: "completed", progress: 1 }));
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));

    const chat = createChat();
    const slow = chat.selectSession(1);
    const fast = chat.selectSession(2);
    await fast;
    await flushAsync();
    expect(chat.currentSession.value?.session_id).toBe(2);

    if (resolveSlow) {
      (resolveSlow as (session: AgentSession) => void)(makeSession({ session_id: 1, status: "active" }));
    }
    await slow;
    await flushAsync();
    expect(chat.currentSession.value?.session_id).toBe(2);

    vi.mocked(agentApi.getSession).mockResolvedValue(makeSession({ session_id: 10, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "等待回复" })], 200),
    );
    const chat2 = createChat();
    await chat2.selectSession(10);
    await flushAsync();
    expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(1);
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    const getSessionCallsBeforeStop = vi.mocked(agentApi.getSession).mock.calls.length;
    chat2.stop();
    expect(ws.closed).toBe(true);
    await flushAsync(15000);
    expect(vi.mocked(agentApi.getSession).mock.calls.length).toBe(getSessionCallsBeforeStop);
  });
});
