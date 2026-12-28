import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElButton, ElInput, ElMessage, ElPagination, ElTag } from "element-plus";
import { createPinia, setActivePinia } from "pinia";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthUser, AgentMessage, AgentSession, AgentToolCall } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { ApiError } from "../utils/error";
import AiAssistantView from "./ai-assistant-view.vue";

vi.mock("../api/agent", () => ({
  agentApi: {
    getSession: vi.fn(),
    createSession: vi.fn(),
    updateSessionTitle: vi.fn(),
    deleteSession: vi.fn(),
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

vi.mock("../api/knowledge", () => ({
  knowledgeApi: {
    getDoc: vi.fn(),
  },
}));

import { agentApi } from "../api/agent";
import { knowledgeApi } from "../api/knowledge";
import { wsApi } from "../api/ws";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [
  { path: "/assistant", name: "ai-assistant", component: DummyView },
  { path: "/works/:workId(\\d+)/report", name: "analysis-report", component: DummyView },
];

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
    // no-op
  }

  close(): void {
    this.closeCalls += 1;
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

function createUser(role: AuthUser["role"] = "inheritor"): AuthUser {
  return {
    id: 101,
    username: role === "buyer" ? "陈藏家" : "林师傅",
    phone: null,
    email: null,
    role,
    avatar_url: null,
    is_active: true,
    is_verified: true,
    cert_status: role === "buyer" ? null : "verified",
    created_at: "2026-12-01T08:00:00+08:00",
    updated_at: "2026-12-01T08:00:00+08:00",
  };
}

function makeSession(overrides: Partial<AgentSession> = {}): AgentSession {
  return {
    session_id: 10,
    session_type: "chat",
    work_id: null,
    status: "completed",
    phase: "completed",
    resumable_phase: null,
    current_step: "生成回复",
    progress: 1,
    last_message_preview: "青花瓷与粉彩瓷的工艺区别",
    total_tokens: 2846,
    total_latency: 16.4,
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:00:10Z",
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

function makeToolCall(overrides: Partial<AgentToolCall> = {}): AgentToolCall {
  return {
    id: 1,
    session_id: 10,
    tool_name: "search_knowledge",
    tool_input: { query: "青花瓷" },
    tool_output: null,
    status: "success",
    error_message: null,
    latency: 1.24,
    tokens_used: 0,
    created_at: "2026-12-27T10:00:02Z",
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

function makeRect(top: number, height: number): DOMRect {
  return {
    x: 0,
    y: top,
    top,
    left: 0,
    right: 600,
    bottom: top + height,
    width: 600,
    height,
    toJSON: () => ({}),
  } as DOMRect;
}

function restoreOwnProperty(target: object, key: string, descriptor: PropertyDescriptor | undefined): void {
  if (descriptor) {
    Object.defineProperty(target, key, descriptor);
  } else {
    delete (target as unknown as Record<string, unknown>)[key];
  }
}

function installChatGeometryMock(options: {
  containerHeight: number;
  containerTop?: number;
  scrollHeight: number;
  questionId: number;
  questionRelativeTop: number;
  answerId: number;
  answerHeight: number;
}): () => void {
  const originalRect = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "getBoundingClientRect");
  const originalClientHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientHeight");
  const originalScrollHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollHeight");
  const containerTop = options.containerTop ?? 100;
  Object.defineProperty(HTMLElement.prototype, "getBoundingClientRect", {
    configurable: true,
    writable: true,
    value(this: HTMLElement) {
      if (this.classList.contains("chat-scroll")) {
        return makeRect(containerTop, options.containerHeight);
      }
      if (this.matches(`.chat-message-item[data-message-id="${options.questionId}"]`)) {
        return makeRect(containerTop + options.questionRelativeTop, 80);
      }
      if (this.matches(`.chat-message-item[data-message-id="${options.answerId}"] .chat-bubble-text`)) {
        return makeRect(0, options.answerHeight);
      }
      return makeRect(0, 0);
    },
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains("chat-scroll") ? options.containerHeight : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains("chat-scroll") ? options.scrollHeight : 0;
    },
  });
  return () => {
    restoreOwnProperty(HTMLElement.prototype, "getBoundingClientRect", originalRect);
    restoreOwnProperty(HTMLElement.prototype, "clientHeight", originalClientHeight);
    restoreOwnProperty(HTMLElement.prototype, "scrollHeight", originalScrollHeight);
  };
}

const LONG_ANSWER_14_PARAGRAPHS = Array.from(
  { length: 14 },
  (_, index) => `第${index + 1}段：${"青花瓷分水与烧成工艺说明。".repeat(12)}`,
).join("\n\n");

async function preparePendingReply(options: {
  answerContent: string;
  answerHeight: number;
  questionRelativeTop: number;
}) {
  const session = makeSession({ session_id: 10, status: "completed" });
  const oldUser = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" });
  const oldAgent = makeMessage({
    message_id: 2,
    sequence: 2,
    sender: "agent",
    content: "旧回答",
    created_at: "2026-12-27T10:00:05Z",
  });
  const pendingUser = makeMessage({
    message_id: 3,
    sequence: 3,
    sender: "user",
    content: "待回复的新问题",
    created_at: "2026-12-27T10:00:10Z",
  });
  const answer = makeMessage({
    message_id: 4,
    sequence: 4,
    sender: "agent",
    content: options.answerContent,
    created_at: "2026-12-27T10:00:20Z",
  });
  vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
  vi.mocked(agentApi.getSession).mockResolvedValue(session);
  vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent], 200));
  vi.mocked(agentApi.sendMessage).mockResolvedValue({
    message: pendingUser,
    session: makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0.2 }),
  });
  const restoreGeometry = installChatGeometryMock({
    containerHeight: 400,
    containerTop: 100,
    scrollHeight: 2000,
    questionId: 3,
    questionRelativeTop: options.questionRelativeTop,
    answerId: 4,
    answerHeight: options.answerHeight,
  });
  try {
    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const container = wrapper.find(".chat-scroll").element as HTMLElement;
    await nextTick();
    container.scrollTop = 0;
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent, pendingUser], 200));
    await wrapper.find(".bottom-composer textarea").setValue("待回复的新问题");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();
    await flushPromises();

    expect(wrapper.find('.chat-message-item[data-message-id="3"]').exists()).toBe(true);
    expect(container.scrollTop).toBe(2000);

    vi.mocked(agentApi.getSession).mockResolvedValue(
      makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 }),
    );
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent, pendingUser, answer], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));

    const complete = async () => {
      const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
      ws.emitMessage({ type: "completed", sequence: 5 });
      await flushPromises();
      await flushPromises();
      await nextTick();
      await nextTick();
    };
    return { wrapper, container, complete, restoreGeometry };
  } catch (error) {
    restoreGeometry();
    throw error;
  }
}

function searchToolCall(overrides: Partial<AgentToolCall> = {}): AgentToolCall {
  return makeToolCall({
    tool_output: {
      total: 1,
      degraded: true,
      search_mode: "keyword",
      llm_usage: { input_tokens: 999 },
      items: [
        {
          doc_id: 2,
          chunk_id: 17,
          title: "青花瓷传统烧制技艺",
          source: "中国非物质文化遗产网",
          snippet: "摘要片段",
          similarity: 0.45,
          search_mode: "keyword",
          secret_field: "should-not-leak",
        },
      ],
    },
    ...overrides,
  });
}

function makeEnterEvent(opts: { keyCode: number; isComposing?: boolean; shiftKey?: boolean }): KeyboardEvent {
  const ev = new KeyboardEvent("keydown", {
    key: "Enter",
    bubbles: true,
    cancelable: true,
    keyCode: opts.keyCode,
    shiftKey: opts.shiftKey ?? false,
  });
  if (ev.keyCode !== opts.keyCode) {
    Object.defineProperty(ev, "keyCode", { value: opts.keyCode });
  }
  const wantComposing = opts.isComposing ?? false;
  if (ev.isComposing !== wantComposing) {
    Object.defineProperty(ev, "isComposing", { value: wantComposing });
  }
  return ev;
}

const wrappers: VueWrapper[] = [];

