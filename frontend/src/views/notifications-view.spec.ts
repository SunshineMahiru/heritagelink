import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElAlert, ElButton, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTag } from "element-plus";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/notifications", () => ({
  notificationsApi: {
    list: vi.fn(),
    markRead: vi.fn(),
  },
}));

import type { NotificationItem } from "../api/types";
import { notificationsApi } from "../api/notifications";
import NotificationsView from "./notifications-view.vue";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [{ path: "/notifications", name: "notifications", component: DummyView }];

function makeNotification(overrides: Partial<NotificationItem> = {}): NotificationItem {
  return {
    notification_id: 1,
    title: "作品分析完成",
    content: "您的作品已完成分析。",
    type: "publish",
    is_read: false,
    link: "/notifications?focus=1",
    created_at: "2026-12-28T01:00:00Z",
    read_at: null,
    ...overrides,
  };
}

const wrappers: VueWrapper[] = [];

async function mountNotifications() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push("/notifications");
  await router.isReady();
  const wrapper = mount(NotificationsView, {
    global: {
      plugins: [router],
      components: { ElAlert, ElButton, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTag },
      directives: { loading: {} },
    },
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  await flushPromises();
  return { wrapper, router };
}

describe("notifications-view", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe(): void {
          // no-op
        }
        unobserve(): void {
          // no-op
        }
        disconnect(): void {
          // no-op
        }
      },
    );
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    document.body.innerHTML = "";
    vi.resetAllMocks();
    vi.unstubAllGlobals();
  });

  it("syncs list and unread count immediately when opening a notification link without manual refresh", async () => {
    const first = makeNotification({ notification_id: 1 });
    const second = makeNotification({
      notification_id: 2,
      title: "收到新的对接意向",
      type: "match",
      link: "/works",
    });
    vi.mocked(notificationsApi.list).mockResolvedValue({
      items: [first, second],
      page: 1,
      page_size: 10,
      total: 2,
      total_pages: 1,
      unread_count: 2,
    });
    vi.mocked(notificationsApi.markRead).mockResolvedValue({
      ...first,
      is_read: true,
      read_at: "2026-12-28T02:00:00Z",
    });

    const { wrapper, router } = await mountNotifications();
    expect(wrapper.find('[data-testid="notifications-unread-count"]').text()).toContain("未读 2 条");
    expect(wrapper.findAll("button[data-testid^='notification-read-']")).toHaveLength(2);

    await wrapper.find('[data-testid="notification-open-1"]').trigger("click");
    await flushPromises();
    await nextTick();

    expect(notificationsApi.markRead).toHaveBeenCalledTimes(1);
    expect(notificationsApi.markRead).toHaveBeenCalledWith(1);
    expect(notificationsApi.list).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-testid="notifications-unread-count"]').text()).toContain("未读 1 条");
    const rows = wrapper.findAll(".el-table__body tbody tr");
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain("已读");
    expect(rows[0].text()).not.toContain("未读");
    expect(rows[1].text()).toContain("未读");
    expect(router.currentRoute.value.fullPath).toBe("/notifications?focus=1");
  });

  it("shows a visible error when opening marks a notification read unsuccessfully and still navigates", async () => {
    const first = makeNotification({ notification_id: 1 });
    const second = makeNotification({ notification_id: 2, title: "第二条通知", link: "/works" });
    vi.mocked(notificationsApi.list).mockResolvedValue({
      items: [first, second],
      page: 1,
      page_size: 10,
      total: 2,
      total_pages: 1,
      unread_count: 2,
    });
    vi.mocked(notificationsApi.markRead).mockRejectedValue(new Error("网络异常"));

    const { wrapper, router } = await mountNotifications();
    await wrapper.find('[data-testid="notification-open-1"]').trigger("click");
    await flushPromises();
    await nextTick();

    expect(notificationsApi.markRead).toHaveBeenCalledTimes(1);
    expect(notificationsApi.list).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("标记已读失败，可稍后刷新列表同步");
    expect(wrapper.find('[data-testid="notifications-unread-count"]').text()).toContain("未读 2 条");
    expect(wrapper.findAll(".el-table__body tbody tr")[0].text()).toContain("未读");
    expect(router.currentRoute.value.fullPath).toBe("/notifications?focus=1");
  });
});
