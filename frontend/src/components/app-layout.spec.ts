import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, describe, expect, it, vi } from "vitest";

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
  { path: "/profile", name: "profile", component: DummyView },
  { path: "/buyer/works", name: "buyer-browse", component: DummyView },
  { path: "/login", name: "login", component: DummyView },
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

const attachedLayoutWrappers: VueWrapper[] = [];

afterEach(() => {
  for (const wrapper of attachedLayoutWrappers.splice(0)) {
    wrapper.unmount();
  }
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

async function mountLayout(role: AuthUser["role"], initialPath = "/works", attachToDocument = false) {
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
    ...(attachToDocument ? { attachTo: document.body } : {}),
  });
  if (attachToDocument) {
    attachedLayoutWrappers.push(wrapper);
  }
  await nextTick();
  return { wrapper, router, auth };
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
    expect(aiLink.find(".nav-dot").exists()).toBe(false);
    expect(wrapper.findAll(".nav-dot")).toHaveLength(0);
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
    expect(wrapper.findAll(".nav-dot")).toHaveLength(0);
    expect(wrapper.findAll(".nav-link.active")).toHaveLength(1);
  });

  it("renders works, ai-assistant and notifications links for admin without fake red dots", async () => {
    const { wrapper } = await mountLayout("admin", "/works");

    expect(navLabels(wrapper)).toEqual(["作品管理", "AI 助手", "通知"]);
    expect(wrapper.find('a[href="/works"]').exists()).toBe(true);
    expect(wrapper.find('a[href="/assistant"]').exists()).toBe(true);
    expect(wrapper.find('a[href="/notifications"]').exists()).toBe(true);
    expect(wrapper.findAll(".nav-dot")).toHaveLength(0);
    expect(wrapper.find(".icon-btn").exists()).toBe(false);
  });

  it("navigates admin from the user menu to profile without highlighting any main nav item", async () => {
    const { wrapper, router } = await mountLayout("admin", "/works", true);
    await wrapper.find("button.user-pill").trigger("click");
    await nextTick();
    const profileItem = wrapper
      .findAll('#user-menu-panel [role="menuitem"]')
      .find((item) => item.text().trim() === "个人资料");
    expect(profileItem).toBeDefined();
    await profileItem?.trigger("click");
    await flushPromises();
    await nextTick();

    expect(router.currentRoute.value.path).toBe("/profile");
    expect(activeLabels(wrapper)).toEqual([]);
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

describe("app-layout user menu", () => {
  it("renders an accessible user menu button and opens the menu with profile and logout actions", async () => {
    const { wrapper } = await mountLayout("inheritor", "/works", true);
    const trigger = wrapper.find("button.user-pill");

    expect(trigger.exists()).toBe(true);
    expect(trigger.attributes("type")).toBe("button");
    expect(trigger.attributes("aria-haspopup")).toBe("menu");
    expect(trigger.attributes("aria-expanded")).toBe("false");
    expect(trigger.attributes("aria-controls")).toBe("user-menu-panel");
    expect(trigger.find(".user-chevron").exists()).toBe(true);
    expect(wrapper.find('[role="menu"]').exists()).toBe(false);

    await trigger.trigger("click");
    await nextTick();

    expect(trigger.attributes("aria-expanded")).toBe("true");
    const menu = wrapper.find("#user-menu-panel");
    expect(menu.exists()).toBe(true);
    expect(menu.attributes("role")).toBe("menu");
    const items = menu.findAll('[role="menuitem"]');
    expect(items.map((item) => item.text().trim())).toEqual(["个人资料", "退出登录"]);
    expect(items[0].attributes("type")).toBe("button");
    expect(items[1].attributes("type")).toBe("button");
    expect(menu.find(".logout-btn").exists()).toBe(false);
    expect(wrapper.find("button.logout-btn").exists()).toBe(true);
    expect(document.activeElement).toBe(items[0].element);
  });

  it("supports keyboard focus entry, arrow navigation, Escape return and outside click close", async () => {
    const { wrapper } = await mountLayout("inheritor", "/works", true);
    const trigger = wrapper.find("button.user-pill");

    await trigger.trigger("keydown", { key: "ArrowDown" });
    await nextTick();
    const items = wrapper.findAll('#user-menu-panel [role="menuitem"]');
    expect(wrapper.find("#user-menu-panel").exists()).toBe(true);
    expect(document.activeElement).toBe(items[0].element);

    await items[0].trigger("keydown", { key: "ArrowDown" });
    await nextTick();
    expect(document.activeElement).toBe(items[1].element);

    await items[1].trigger("keydown", { key: "ArrowDown" });
    await nextTick();
    expect(document.activeElement).toBe(items[0].element);

    await items[0].trigger("keydown", { key: "ArrowUp" });
    await nextTick();
    expect(document.activeElement).toBe(items[1].element);

    await items[1].trigger("keydown", { key: "Escape" });
    await nextTick();
    expect(wrapper.find("#user-menu-panel").exists()).toBe(false);
    expect(trigger.attributes("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger.element);

    await trigger.trigger("keydown", { key: "Enter" });
    await nextTick();
    expect(wrapper.find("#user-menu-panel").exists()).toBe(true);
    expect(document.activeElement).toBe(wrapper.findAll('#user-menu-panel [role="menuitem"]')[0].element);

    await wrapper.findAll('#user-menu-panel [role="menuitem"]')[0].trigger("keydown", { key: "Escape" });
    await nextTick();
    await trigger.trigger("keydown", { key: " " });
    await nextTick();
    expect(wrapper.find("#user-menu-panel").exists()).toBe(true);
    expect(document.activeElement).toBe(wrapper.findAll('#user-menu-panel [role="menuitem"]')[0].element);

    document.body.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await nextTick();
    expect(wrapper.find("#user-menu-panel").exists()).toBe(false);
    expect(trigger.attributes("aria-expanded")).toBe("false");
  });

  it("navigates to profile from the menu and leaves no main nav item highlighted", async () => {
    const { wrapper, router } = await mountLayout("inheritor", "/works", true);
    await wrapper.find("button.user-pill").trigger("click");
    await nextTick();

    const profileItem = wrapper
      .findAll('#user-menu-panel [role="menuitem"]')
      .find((item) => item.text().trim() === "个人资料");
    expect(profileItem).toBeDefined();
    await profileItem?.trigger("click");
    await flushPromises();
    await nextTick();

    expect(router.currentRoute.value.name).toBe("profile");
    expect(router.currentRoute.value.path).toBe("/profile");
    expect(wrapper.find("#user-menu-panel").exists()).toBe(false);
    expect(wrapper.find("button.user-pill").attributes("aria-expanded")).toBe("false");
    expect(activeLabels(wrapper)).toEqual([]);
  });

  it("reuses logout handling for the menu item without colliding with the standalone logout button", async () => {
    const { wrapper, router, auth } = await mountLayout("inheritor", "/works", true);
    const logoutSpy = vi.spyOn(auth, "logout").mockResolvedValue();
    await wrapper.find("button.user-pill").trigger("click");
    await nextTick();

    const menuLogout = wrapper.find("#user-menu-panel .user-menu-logout");
    expect(menuLogout.exists()).toBe(true);
    expect(menuLogout.classes()).not.toContain("logout-btn");
    await menuLogout.trigger("click");
    await flushPromises();

    expect(logoutSpy).toHaveBeenCalledTimes(1);
    expect(router.currentRoute.value.name).toBe("login");
    expect(wrapper.find("#user-menu-panel").exists()).toBe(false);
  });

  it("closes the menu on unmount and removes outside click listeners", async () => {
    const { wrapper } = await mountLayout("buyer", "/buyer/works", true);
    await wrapper.find("button.user-pill").trigger("click");
    await nextTick();
    expect(wrapper.find("#user-menu-panel").exists()).toBe(true);
    wrapper.unmount();
    const index = attachedLayoutWrappers.indexOf(wrapper);
    if (index >= 0) {
      attachedLayoutWrappers.splice(index, 1);
    }
    expect(() => document.body.dispatchEvent(new MouseEvent("click", { bubbles: true }))).not.toThrow();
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
