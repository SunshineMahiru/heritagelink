import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElButton, ElInput, ElTag } from "element-plus";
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

async function mountPage(role: AuthUser["role"] = "inheritor") {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  auth.$patch({ accessToken: "test-token", user: createUser(role) });
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push("/assistant");
  await router.isReady();
  const wrapper = mount(AiAssistantView, {
    global: {
      plugins: [pinia, router],
      components: { ElButton, ElInput, ElTag },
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
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    document.body.innerHTML = "";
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
    await sessionButtons[0].trigger("click");
    await flushPromises();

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
});