async function mountPage(role: AuthUser["role"] = "inheritor", initialPath = "/assistant") {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  auth.$patch({ accessToken: "test-token", user: createUser(role) });
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(initialPath);
  await router.isReady();
  const wrapper = mount(AiAssistantView, {
    global: {
      plugins: [pinia, router],
      components: { ElButton, ElInput, ElPagination, ElTag },
    },
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  await flushPromises();
  return { wrapper, router };
}

function pageText(wrapper: VueWrapper): string {
  return `${wrapper.text()} ${document.body.textContent ?? ""}`;
}

describe("ai-assistant-view", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.mocked(wsApi.createTicket).mockResolvedValue({
      ticket: "ticket-1",
      expires_in: 300,
      websocket_url: "ws://preview/ws/agent",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(makeSession({ status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([], 50));
    vi.mocked(agentApi.deleteSession).mockReset();
    vi.spyOn(ElMessage, "success").mockImplementation((() => ({ close: () => undefined })) as never);
    vi.spyOn(ElMessage, "warning").mockImplementation((() => ({ close: () => undefined })) as never);
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
  });

  it("fills the draft from a preset question without sending any request", async () => {
    const { wrapper } = await mountPage();
    const presetButtons = wrapper.findAll("button.preset-question-btn");
    expect(presetButtons.length).toBeGreaterThan(0);
    await presetButtons[0].trigger("click");
    await nextTick();

    expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe("青花瓷和粉彩瓷在工艺上有什么区别？");
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
  });

  it("shows completed placeholder, sends follow-up in same session and locks input until completion", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" });
    const m2 = makeMessage({ message_id: 2, sequence: 2, sender: "agent", content: "旧回答" });
    const m3 = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "继续问粉彩" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.sendMessage).mockResolvedValue({
      message: m3,
      session: makeSession({ session_id: 10, status: "active" }),
    });

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    expect(wrapper.find("textarea").attributes("placeholder")).toBe("继续追问（Enter 发送，Shift+Enter 换行）");

    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2, m3], 200));
    await wrapper.find("textarea").setValue("继续问粉彩");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(wrapper.find("textarea").attributes("disabled")).toBeDefined();
    expect(wrapper.find(".bottom-composer .send-btn").attributes("disabled")).toBeDefined();
  });

  it("renders citation whitelist fields, degraded marker and hides raw JSON", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花瓷工艺？" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花瓷属于釉下彩。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const text = wrapper.text();
    expect(wrapper.findAll(".knowledge-citation-item")).toHaveLength(1);
    expect(text).toContain("青花瓷传统烧制技艺");
    expect(text).toContain("中国非物质文化遗产网");
    expect(text).toContain("原文档编号：2");
    expect(text).toContain("分块编号：17");
    expect(text).toContain("关键词匹配分 0.4500");
    expect(text).toContain("检索降级");
    expect(text).not.toContain("999");
    expect(text).not.toContain("llm_usage");
    expect(text).not.toContain("tool_output");
    expect(text).not.toContain("secret_field");
  });

  it("shows total=0 empty message without rendering any citation item", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "冷门问题" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "未检索到资料。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(
      makePage(
        [
          makeToolCall({
            tool_output: { total: 0, degraded: false, search_mode: "vector", items: [] },
          }),
        ],
        50,
      ),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    expect(wrapper.findAll(".knowledge-citation-item")).toHaveLength(0);
    expect(wrapper.text()).toContain("本次知识检索未命中相关条目，暂无可引用的原文出处。");
  });

  it("opens the knowledge drawer with chunk_id rather than doc_id and shows content", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花瓷工艺？" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花瓷属于釉下彩。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));
    vi.mocked(knowledgeApi.getDoc).mockResolvedValue({
      doc_id: 17,
      parent_doc_id: 2,
      title: "青花瓷传统烧制技艺",
      content: "这是第17号分块原文",
      craft_type: "ceramic",
      sub_type: "blue_and_white",
      doc_type: "technique",
      source: "中国非物质文化遗产网",
      source_url: null,
      collected_at: null,
      chunk_index: 1,
    });

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const openButton = wrapper.findAll("button").find((button) => button.text().includes("查看原文片段"));
    expect(openButton).toBeDefined();
    await openButton?.trigger("click");
    await flushPromises();

    expect(knowledgeApi.getDoc).toHaveBeenCalledTimes(1);
    expect(vi.mocked(knowledgeApi.getDoc).mock.calls[0][0]).toBe(17);
    expect(vi.mocked(knowledgeApi.getDoc).mock.calls.some((call) => call[0] === 2)).toBe(false);
    expect(pageText(wrapper)).toContain("这是第17号分块原文");
    expect(pageText(wrapper)).toContain("按收录原文如实呈现，未作改写");
    expect(pageText(wrapper)).not.toContain("GET /knowledge");
  });

  it("shows drawer error feedback when getDoc returns 404", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花瓷工艺？" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花瓷属于釉下彩。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));
    vi.mocked(knowledgeApi.getDoc).mockRejectedValue(new ApiError({ status: 404, code: 40401, message: "资源不存在" }));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const openButton = wrapper.findAll("button").find((button) => button.text().includes("查看原文片段"));
    await openButton?.trigger("click");
    await flushPromises();

    expect(pageText(wrapper)).toContain("未找到该知识片段");
  });

  it("guards work report links by role and work status", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const setup = async (role: AuthUser["role"], status: string, workId = 12) => {
      vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
      vi.mocked(agentApi.getSession).mockResolvedValue(session);
      vi.mocked(agentApi.listMessages).mockResolvedValue(
        makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "作品详情" })], 200),
      );
      vi.mocked(agentApi.listToolCalls).mockResolvedValue(
        makePage(
          [
            makeToolCall({
              tool_name: "get_work_detail",
              tool_output: {
                work_id: workId,
                title: "青花山水纹梅瓶",
                craft_type: "ceramic",
                sub_type: "blue_and_white",
                status,
                price_min: 1280,
                price_max: 1680,
              },
            }),
          ],
          50,
        ),
      );
      const mounted = await mountPage(role);
      await mounted.wrapper.find("button.session-item").trigger("click");
      await flushPromises();
      return mounted;
    };

    const draft = await setup("inheritor", "draft");
    expect(draft.wrapper.find('a[href="/works/12/report"]').exists()).toBe(false);
    expect(draft.wrapper.text()).toContain("青花山水纹梅瓶");

    const analyzed = await setup("inheritor", "analyzed");
    expect(analyzed.wrapper.find('a[href="/works/12/report"]').exists()).toBe(true);

    const buyer = await setup("buyer", "analyzed");
    expect(buyer.wrapper.find('a[href="/works/12/report"]').exists()).toBe(false);
  });

  it("shows a clear quota error alert when createSession returns 42901", async () => {
    vi.mocked(agentApi.createSession).mockRejectedValue(
      new ApiError({ status: 429, code: 42901, message: "高成本任务配额已用尽，请稍后再试" }),
    );
    const { wrapper } = await mountPage();
    await wrapper.find("textarea").setValue("配额问题");
    await nextTick();
    await wrapper.find(".empty-composer .send-btn").trigger("click");
    await flushPromises();

    const alert = wrapper.find(".el-alert--error");
    expect(alert.exists()).toBe(true);
    expect(alert.attributes("role")).toBe("alert");
    expect(alert.text()).toContain("配额");
    expect(alert.text()).toContain("上限");
  });

  it("smooths 40903 into an info note without duplicate user bubbles", async () => {
    const oldSession = makeSession({ session_id: 10, status: "completed" });
    const newSession = makeSession({ session_id: 99, status: "active" });
    const oldMessages = [
      makeMessage({ session_id: 10, message_id: 1, sequence: 1, sender: "user", content: "旧问题" }),
      makeMessage({ session_id: 10, message_id: 2, sequence: 2, sender: "agent", content: "旧回答" }),
    ];
    const newUserMessage = makeMessage({
      session_id: 99,
      message_id: 5,
      sequence: 1,
      sender: "user",
      content: "继续问粉彩",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([oldSession], 20));
    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) =>
      Promise.resolve(sessionId === 99 ? newSession : oldSession),
    );
    vi.mocked(agentApi.listMessages).mockImplementation((sessionId: number) =>
      Promise.resolve(makePage(sessionId === 99 ? [newUserMessage] : oldMessages, 200)),
    );
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(
      new ApiError({ status: 409, code: 40903, message: "仅 active 会话可发送消息" }),
    );
    vi.mocked(agentApi.createSession).mockResolvedValue(newSession);

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("textarea").setValue("继续问粉彩");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();
    await flushPromises();

    expect(wrapper.text()).toContain("已为您另启新对话继续追问，原对话记录已保留");
    const infoBanner = wrapper.find(".chat-info-banner");
    expect(infoBanner.exists()).toBe(true);
    expect(infoBanner.classes()).toContain("el-alert--info");
    expect(infoBanner.attributes("role")).toBe("note");
    expect(wrapper.find(".el-alert--error").exists()).toBe(false);
    const userBubbles = wrapper.findAll('[data-sender="user"]').filter((el) => el.text().includes("继续问粉彩"));
    expect(userBubbles).toHaveLength(1);
    expect(agentApi.sendMessage).toHaveBeenCalledTimes(1);
    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
  });

  it("guards IME Enter with isComposing and keyCode 229, allows Shift+Enter and sends on plain Enter", async () => {
    vi.mocked(agentApi.createSession).mockResolvedValue(makeSession({ session_id: 10, status: "active" }));
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花瓷与粉彩区别" })], 200),
    );
    const { wrapper } = await mountPage();
    const textarea = wrapper.find("textarea");
    await textarea.setValue("青花瓷与粉彩区别");
    await nextTick();
    const element = textarea.element as HTMLTextAreaElement;

    const e1 = makeEnterEvent({ keyCode: 13, isComposing: true });
    expect(e1.isComposing).toBe(true);
    element.dispatchEvent(e1);
    await flushPromises();
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
    expect(e1.defaultPrevented).toBe(true);
    expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe("青花瓷与粉彩区别");

    const e2 = makeEnterEvent({ keyCode: 229, isComposing: false });
    expect(e2.keyCode).toBe(229);
    element.dispatchEvent(e2);
    await flushPromises();
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
    expect(e2.defaultPrevented).toBe(true);
    expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe("青花瓷与粉彩区别");

    const e3 = makeEnterEvent({ keyCode: 13, shiftKey: true });
    element.dispatchEvent(e3);
    await flushPromises();
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
    expect(e3.defaultPrevented).toBe(false);
    expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe("青花瓷与粉彩区别");

    const e4 = makeEnterEvent({ keyCode: 13, isComposing: false });
    expect(e4.keyCode).toBe(13);
    element.dispatchEvent(e4);
    await flushPromises();
    expect(e4.defaultPrevented).toBe(true);
    expect(agentApi.createSession).toHaveBeenCalledTimes(1);
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
  });

  it("keeps one polite live region and excludes progress bar from live regions", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active", progress: 0.4 });
    const completedSession = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const userMessage = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "等待中的提问" });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "已完成的回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([activeSession], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage], 200));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(1);

    const progressbar = wrapper.find('[role="progressbar"]');
    expect(progressbar.exists()).toBe(true);
    expect(progressbar.attributes("aria-valuemin")).toBe("0");
    expect(progressbar.attributes("aria-valuemax")).toBe("100");
    const valueNow = Number(progressbar.attributes("aria-valuenow"));
    expect(Number.isInteger(valueNow)).toBe(true);
    expect(valueNow).toBeGreaterThanOrEqual(0);
    expect(valueNow).toBeLessThanOrEqual(100);
    expect(progressbar.element.closest('[role="status"], [aria-live="polite"]')).toBeNull();

    const liveRegions = wrapper.findAll(".chat-live-region");
    expect(liveRegions).toHaveLength(1);
    expect(liveRegions[0].attributes("role")).toBe("status");
    expect(liveRegions[0].attributes("aria-live")).toBe("polite");

    vi.mocked(agentApi.getSession).mockResolvedValue(completedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    ws.emitMessage({ type: "completed", sequence: 5 });
    await flushPromises();
    await flushPromises();

    const liveAfter = wrapper.find(".chat-live-region");
    expect(liveAfter.attributes("role")).toBe("status");
    expect(liveAfter.attributes("aria-live")).toBe("polite");
    expect(liveAfter.text()).toBe("本轮 AI 回复已完成，可继续提问。");
  });

  it("does not update polite announcement when the knowledge drawer is open", async () => {
    const activeSession = makeSession({ session_id: 10, status: "active", progress: 0.4 });
    const completedSession = makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 });
    const messages = [
      makeMessage({
        message_id: 1,
        sequence: 1,
        sender: "user",
        content: "第一问",
        created_at: "2026-12-27T10:00:00Z",
      }),
      makeMessage({
        message_id: 2,
        sequence: 2,
        sender: "agent",
        content: "第一答",
        created_at: "2026-12-27T10:00:05Z",
      }),
      makeMessage({
        message_id: 3,
        sequence: 3,
        sender: "user",
        content: "等待回复的追问",
        created_at: "2026-12-27T10:00:10Z",
      }),
    ];
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([activeSession], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage(messages, 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));
    vi.mocked(knowledgeApi.getDoc).mockResolvedValue({
      doc_id: 17,
      parent_doc_id: 2,
      title: "青花瓷传统烧制技艺",
      content: "这是第17号分块原文",
      craft_type: "ceramic",
      sub_type: "blue_and_white",
      doc_type: "technique",
      source: "中国非物质文化遗产网",
      source_url: null,
      collected_at: null,
      chunk_index: 1,
    });

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const openButton = wrapper.findAll("button").find((button) => button.text().includes("查看原文片段"));
    expect(openButton).toBeDefined();
    await openButton?.trigger("click");
    await flushPromises();
    expect(pageText(wrapper)).toContain("这是第17号分块原文");

    vi.mocked(agentApi.getSession).mockResolvedValue(completedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage(
        [
          ...messages,
          makeMessage({
            message_id: 4,
            sequence: 4,
            sender: "agent",
            content: "第二答",
            created_at: "2026-12-27T10:00:20Z",
          }),
        ],
        200,
      ),
    );
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    ws.emitMessage({ type: "completed", sequence: 5 });
    await flushPromises();
    await flushPromises();

    expect(wrapper.find(".chat-live-region").text()).not.toBe("本轮 AI 回复已完成，可继续提问。");
  });

  it("exposes native button contracts, unique aria-current and stable test ids", async () => {
    const s1 = makeSession({ session_id: 10, status: "completed" });
    const s2 = makeSession({ session_id: 11, status: "completed", last_message_preview: "另一个会话" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1, s2], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "问题" })], 200),
    );

    const { wrapper } = await mountPage();
    expect(wrapper.find('[data-testid="ai-assistant-root"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="chat-session-sidebar"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="chat-main-panel"]').exists()).toBe(true);

    const presetButtons = wrapper.findAll("button.preset-question-btn");
    expect(presetButtons.length).toBeGreaterThan(0);
    for (const button of presetButtons) {
      expect(button.element.tagName).toBe("BUTTON");
      expect(button.attributes("type")).toBe("button");
    }

    const sessionButtons = wrapper.findAll("button.session-item");
    expect(sessionButtons).toHaveLength(2);
    expect(wrapper.findAll("button.session-item button")).toHaveLength(0);
    expect(wrapper.findAll("button.session-rename-btn")).toHaveLength(0);
    const renameIconButtons = wrapper.findAll("button.session-rename-icon-btn");
    expect(renameIconButtons).toHaveLength(2);
    for (const renameButton of renameIconButtons) {
      expect(renameButton.element.tagName).toBe("BUTTON");
      expect(renameButton.attributes("type")).toBe("button");
      expect(renameButton.attributes("aria-label")).toBe("重命名会话");
      expect(renameButton.attributes("title")).toBe("重命名对话");
      expect(renameButton.find("svg").exists()).toBe(true);
      expect(renameButton.element.parentElement?.classList.contains("session-item-row")).toBe(true);
      expect(renameButton.element.parentElement?.querySelector("button.session-item")).not.toBeNull();
    }
    const newChatButton = wrapper.find("button.btn-new");
    expect(newChatButton.text().trim()).toBe("新建对话");
    expect(newChatButton.text()).not.toContain("+");
    expect(newChatButton.findAll("svg")).toHaveLength(1);
    await sessionButtons[0].trigger("click");
    await flushPromises();

    const topRenameButton = wrapper.find("button.rename-session-top-btn");
    expect(topRenameButton.exists()).toBe(true);
    expect(topRenameButton.text()).toBe("重命名");
    expect(wrapper.find("button.session-rename-btn").exists()).toBe(false);
    const activeSessionButtons = wrapper
      .findAll("button.session-item")
      .filter((button) => button.attributes("aria-current") === "true");
    expect(activeSessionButtons).toHaveLength(1);
    expect(
      wrapper.findAll("button.session-item").filter((b) => b.attributes("aria-current") === undefined),
    ).toHaveLength(1);
  });

  it("renders agent rich text with escaped HTML and bold/list blocks only", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const userMessage = makeMessage({
      message_id: 1,
      sequence: 1,
      sender: "user",
      content: "请介绍工艺要点",
      created_at: "2026-12-27T10:00:00Z",
    });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "**加粗重点** 与 <script>alert(1)</script><b>粗</b>\n- 第一项\n- 第二项",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    expect(wrapper.findAll(".chat-message-item")).toHaveLength(2);
    for (const item of wrapper.findAll(".chat-message-item")) {
      expect(item.findAll(".chat-bubble-text")).toHaveLength(1);
    }
    const bubble = wrapper.find('.chat-message-item[data-sender="agent"] .chat-bubble-text');
    expect(bubble.exists()).toBe(true);
    expect(bubble.classes()).toContain("chat-md-body");
    expect(bubble.find("strong").exists()).toBe(true);
    expect(bubble.find("strong").text()).toContain("加粗重点");
    expect(bubble.text()).not.toContain("**");
    expect(bubble.find("script").exists()).toBe(false);
    expect(bubble.find("b").exists()).toBe(false);
    expect(bubble.find("img").exists()).toBe(false);
    expect(bubble.text()).toContain("<script>alert(1)</script><b>粗</b>");
    expect(bubble.findAll("ul.chat-md-list li").map((item) => item.text())).toEqual(["第一项", "第二项"]);
  });

  it("scrolls the chat container to the bottom after selecting a session", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const messages = [
      makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" }),
      makeMessage({
        message_id: 2,
        sequence: 2,
        sender: "agent",
        content: "第一答",
        created_at: "2026-12-27T10:00:05Z",
      }),
    ];
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage(messages, 200));

    const originalDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollHeight");
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
      configurable: true,
      get: () => 1600,
    });
    try {
      const { wrapper } = await mountPage();
      await wrapper.find("button.session-item").trigger("click");
      await flushPromises();
      await nextTick();
      const scrollContainer = wrapper.find(".chat-scroll").element as HTMLElement;
      expect(scrollContainer.scrollTop).toBe(1600);
    } finally {
      if (originalDescriptor) {
        Object.defineProperty(HTMLElement.prototype, "scrollHeight", originalDescriptor);
      } else {
        delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      }
    }
  });

  it("shows the similarity disclaimer once for a tool call with multiple citations", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const userMessage = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花分水？" });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花分水需结合料水比例与运笔节奏。",
      created_at: "2026-12-27T10:00:05Z",
    });
    const items = [0.86, 0.79, 0.61].map((similarity, index) => ({
      doc_id: 100 + index,
      chunk_id: 200 + index,
      title: `引用片段 ${index + 1}`,
      source: `来源 ${index + 1}`,
      snippet: `摘要 ${index + 1}`,
      similarity,
      search_mode: "vector",
    }));
    const toolCall = searchToolCall({
      tool_output: {
        total: 3,
        degraded: false,
        search_mode: "vector",
        items,
        results: items,
      },
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([toolCall], 50));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    expect(wrapper.findAll(".knowledge-citation-item")).toHaveLength(3);
    expect(wrapper.findAll(".ref-score-note--global")).toHaveLength(1);
    expect(wrapper.findAll(".ref-score-note")).toHaveLength(1);
    expect(wrapper.text().split("相似度分值仅反映文本相关程度，不代表回答准确性的保证。").length - 1).toBe(1);
  });

  it("renames a session through the server API and updates only the matching title after success", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    const s2 = makeSession({
      session_id: 11,
      title: null,
      status: "completed",
      last_message_preview: "请问一下，帮我介绍苏绣的历史渊源",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1, s2], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);
    vi.mocked(agentApi.updateSessionTitle).mockResolvedValue(
      makeSession({ session_id: 10, title: "青花粉彩专题对谈", status: "completed" }),
    );

    const { wrapper } = await mountPage();
    expect(wrapper.findAll("button.session-item .session-title-text").map((el) => el.text())).toEqual([
      "旧会话标题",
      "苏绣的历史渊源",
    ]);

    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("button.rename-session-top-btn").trigger("click");
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(true);
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true);
    const input = wrapper.find(".session-rename-input input");
    expect(input.exists()).toBe(true);
    expect((input.element as HTMLInputElement).value).toBe("旧会话标题");
    await input.setValue("青花粉彩专题对谈");
    await nextTick();
    await wrapper.find("button.rename-confirm-btn").trigger("click");
    await flushPromises();

    expect(agentApi.updateSessionTitle).toHaveBeenCalledTimes(1);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledWith(10, "青花粉彩专题对谈");
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(false);
    expect(wrapper.findAll("button.session-item .session-title-text").map((el) => el.text())).toEqual([
      "青花粉彩专题对谈",
      "苏绣的历史渊源",
    ]);
    expect(wrapper.find(".ctx-name").text()).toBe("青花粉彩专题对谈");
    expect(wrapper.findAll("button.session-item")).toHaveLength(2);
  });

  it("opens the rename modal from the top toolbar entry and cancels without calling the API", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("button.rename-session-top-btn").trigger("click");
    await nextTick();

    const modal = wrapper.find(".rename-modal-backdrop");
    expect(modal.exists()).toBe(true);
    expect(modal.find('.chat-modal-card[role="dialog"]').exists()).toBe(true);
    expect(modal.find("#rename-modal-title").text()).toBe("重命名对话");
    expect(modal.text()).toContain("保存后将同步到服务端");
    expect((modal.find(".session-rename-input input").element as HTMLInputElement).value).toBe("旧会话标题");

    await modal.find("button.rename-cancel-btn").trigger("click");
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(false);
    expect(agentApi.updateSessionTitle).not.toHaveBeenCalled();
  });

  it("keeps the old title and shows a non-destructive error when the server rename fails", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1], 20));
    vi.mocked(agentApi.updateSessionTitle).mockRejectedValue(
      new ApiError({ status: 500, code: 50000, message: "服务异常" }),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-rename-icon-btn").trigger("click");
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(true);
    await wrapper.find(".session-rename-input input").setValue("不会保存的标题");
    await nextTick();
    await wrapper.find("button.rename-confirm-btn").trigger("click");
    await flushPromises();

    expect(agentApi.updateSessionTitle).toHaveBeenCalledTimes(1);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledWith(10, "不会保存的标题");
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(true);
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true);
    expect(wrapper.find(".rename-error-text").text()).toBe("标题保存失败，请稍后重试");
    expect(wrapper.find("button.session-item .session-title-text").text()).toBe("旧会话标题");
  });

  it("guards rename Enter during IME composition and submits once on plain Enter", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1], 20));
    vi.mocked(agentApi.updateSessionTitle).mockResolvedValue(
      makeSession({ session_id: 10, title: "重命名草稿", status: "completed" }),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-rename-icon-btn").trigger("click");
    await nextTick();
    const inputWrapper = wrapper.find(".session-rename-input input");
    await inputWrapper.setValue("重命名草稿");
    await nextTick();
    const inputEl = inputWrapper.element as HTMLInputElement;

    const composing = makeEnterEvent({ keyCode: 13, isComposing: true });
    inputEl.dispatchEvent(composing);
    await flushPromises();
    expect(composing.defaultPrevented).toBe(true);
    expect(agentApi.updateSessionTitle).not.toHaveBeenCalled();

    const ime229 = makeEnterEvent({ keyCode: 229, isComposing: false });
    inputEl.dispatchEvent(ime229);
    await flushPromises();
    expect(ime229.defaultPrevented).toBe(true);
    expect(agentApi.updateSessionTitle).not.toHaveBeenCalled();

    const shiftEnter = makeEnterEvent({ keyCode: 13, shiftKey: true });
    inputEl.dispatchEvent(shiftEnter);
    await flushPromises();
    expect(shiftEnter.defaultPrevented).toBe(false);
    expect(agentApi.updateSessionTitle).not.toHaveBeenCalled();

    const normalEnter = makeEnterEvent({ keyCode: 13, isComposing: false });
    inputEl.dispatchEvent(normalEnter);
    await flushPromises();
    expect(normalEnter.defaultPrevented).toBe(true);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledTimes(1);
    expect(agentApi.updateSessionTitle).toHaveBeenCalledWith(10, "重命名草稿");
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(false);
  });

  it("offers three prompt playbook templates that fill the draft without sending", async () => {
    const { wrapper } = await mountPage();
    expect(wrapper.text()).toContain("结构化提问框架（填入后可修改再发送）");
    const cards = wrapper.findAll("button.prompt-playbook-card");
    expect(cards).toHaveLength(3);
    for (const card of cards) {
      expect(card.element.tagName).toBe("BUTTON");
      expect(card.attributes("type")).toBe("button");
      expect(card.attributes("title")).toBe("将模板填入输入框");
    }
    expect(wrapper.findAll("button.preset-question-btn")).toHaveLength(3);

    await cards[0].trigger("click");
    await nextTick();
    const expected =
      "请对比青花瓷与粉彩瓷在【原料与呈色机理】【核心工序】【烧成温度与气氛】【典型纹样与审美特征】四个方面的差异，分点简述，并检索知识库附上对应文献出处。";
    const textarea = wrapper.find("textarea").element as HTMLTextAreaElement;
    expect(textarea.value).toBe(expected);
    expect(document.activeElement).toBe(textarea);
    expect(agentApi.createSession).not.toHaveBeenCalled();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
  });

  it("inserts a citation follow-up prompt without sending or opening the knowledge drawer", async () => {
    const session = makeSession({ session_id: 10, status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "青花瓷工艺？" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花瓷属于釉下彩。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const followupButton = wrapper.find(".knowledge-citation-item button.cite-followup-btn");
    expect(followupButton.exists()).toBe(true);
    expect(followupButton.text()).toBe("就此出处追问");
    await followupButton.trigger("click");
    await nextTick();
    const textareaWrapper = wrapper.find("textarea");
    const textarea = textareaWrapper.element as HTMLTextAreaElement;
    expect(textarea.value).toBe("请结合《青花瓷传统烧制技艺》中的相关记载，进一步说明：");
    expect(document.activeElement).toBe(textarea);
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
    expect(knowledgeApi.getDoc).not.toHaveBeenCalled();

    await textareaWrapper.setValue("已有草稿");
    await nextTick();
    await followupButton.trigger("click");
    await nextTick();
    expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
      "已有草稿\n接着想了解《青花瓷传统烧制技艺》：",
    );
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
    expect(knowledgeApi.getDoc).not.toHaveBeenCalled();
  });

  it("exports the selected session as Markdown only after confirmation in the export modal", async () => {
    const session = makeSession({
      session_id: 10,
      title: "青花瓷/粉彩瓷:工艺",
      status: "completed",
    });
    const userMessage = makeMessage({
      message_id: 1,
      sequence: 1,
      sender: "user",
      content: "青花瓷与粉彩瓷区别？",
    });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "青花瓷为釉下彩，粉彩为釉上彩。",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));
    vi.mocked(agentApi.listToolCalls).mockResolvedValue(makePage([searchToolCall()], 50));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const createObjectUrl = vi.fn<typeof URL.createObjectURL>().mockReturnValue("blob:mock");
    const revokeObjectUrl = vi.fn<typeof URL.revokeObjectURL>();
    const originalCreateDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
    const originalRevokeDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
    Object.defineProperty(URL, "createObjectURL", { configurable: true, writable: true, value: createObjectUrl });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, writable: true, value: revokeObjectUrl });
    let downloadedName = "";
    let downloadedHref = "";
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloadedName = this.download;
      downloadedHref = this.href;
    });
    const businessCallsBefore = {
      createSession: vi.mocked(agentApi.createSession).mock.calls.length,
      sendMessage: vi.mocked(agentApi.sendMessage).mock.calls.length,
      listSessions: vi.mocked(agentApi.listSessions).mock.calls.length,
      getSession: vi.mocked(agentApi.getSession).mock.calls.length,
      listMessages: vi.mocked(agentApi.listMessages).mock.calls.length,
      listToolCalls: vi.mocked(agentApi.listToolCalls).mock.calls.length,
    };
    try {
      const exportButton = wrapper.find("button.export-chat-btn");
      expect(exportButton.exists()).toBe(true);
      expect(exportButton.text()).toBe("导出问答");
      expect(exportButton.attributes("disabled")).toBeUndefined();

      await exportButton.trigger("click");
      await nextTick();
      const exportModal = wrapper.find(".export-modal");
      expect(exportModal.exists()).toBe(true);
      expect(exportModal.attributes("role")).toBe("dialog");
      expect(exportModal.attributes("aria-modal")).toBe("true");
      expect(exportModal.text()).toContain("导出问答记录");
      expect(exportModal.text()).toContain("导出格式：Markdown（.md）");
      expect(exportModal.text()).toContain("消息条数：2 条");
      expect(exportModal.text()).toContain("引用来源：1 条");
      expect(exportModal.text()).toContain("预计文件名：青花瓷-粉彩瓷-工艺-对话记录.md");
      expect(createObjectUrl).not.toHaveBeenCalled();
      expect(clickSpy).not.toHaveBeenCalled();

      await wrapper.find("button.export-cancel-btn").trigger("click");
      await nextTick();
      expect(wrapper.find(".export-modal").exists()).toBe(false);
      expect(createObjectUrl).not.toHaveBeenCalled();
      expect(clickSpy).not.toHaveBeenCalled();

      await exportButton.trigger("click");
      await nextTick();
      expect(wrapper.find(".export-modal").exists()).toBe(true);
      expect(createObjectUrl).not.toHaveBeenCalled();

      await wrapper.find("button.export-confirm-btn").trigger("click");
      await flushPromises();

      expect(createObjectUrl).toHaveBeenCalledTimes(1);
      expect(revokeObjectUrl).toHaveBeenCalledTimes(1);
      expect(revokeObjectUrl).toHaveBeenCalledWith("blob:mock");
      expect(clickSpy).toHaveBeenCalledTimes(1);
      expect(downloadedHref).toBe("blob:mock");
      expect(downloadedName).toBe("青花瓷-粉彩瓷-工艺-对话记录.md");
      expect(wrapper.find(".export-modal").exists()).toBe(false);
      const blob = createObjectUrl.mock.calls[0][0] as Blob;
      expect(blob.type).toBe("text/markdown;charset=utf-8");
      const text = await blob.text();
      expect(text).toContain("# 青花瓷/粉彩瓷:工艺");
      expect(text).toContain("## 提问");
      expect(text).toContain("## 回答");
      expect(text).toContain("- 《青花瓷传统烧制技艺》");
      expect(vi.mocked(agentApi.createSession).mock.calls.length).toBe(businessCallsBefore.createSession);
      expect(vi.mocked(agentApi.sendMessage).mock.calls.length).toBe(businessCallsBefore.sendMessage);
      expect(vi.mocked(agentApi.listSessions).mock.calls.length).toBe(businessCallsBefore.listSessions);
      expect(vi.mocked(agentApi.getSession).mock.calls.length).toBe(businessCallsBefore.getSession);
      expect(vi.mocked(agentApi.listMessages).mock.calls.length).toBe(businessCallsBefore.listMessages);
      expect(vi.mocked(agentApi.listToolCalls).mock.calls.length).toBe(businessCallsBefore.listToolCalls);
    } finally {
      clickSpy.mockRestore();
      if (originalCreateDescriptor) {
        Object.defineProperty(URL, "createObjectURL", originalCreateDescriptor);
      } else {
        delete (URL as unknown as Record<string, unknown>).createObjectURL;
      }
      if (originalRevokeDescriptor) {
        Object.defineProperty(URL, "revokeObjectURL", originalRevokeDescriptor);
      } else {
        delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
      }
    }
  });

  it("shows a total note for a single page and renders real pagination only when multiple pages exist", async () => {
    const singleSessions = Array.from({ length: 9 }, (_, index) =>
      makeSession({
        session_id: 200 + index,
        title: `单页会话 ${index + 1}`,
        last_message_preview: `问题 ${index + 1}`,
      }),
    );
    vi.mocked(agentApi.listSessions).mockResolvedValue({
      items: singleSessions,
      page: 1,
      page_size: 20,
      total: 9,
      total_pages: 1,
    });

    const { wrapper } = await mountPage();
    expect(wrapper.find(".el-pagination").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("第 1 页");
    const totalNote = wrapper.find(".session-total-note");
    expect(totalNote.exists()).toBe(true);
    expect(totalNote.text()).toContain("共 9 条会话");
    expect(wrapper.findAll("button.session-item")).toHaveLength(9);

    const multiItems = Array.from({ length: 20 }, (_, index) =>
      makeSession({
        session_id: 300 + index,
        title: `多页会话 ${index + 1}`,
        last_message_preview: `问题 ${index + 1}`,
      }),
    );
    vi.mocked(agentApi.listSessions).mockResolvedValue({
      items: multiItems,
      page: 1,
      page_size: 20,
      total: 45,
      total_pages: 3,
    });
    const { wrapper: multiWrapper } = await mountPage();
    expect(multiWrapper.find(".el-pagination").exists()).toBe(true);
    expect(multiWrapper.find(".session-page-indicator").text()).toBe("第 1 / 3 页");
    expect(multiWrapper.find(".session-total-note").exists()).toBe(false);
  });

  it("does not use a meaningless status preview as a title and refines old session titles from the first question", async () => {
    const oldSession = makeSession({
      session_id: 77,
      title: null,
      last_message_preview: "已完成",
      status: "completed",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([oldSession], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(oldSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage(
        [
          makeMessage({
            session_id: 77,
            message_id: 1,
            sequence: 1,
            sender: "user",
            content: "请问一下，帮我介绍青花瓷的釉下彩工艺特点",
          }),
          makeMessage({
            session_id: 77,
            message_id: 2,
            sequence: 2,
            sender: "agent",
            content: "青花瓷属于釉下彩。",
            created_at: "2026-12-27T10:00:05Z",
          }),
        ],
        200,
      ),
    );

    const { wrapper } = await mountPage();
    const titleBefore = wrapper.find("button.session-item .session-title-text");
    expect(titleBefore.text()).toBe("历史对话 · 编号 77");
    expect(titleBefore.text()).not.toContain("已完成");

    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const titleAfter = wrapper.find("button.session-item .session-title-text").text();
    expect(titleAfter).toContain("青花瓷");
    expect(titleAfter).not.toContain("帮我介绍");
    expect(titleAfter).not.toBe("已完成");
    expect(wrapper.find(".ctx-name").text()).toBe(titleAfter);
    expect(agentApi.updateSessionTitle).not.toHaveBeenCalled();
  });

  it("disables the export button when the selected session has no messages", async () => {
    const session = makeSession({ session_id: 10, status: "completed", title: "空会话" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const button = wrapper.find("button.export-chat-btn");
    expect(button.exists()).toBe(true);
    expect(button.attributes("disabled")).toBeDefined();
    await button.trigger("click");
    await flushPromises();
    expect(agentApi.sendMessage).not.toHaveBeenCalled();
  });

  it("unlocks the composer after refreshCurrent fails and keeps both recovery actions", async () => {
    const active = makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0.4 });
    const userMessage = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "等待回复" });
    const agentMessage = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "最终回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([active], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(active);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage], 200));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    expect((wrapper.find(".bottom-composer textarea").element as HTMLTextAreaElement).disabled).toBe(true);

    vi.mocked(agentApi.getSession).mockRejectedValueOnce(
      new ApiError({ status: 500, code: 50000, message: "服务异常" }),
    );
    const refreshButton = wrapper
      .findAll(".reply-status-foot button")
      .find((button) => button.text().includes("刷新状态"));
    expect(refreshButton).toBeDefined();
    await refreshButton?.trigger("click");
    await flushPromises();

    const textarea = wrapper.find(".bottom-composer textarea").element as HTMLTextAreaElement;
    expect(textarea.disabled).toBe(false);
    expect(wrapper.text()).toContain("未能获取最新进度，您可以重新获取状态或继续输入提问");
    const actionTexts = wrapper.findAll(".chat-banner-actions button").map((button) => button.text());
    expect(actionTexts.some((text) => text.includes("重新获取状态"))).toBe(true);
    expect(actionTexts.some((text) => text.includes("开启新对话继续"))).toBe(true);

    vi.mocked(agentApi.getSession).mockResolvedValue(
      makeSession({ session_id: 10, status: "completed", phase: "completed", progress: 1 }),
    );
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([userMessage, agentMessage], 200));
    const recoverButton = wrapper
      .findAll(".chat-banner-actions button")
      .find((button) => button.text().includes("重新获取状态"));
    await recoverButton?.trigger("click");
    await flushPromises();
    expect((wrapper.find(".bottom-composer textarea").element as HTMLTextAreaElement).disabled).toBe(false);
    expect(wrapper.text()).not.toContain("未能获取最新进度");
  });

  it("explains draft differences beside retry and preserves the edited draft after retrying the old message", async () => {
    const session = makeSession({ session_id: 10, title: "会话标题", status: "completed" });
    const oldUser = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" });
    const oldAgent = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "旧回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    const newUser = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "旧问题" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent], 200));
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(new Error("网络错误"));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const textareaWrapper = wrapper.find(".bottom-composer textarea");
    await textareaWrapper.setValue("旧问题");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();

    await textareaWrapper.setValue("新草稿");
    await nextTick();
    const hint = wrapper.find(".retry-draft-hint");
    expect(hint.exists()).toBe(true);
    expect(hint.text()).toContain("输入框已有新草稿：重发上次提问成功后仍会为您保留当前草稿，也可改发当前输入。");
    expect(hint.text()).toContain("旧问题");
    expect(wrapper.find("button.send-current-draft-btn").text()).toBe("发送当前输入的新草稿");

    vi.mocked(agentApi.sendMessage).mockResolvedValueOnce({
      message: newUser,
      session: makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0.1 }),
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent, newUser], 200));
    const retryButton = wrapper.findAll("button").find((button) => button.text().includes("重试上次提问"));
    expect(retryButton).toBeDefined();
    await retryButton?.trigger("click");
    await flushPromises();
    await flushPromises();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(2);
    expect(vi.mocked(agentApi.sendMessage).mock.calls[1][1]).toEqual({ message: "旧问题" });
    expect((wrapper.find(".bottom-composer textarea").element as HTMLTextAreaElement).value).toBe("新草稿");
    expect(wrapper.find(".chat-info-banner").text()).toContain("上次提问已重新发送，您的新草稿已为您保留");
  });

  it("sends the edited draft from the retry banner with a new idempotency key", async () => {
    const session = makeSession({ session_id: 10, title: "会话标题", status: "completed" });
    const oldUser = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "旧问题" });
    const oldAgent = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "旧回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    const newUser = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "新草稿" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent], 200));
    vi.mocked(agentApi.sendMessage).mockRejectedValueOnce(new Error("网络错误"));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    const textareaWrapper = wrapper.find(".bottom-composer textarea");
    await textareaWrapper.setValue("旧问题");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();
    await textareaWrapper.setValue("新草稿");
    await nextTick();

    vi.mocked(agentApi.sendMessage).mockResolvedValueOnce({
      message: newUser,
      session: makeSession({ session_id: 10, status: "active", phase: "generating", progress: 0.1 }),
    });
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([oldUser, oldAgent, newUser], 200));
    await wrapper.find("button.send-current-draft-btn").trigger("click");
    await flushPromises();
    await flushPromises();

    expect(agentApi.sendMessage).toHaveBeenCalledTimes(2);
    expect(vi.mocked(agentApi.sendMessage).mock.calls[1][1]).toEqual({ message: "新草稿" });
    const firstKey = vi.mocked(agentApi.sendMessage).mock.calls[0][2]?.idempotencyKey;
    const secondKey = vi.mocked(agentApi.sendMessage).mock.calls[1][2]?.idempotencyKey;
    expect(secondKey).toBeTruthy();
    expect(secondKey).not.toBe(firstKey);
    expect((wrapper.find(".bottom-composer textarea").element as HTMLTextAreaElement).value).toBe("");
  });

  it("moves focus into the rename modal, traps Tab, closes on Escape and restores focus", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("button.rename-session-top-btn").trigger("click");
    await nextTick();
    await flushPromises();
    await nextTick();

    const inputEl = wrapper.find(".session-rename-input input").element as HTMLInputElement;
    expect(document.activeElement).toBe(inputEl);

    const confirmEl = wrapper.find("button.rename-confirm-btn").element as HTMLButtonElement;
    confirmEl.focus();
    const tabEvent = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    window.dispatchEvent(tabEvent);
    await nextTick();
    expect(tabEvent.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(inputEl);

    const shiftTabEvent = new KeyboardEvent("keydown", {
      key: "Tab",
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    window.dispatchEvent(shiftTabEvent);
    await nextTick();
    expect(shiftTabEvent.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(confirmEl);

    const escapeEvent = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    window.dispatchEvent(escapeEvent);
    await nextTick();
    await flushPromises();
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(false);
    expect(document.activeElement).toBe(wrapper.find("button.rename-session-top-btn").element);
  });

  it("blocks Escape while rename is saving and removes the modal listener on unmount", async () => {
    const s1 = makeSession({ session_id: 10, title: "旧会话标题", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);
    let resolveRename: ((session: AgentSession) => void) | null = null;
    vi.mocked(agentApi.updateSessionTitle).mockImplementation(
      () =>
        new Promise<AgentSession>((resolve) => {
          resolveRename = resolve;
        }),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("button.rename-session-top-btn").trigger("click");
    await nextTick();
    await flushPromises();
    await nextTick();
    await wrapper.find(".session-rename-input input").setValue("保存中标题");
    await nextTick();
    await wrapper.find("button.rename-confirm-btn").trigger("click");
    await nextTick();

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(true);
    expect(wrapper.find("button.rename-confirm-btn").text()).toContain("保存中…");

    if (resolveRename) {
      (resolveRename as (session: AgentSession) => void)(makeSession({ session_id: 10, title: "保存中标题" }));
    }
    await flushPromises();
    await nextTick();
    expect(wrapper.find(".rename-modal-backdrop").exists()).toBe(false);

    await wrapper.find("button.rename-session-top-btn").trigger("click");
    await nextTick();
    await flushPromises();
    const index = wrappers.indexOf(wrapper);
    if (index >= 0) {
      wrappers.splice(index, 1);
    }
    wrapper.unmount();
    expect(() =>
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })),
    ).not.toThrow();
  });

  it("focuses export cancel, traps Tab, closes on Escape and restores export button focus", async () => {
    const session = makeSession({ session_id: 10, title: "导出会话", status: "completed" });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "问题" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "回答",
      created_at: "2026-12-27T10:00:05Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find("button.export-chat-btn").trigger("click");
    await nextTick();
    await flushPromises();
    await nextTick();

    const cancelEl = wrapper.find("button.export-cancel-btn").element as HTMLButtonElement;
    const confirmEl = wrapper.find("button.export-confirm-btn").element as HTMLButtonElement;
    expect(document.activeElement).toBe(cancelEl);

    confirmEl.focus();
    const tabEvent = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    window.dispatchEvent(tabEvent);
    await nextTick();
    expect(tabEvent.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(cancelEl);

    const escapeEvent = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    window.dispatchEvent(escapeEvent);
    await nextTick();
    await flushPromises();
    await nextTick();
    expect(wrapper.find(".export-modal").exists()).toBe(false);
    expect(document.activeElement).toBe(wrapper.find("button.export-chat-btn").element);
  });

  it("keeps delete icon clicks from selecting the card, focuses cancel, traps Tab and closes with Escape", async () => {
    const s1 = makeSession({ session_id: 10, title: "会话一", status: "completed" });
    const s2 = makeSession({
      session_id: 11,
      title: "会话二",
      status: "completed",
      last_message_preview: "另一条会话",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1, s2], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);

    const { wrapper } = await mountPage();
    const deleteButton = wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]');
    expect(deleteButton.exists()).toBe(true);
    expect(deleteButton.attributes("aria-label")).toBe("删除会话");
    expect(deleteButton.attributes("title")).toBe("删除对话");
    expect(deleteButton.find("svg").exists()).toBe(true);

    await deleteButton.trigger("click");
    await nextTick();
    await flushPromises();
    await nextTick();

    expect(agentApi.getSession).not.toHaveBeenCalled();
    expect(
      wrapper.findAll("button.session-item").filter((button) => button.attributes("aria-current") === "true"),
    ).toHaveLength(0);
    expect(wrapper.find(".delete-modal-backdrop").exists()).toBe(true);
    expect(wrapper.find(".delete-modal").text()).toContain("确认删除对话「会话一」？删除后该对话将从列表中移除。");

    const cancelEl = wrapper.find("button.delete-cancel-btn").element as HTMLButtonElement;
    const confirmEl = wrapper.find("button.delete-confirm-btn").element as HTMLButtonElement;
    expect(document.activeElement).toBe(cancelEl);

    confirmEl.focus();
    const tabEvent = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    window.dispatchEvent(tabEvent);
    await nextTick();
    expect(tabEvent.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(cancelEl);

    const escapeEvent = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    window.dispatchEvent(escapeEvent);
    await nextTick();
    await flushPromises();
    await nextTick();
    expect(wrapper.find(".delete-modal-backdrop").exists()).toBe(false);
    expect(document.activeElement).toBe(deleteButton.element);
    expect(agentApi.deleteSession).not.toHaveBeenCalled();
  });

  it("sends a real DELETE and switches to the next session when deleting the current one", async () => {
    const s1 = makeSession({ session_id: 10, title: "待删会话", status: "completed" });
    const s2 = makeSession({
      session_id: 11,
      title: "保留会话",
      status: "completed",
      last_message_preview: "另一条会话",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1, s2], 20));
    vi.mocked(agentApi.getSession).mockImplementation((sessionId: number) =>
      Promise.resolve(sessionId === 11 ? s2 : s1),
    );
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));
    vi.mocked(agentApi.deleteSession).mockResolvedValue({ session_id: 10, deleted: true });

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]').trigger("click");
    await nextTick();
    await wrapper.find("button.delete-confirm-btn").trigger("click");
    await flushPromises();
    await nextTick();

    expect(agentApi.deleteSession).toHaveBeenCalledTimes(1);
    expect(agentApi.deleteSession).toHaveBeenCalledWith(10);
    expect(ElMessage.success).toHaveBeenCalledWith("对话已删除");
    expect(wrapper.findAll("button.session-item")).toHaveLength(1);
    expect(wrapper.find("button.session-item").text()).toContain("保留会话");
    expect(wrapper.find('.session-item[aria-current="true"]').text()).toContain("保留会话");
    expect(wrapper.text()).toContain("共 1 条会话，已显示全部");
    expect(agentApi.getSession).toHaveBeenCalledWith(11, expect.anything());
    expect(wrapper.find(".delete-modal-backdrop").exists()).toBe(false);
  });

  it("enters a clean new draft and clears session query params when deleting the last session", async () => {
    const session = makeSession({ session_id: 10, title: "唯一会话", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "已有提问" })], 200),
    );
    vi.mocked(agentApi.deleteSession).mockResolvedValue({ session_id: 10, deleted: true });

    const { wrapper, router } = await mountPage("inheritor", "/assistant?session_id=10&tab=chat");
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.session_id).toBe("10");

    await wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]').trigger("click");
    await nextTick();
    await wrapper.find("button.delete-confirm-btn").trigger("click");
    await flushPromises();
    await nextTick();

    expect(agentApi.deleteSession).toHaveBeenCalledWith(10);
    expect(wrapper.findAll("button.session-item")).toHaveLength(0);
    expect(wrapper.find(".ctx-stats").exists()).toBe(false);
    expect(router.currentRoute.value.query.session_id).toBeUndefined();
    expect(router.currentRoute.value.query.tab).toBe("chat");
    expect(wrapper.text()).not.toContain("共 1 条会话");
  });

  it.each([
    { status: 404, message: "会话不存在或已删除" },
    { status: 500, message: "删除会话失败，请稍后重试" },
  ])("keeps the list and current session when DELETE returns $status", async ({ status, message }) => {
    const s1 = makeSession({ session_id: 10, title: "待删会话", status: "completed" });
    const s2 = makeSession({ session_id: 11, title: "另一会话", status: "completed", last_message_preview: "另一条" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([s1, s2], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(s1);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([], 200));
    vi.mocked(agentApi.deleteSession).mockRejectedValue(
      new ApiError({ status, code: status === 404 ? 40401 : 50000, message }),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]').trigger("click");
    await nextTick();
    await wrapper.find("button.delete-confirm-btn").trigger("click");
    await flushPromises();
    await nextTick();

    expect(agentApi.deleteSession).toHaveBeenCalledTimes(1);
    expect(wrapper.find(".delete-modal-backdrop").exists()).toBe(true);
    expect(wrapper.find(".delete-error-text").text()).toContain(message);
    expect(wrapper.findAll("button.session-item")).toHaveLength(2);
    expect(wrapper.find('.session-item[aria-current="true"]').text()).toContain("待删会话");
    expect(wrapper.find("button.delete-confirm-btn").attributes("disabled")).toBeUndefined();
    expect(agentApi.getSession).not.toHaveBeenCalledWith(11, expect.anything());
    expect(ElMessage.success).not.toHaveBeenCalled();
  });

  it("shows the fallback delete failure message for network errors", async () => {
    const session = makeSession({ session_id: 10, title: "待删会话", status: "completed" });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.deleteSession).mockRejectedValue(new Error("Failed to fetch"));

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    await wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]').trigger("click");
    await nextTick();
    await wrapper.find("button.delete-confirm-btn").trigger("click");
    await flushPromises();
    await nextTick();

    expect(wrapper.find(".delete-error-text").text()).toBe("删除失败，请稍后重试");
    expect(wrapper.findAll("button.session-item")).toHaveLength(1);
    expect(wrapper.find('.session-item[aria-current="true"]').exists()).toBe(true);
  });

  it("blocks deleting the current session while a reply is still generating", async () => {
    const activeSession = makeSession({
      session_id: 10,
      title: "生成中会话",
      status: "active",
      phase: "generating",
      progress: 0.4,
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([activeSession], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(activeSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "等待中的提问" })], 200),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    await wrapper.find('button.session-delete-icon-btn[data-session-delete-id="10"]').trigger("click");
    await nextTick();

    expect(ElMessage.warning).toHaveBeenCalledWith("当前对话正在生成回复，请稍候再删除");
    expect(wrapper.find(".delete-modal-backdrop").exists()).toBe(false);
    expect(agentApi.deleteSession).not.toHaveBeenCalled();
    expect(wrapper.find('.session-item[aria-current="true"]').text()).toContain("生成中会话");
  });

  it("removes the internal conversation number while keeping status and cumulative stats", async () => {
    const session = makeSession({
      session_id: 43210,
      title: "会话标题",
      status: "completed",
      total_tokens: 2846,
      total_latency: 16.4,
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([session], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(session);
    vi.mocked(agentApi.listMessages).mockResolvedValue(
      makePage([makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "问题" })], 200),
    );

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();

    const stats = wrapper.find(".ctx-stats");
    expect(wrapper.find(".mono-id").exists()).toBe(false);
    expect(wrapper.html()).not.toContain("对话编号");
    expect(wrapper.text()).not.toContain("对话编号");
    expect(wrapper.text()).not.toContain("43210");
    expect(stats.find(".el-tag").exists()).toBe(true);
    expect(stats.text()).toContain("累计 Tokens：2846 · 累计耗时：16.40 s");
  });

  it("refreshes cumulative tokens and latency in the stats after a reply completes", async () => {
    const oldSession = makeSession({
      session_id: 10,
      title: "统计刷新",
      status: "completed",
      total_tokens: 6607,
      total_latency: 25.49,
    });
    const activeSession = makeSession({
      session_id: 10,
      title: "统计刷新",
      status: "active",
      phase: "generating",
      progress: 0.2,
      total_tokens: 6607,
      total_latency: 25.49,
    });
    const refreshedSession = makeSession({
      session_id: 10,
      title: "统计刷新",
      status: "completed",
      phase: "completed",
      progress: 1,
      total_tokens: 13820,
      total_latency: 51.2,
    });
    const m1 = makeMessage({ message_id: 1, sequence: 1, sender: "user", content: "第一问" });
    const m2 = makeMessage({
      message_id: 2,
      sequence: 2,
      sender: "agent",
      content: "第一答",
      created_at: "2026-12-27T10:00:05Z",
    });
    const m3 = makeMessage({ message_id: 3, sequence: 3, sender: "user", content: "第二问" });
    const m4 = makeMessage({
      message_id: 4,
      sequence: 4,
      sender: "agent",
      content: "第二答",
      created_at: "2026-12-27T10:00:20Z",
    });
    vi.mocked(agentApi.listSessions).mockResolvedValue(makePage([oldSession], 20));
    vi.mocked(agentApi.getSession).mockResolvedValue(oldSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2], 200));
    vi.mocked(agentApi.sendMessage).mockResolvedValue({ message: m3, session: activeSession });

    const { wrapper } = await mountPage();
    await wrapper.find("button.session-item").trigger("click");
    await flushPromises();
    expect(wrapper.find(".ctx-stats").text()).toContain("累计 Tokens：6607 · 累计耗时：25.49 s");

    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2, m3], 200));
    await wrapper.find(".bottom-composer textarea").setValue("第二问");
    await nextTick();
    await wrapper.find(".bottom-composer .send-btn").trigger("click");
    await flushPromises();
    await flushPromises();

    vi.mocked(agentApi.getSession).mockResolvedValue(refreshedSession);
    vi.mocked(agentApi.listMessages).mockResolvedValue(makePage([m1, m2, m3, m4], 200));
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    ws.emitMessage({ type: "completed", sequence: 5 });
    await flushPromises();
    await flushPromises();
    await nextTick();

    expect(agentApi.getSession).toHaveBeenCalledWith(10, expect.anything());
    expect(wrapper.find(".ctx-stats").text()).toContain("累计 Tokens：13820 · 累计耗时：51.20 s");
    expect(wrapper.find(".ctx-stats").text()).not.toContain("6607");
    expect(wrapper.find(".chat-live-region").text()).toBe("本轮 AI 回复已完成，可继续提问。");
  });

  it("positions a long completed answer using the pending question anchor instead of forcing bottom", async () => {
    const { wrapper, container, complete, restoreGeometry } = await preparePendingReply({
      answerContent: LONG_ANSWER_14_PARAGRAPHS,
      answerHeight: 1400,
      questionRelativeTop: -700,
    });
    try {
      const question = wrapper.find('.chat-message-item[data-message-id="3"]');
      expect(question.exists()).toBe(true);
      expect(question.attributes("data-sender")).toBe("user");
      container.scrollTop = 1600;
      await complete();

      expect(wrapper.find('.chat-message-item[data-message-id="4"]').exists()).toBe(true);
      expect(container.scrollTop).toBe(884);
      expect(container.scrollTop).toBeLessThan(1600);
      expect(container.scrollTop).toBeGreaterThanOrEqual(0);
      expect(wrapper.find(".reply-status-card").exists()).toBe(false);
      expect(wrapper.find(".chat-live-region").text()).toBe("本轮 AI 回复已完成，可继续提问。");
    } finally {
      restoreGeometry();
    }
  });

  it("scrolls to the bottom when the completed answer is shorter than the chat viewport", async () => {
    const { container, complete, restoreGeometry } = await preparePendingReply({
      answerContent: "简短回答",
      answerHeight: 100,
      questionRelativeTop: -700,
    });
    try {
      container.scrollTop = 0;
      await complete();
      expect(container.scrollTop).toBe(2000);
    } finally {
      restoreGeometry();
    }
  });

  it("does not pull the viewport back when the user manually scrolled up while awaiting a reply", async () => {
    const { wrapper, container, complete, restoreGeometry } = await preparePendingReply({
      answerContent: LONG_ANSWER_14_PARAGRAPHS,
      answerHeight: 1400,
      questionRelativeTop: -700,
    });
    try {
      container.scrollTop = 800;
      await wrapper.find(".chat-scroll").trigger("scroll");
      await complete();
      expect(wrapper.find('.chat-message-item[data-message-id="4"]').exists()).toBe(true);
      expect(container.scrollTop).toBe(800);
    } finally {
      restoreGeometry();
    }
  });

  it("clears the manual scroll-up flag after the user scrolls back near the bottom", async () => {
    const { wrapper, container, complete, restoreGeometry } = await preparePendingReply({
      answerContent: LONG_ANSWER_14_PARAGRAPHS,
      answerHeight: 1400,
      questionRelativeTop: -700,
    });
    try {
      container.scrollTop = 800;
      await wrapper.find(".chat-scroll").trigger("scroll");
      container.scrollTop = 1550;
      await wrapper.find(".chat-scroll").trigger("scroll");
      await complete();
      expect(container.scrollTop).toBe(834);
    } finally {
      restoreGeometry();
    }
  });
});
