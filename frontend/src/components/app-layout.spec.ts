import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { describe, expect, it, vi } from "vitest";

import type { AuthUser } from "../api/types";
import { useAuthStore } from "../stores/auth";
import AiAssistantView from "../views/ai-assistant-view.vue";
import AppLayout from "./app-layout.vue";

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

import { agentApi } from "../api/agent";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };

const routes: RouteRecordRaw[] = [
  { path: "/works", name: "works", component: DummyView },
  { path: "/assistant", name: "ai-assistant", component: DummyView },
  { path: "/works/upload", name: "work-upload", component: DummyView },
  { path: "/works/:workId(\\d+)/report", name: "analysis-report", component: DummyView },
  { path: "/interests", name: "interests", component: DummyView },
  { path: "/notifications", name: "notifications", component: DummyView },
  { path: "/buyer/works", name: "buyer-browse", component: DummyView },
];

function createUser(overrides: Partial<AuthUser> = {}): AuthUser {
  return {
    id: 101,
    username: "test-user",
    phone: null,
    email: null,
    role: "inheritor",
    avatar_url: null,
    is_active: true,
    is_verified: true,
    cert_status: "verified",
    created_at: "2026-12-01T08:00:00+08:00",
    updated_at: "2026-12-01T08:00:00+08:00",
    ...overrides,
  };
}

async function mountLayout(role: AuthUser["role"], initialPath = "/works") {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  auth.$patch({ accessToken: "test-token", user: createUser({ role }) });

  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(initialPath);
  await router.isReady();

  const wrapper = mount(AppLayout, {
    global: {
      plugins: [pinia, router],
    },
  });
  await nextTick();
  return { wrapper, router };
}

function navLabels(wrapper: VueWrapper): string[] {
  return wrapper.findAll(".nav-link-label").map((node) => node.text());
}

function activeLabels(wrapper: VueWrapper): string[] {
  return wrapper.findAll(".nav-link.active").map((node) => node.find(".nav-link-label").text());
}

describe("app-layout navigation", () => {
  it("renders inheritor menu in exact order with ai-assistant icon entry", async () => {
    const { wrapper } = await mountLayout("inheritor", "/works");

    expect(navLabels(wrapper)).toEqual(["作品管理", "AI 助手", "上传作品", "对接意向", "通知"]);
    expect(wrapper.findAll(".nav-link svg.nav-icon")).toHaveLength(5);

    const aiLink = wrapper.find('a[href="/assistant"]');
    expect(aiLink.exists()).toBe(true);
    expect(aiLink.classes()).toContain("nav-link");
    expect(aiLink.text()).toContain("AI 助手");
    expect(aiLink.text()).not.toContain("AI AI 助手");
    expect(aiLink.find("svg.nav-icon").exists()).toBe(true);
    expect(aiLink.find("svg.nav-icon").attributes("aria-hidden")).toBe("true");
    expect(aiLink.find(".nav-dot").exists()).toBe(true);
    expect(aiLink.find(".ai-badge").exists()).toBe(false);
    expect(wrapper.find(".ai-badge").exists()).toBe(false);
  });

  it("renders buyer menu without inheritor-only entries", async () => {
    const { wrapper } = await mountLayout("buyer", "/buyer/works");

    expect(navLabels(wrapper)).toEqual(["作品浏览", "AI 助手", "对接意向", "通知"]);
    expect(wrapper.find('a[href="/assistant"]').exists()).toBe(true);
    expect(wrapper.text()).not.toContain("作品管理");
    expect(wrapper.text()).not.toContain("上传作品");
    expect(wrapper.find('a[href="/works/upload"]').exists()).toBe(false);
    expect(wrapper.findAll(".nav-link.active")).toHaveLength(1);
  });

  it("renders works and ai-assistant links for admin instead of an empty menu", async () => {
    const { wrapper } = await mountLayout("admin", "/works");

    expect(navLabels(wrapper)).toEqual(["作品管理", "AI 助手"]);
    expect(wrapper.find('a[href="/works"]').exists()).toBe(true);
    expect(wrapper.find('a[href="/assistant"]').exists()).toBe(true);
    expect(wrapper.find(".icon-btn").exists()).toBe(false);
  });

  it("highlights only works for nested work flow routes", async () => {
    const { wrapper, router } = await mountLayout("inheritor", "/works");

    await router.push("/works/1/report");
    await nextTick();
    expect(activeLabels(wrapper)).toEqual(["作品管理"]);

    await router.push("/works/upload");
    await nextTick();
    expect(activeLabels(wrapper)).toEqual(["上传作品"]);

    await router.push("/assistant");
    await nextTick();
    expect(activeLabels(wrapper)).toEqual(["AI 助手"]);
  });
});

describe("ai-assistant-view direction A skeleton", () => {
  it("renders the integrated empty state and fills draft from presets without sending requests", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    vi.mocked(agentApi.listSessions).mockResolvedValue({
      items: [],
      page: 1,
      page_size: 20,
      total: 0,
      total_pages: 0,
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    const auth = useAuthStore();
    auth.$patch({ accessToken: "test-token", user: createUser({ role: "inheritor" }) });

    try {
      const wrapper = mount(AiAssistantView, {
        global: { plugins: [pinia] },
      });
      await flushPromises();

      const root = wrapper.find('[data-testid="ai-assistant-root"]');
      expect(root.exists()).toBe(true);
      expect(root.classes()).toContain("ai-assistant-root-scope");
      expect(wrapper.find(".assistant-grid").exists()).toBe(true);
      expect(wrapper.find('[data-testid="chat-session-sidebar"]').exists()).toBe(true);
      expect(wrapper.find('[data-testid="chat-main-panel"]').exists()).toBe(true);
      expect(wrapper.find('[data-testid="chat-input-area"]').exists()).toBe(true);
      expect(wrapper.find(".session-sidebar-title").exists()).toBe(true);
      expect(wrapper.find(".session-sidebar-title").text()).toContain("最近对话");

      expect(wrapper.find(".session-empty").exists()).toBe(true);
      expect(wrapper.text()).toContain("暂无历史对话");
      expect(wrapper.text()).toContain("发送第一个问题后，对话记录会保存在这里。");
      expect(wrapper.findAll(".session-item")).toHaveLength(0);

      const heading = wrapper.find(".ai-welcome-heading");
      expect(heading.exists()).toBe(true);
      expect(heading.text()).toBe("寻艺问技，有据可循");
      expect(wrapper.find(".eyebrow").text()).toBe("非遗工艺知识库 · 智能问答");
      expect(wrapper.findAll(".tool-chip")).toHaveLength(3);

      const presetButtons = wrapper.findAll("button.preset-question-btn");
      expect(presetButtons).toHaveLength(3);
      expect(presetButtons[0].text()).toContain("青花瓷和粉彩瓷在工艺上有什么区别？");

      const textarea = wrapper.find("textarea");
      expect(textarea.exists()).toBe(true);
      expect(textarea.attributes("disabled")).toBeUndefined();
      expect(textarea.attributes("placeholder")).toBe("输入非遗技艺、工艺知识相关问题，Enter 发送（Shift+Enter 换行）");

      await presetButtons[0].trigger("click");
      await flushPromises();
      expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
        "青花瓷和粉彩瓷在工艺上有什么区别？",
      );
      expect(agentApi.createSession).not.toHaveBeenCalled();
      expect(agentApi.sendMessage).not.toHaveBeenCalled();
      expect(fetchSpy).not.toHaveBeenCalled();
      wrapper.unmount();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
