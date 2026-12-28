import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElAlert, ElButton, ElImage, ElInput, ElMessage, ElOption, ElPagination, ElSelect, ElTag } from "element-plus";
import { createPinia, setActivePinia } from "pinia";
import { h } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AnalysisTask, AuthUser, Page, WorkListItem } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { ApiError } from "../utils/error";
import WorksListView from "./works-list-view.vue";

vi.mock("../api/works", () => ({
  worksApi: {
    listMyWorks: vi.fn(),
    listPublicWorks: vi.fn(),
    createAnalysisTask: vi.fn(),
  },
}));

import { worksApi } from "../api/works";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [
  { path: "/works", name: "works", component: DummyView },
  { path: "/works/upload", name: "work-upload", component: DummyView },
  { path: "/works/:workId(\\d+)/report", name: "analysis-report", component: DummyView },
  { path: "/works/:workId(\\d+)/market", name: "market-match", component: DummyView },
  { path: "/works/:workId(\\d+)/publish", name: "copy-publish", component: DummyView },
  { path: "/assistant", name: "ai-assistant", component: DummyView },
];

function makeWork(overrides: Partial<WorkListItem> = {}): WorkListItem {
  return {
    id: 1,
    title: "草稿青花梅瓶",
    craft_type: "ceramic",
    sub_type: "blue_and_white",
    style_tags: ["traditional_pattern"],
    status: "draft",
    review_status: "approved",
    primary_image: null,
    price_min: null,
    price_max: null,
    inheritor: { id: 101, display_name: "林师傅", avatar_url: null, is_certified: true },
    view_count: 0,
    like_count: 0,
    favorite_count: 0,
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:00:00Z",
    published_at: null,
    ...overrides,
  };
}

function createUser(role: AuthUser["role"] = "inheritor"): AuthUser {
  return {
    id: role === "admin" ? 303 : 101,
    username: role === "admin" ? "hl_admin_ops" : "lin_master",
    phone: null,
    email: null,
    role,
    avatar_url: null,
    is_active: true,
    is_verified: true,
    cert_status: role === "inheritor" ? "verified" : null,
    created_at: "2026-12-01T08:00:00+08:00",
    updated_at: "2026-12-01T08:00:00+08:00",
  };
}

function makeTask(workId = 1): AnalysisTask {
  return {
    task_id: 901,
    work_id: workId,
    session_id: 88,
    status: "queued",
    phase: "queued",
    progress: 0,
    current_step: "任务已受理，等待执行",
    result_work_id: null,
    error: null,
    created_at: "2026-12-27T10:00:00Z",
    started_at: null,
    finished_at: null,
  };
}

function makePage(items: WorkListItem[]): Page<WorkListItem> {
  return { items, page: 1, page_size: 10, total: items.length, total_pages: 1 };
}

const works = [
  makeWork({ id: 1, title: "草稿青花梅瓶", status: "draft" }),
  makeWork({ id: 2, title: "已分析青花玉壶春瓶", status: "analyzed", price_min: "1000.00", price_max: "2000.00" }),
  makeWork({ id: 3, title: "已发布苏绣屏心", status: "published", craft_type: "embroidery", sub_type: "su_xiu" }),
];

const wrappers: VueWrapper[] = [];

async function mountWorks(role: AuthUser["role"] = "inheritor") {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  auth.$patch({ accessToken: "test-token", user: createUser(role) });
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push("/works");
  await router.isReady();
  const wrapper = mount(WorksListView, {
    global: {
      plugins: [pinia, router],
      components: { ElAlert, ElButton, ElImage, ElInput, ElOption, ElPagination, ElSelect, ElTag },
      directives: {
        loading: { mounted() {}, updated() {} },
      },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  await flushPromises();
  return { wrapper, router };
}

function findCard(wrapper: VueWrapper, title: string) {
  const card = wrapper.findAll(".work-card").find((item) => item.text().includes(title));
  if (!card) {
    throw new Error(`work card not found: ${title}`);
  }
  return card;
}

describe("works-list-view", () => {
  beforeEach(() => {
    vi.mocked(worksApi.listMyWorks).mockResolvedValue(makePage(works));
    vi.mocked(worksApi.listPublicWorks).mockResolvedValue(makePage(works));
    vi.mocked(worksApi.createAnalysisTask).mockResolvedValue(makeTask());
    vi.spyOn(ElMessage, "success").mockImplementation(() => ({ close: () => undefined }) as never);
    vi.spyOn(ElMessage, "error").mockImplementation(() => ({ close: () => undefined }) as never);
    vi.spyOn(ElMessage, "info").mockImplementation(() => ({ close: () => undefined }) as never);
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    vi.restoreAllMocks();
    vi.resetAllMocks();
  });

  it("renders a draft start button, analyzed re-identify entry and no start button for published works", async () => {
    const { wrapper } = await mountWorks();

    const draftCard = findCard(wrapper, "草稿青花梅瓶");
    const draftButton = draftCard.find(".start-analysis-btn");
    expect(draftButton.exists()).toBe(true);
    expect(draftButton.text()).toContain("发起工艺识别");
    expect(draftCard.text()).not.toContain("草稿待完善");

    const analyzedCard = findCard(wrapper, "已分析青花玉壶春瓶");
    const analyzedButton = analyzedCard.find(".start-analysis-btn");
    expect(analyzedButton.exists()).toBe(true);
    expect(analyzedButton.text()).toContain("重新识别");
    expect(analyzedCard.text()).toContain("查看报告");
    expect(analyzedCard.text()).toContain("市场匹配");

    const publishedCard = findCard(wrapper, "已发布苏绣屏心");
    expect(publishedCard.find(".start-analysis-btn").exists()).toBe(false);
    expect(publishedCard.text()).not.toContain("重新识别");
    expect(publishedCard.text()).not.toContain("发起工艺识别");
    expect(publishedCard.text()).toContain("文案发布");
  });

  it("starts draft analysis and navigates to the report with taskId exactly once", async () => {
    const { wrapper, router } = await mountWorks();
    const pushSpy = vi.spyOn(router, "push");
    const draftButton = findCard(wrapper, "草稿青花梅瓶").find(".start-analysis-btn");

    await draftButton.trigger("click");
    await flushPromises();

    expect(worksApi.createAnalysisTask).toHaveBeenCalledTimes(1);
    expect(worksApi.createAnalysisTask).toHaveBeenCalledWith(1, "draft");
    expect(pushSpy).toHaveBeenCalledTimes(1);
    expect(pushSpy).toHaveBeenCalledWith({ name: "analysis-report", params: { workId: 1 }, query: { taskId: 901 } });
    expect(router.currentRoute.value.name).toBe("analysis-report");
    expect(router.currentRoute.value.params.workId).toBe("1");
    expect(router.currentRoute.value.query.taskId).toBe("901");
    expect(ElMessage.success).toHaveBeenCalledWith("已提交工艺识别，正在跳转到分析报告");
  });

  it("re-runs analysis for analyzed works with expectedStatus analyzed and navigates once", async () => {
    const { wrapper, router } = await mountWorks();
    const pushSpy = vi.spyOn(router, "push");
    vi.mocked(worksApi.createAnalysisTask).mockResolvedValueOnce(makeTask(2));
    const analyzedButton = findCard(wrapper, "已分析青花玉壶春瓶").find(".start-analysis-btn");

    await analyzedButton.trigger("click");
    await flushPromises();

    expect(worksApi.createAnalysisTask).toHaveBeenCalledTimes(1);
    expect(worksApi.createAnalysisTask).toHaveBeenCalledWith(2, "analyzed");
    expect(pushSpy).toHaveBeenCalledTimes(1);
    expect(pushSpy).toHaveBeenCalledWith({ name: "analysis-report", params: { workId: 2 }, query: { taskId: 901 } });
    expect(router.currentRoute.value.name).toBe("analysis-report");
    expect(router.currentRoute.value.params.workId).toBe("2");
    expect(router.currentRoute.value.query.taskId).toBe("901");
    expect(ElMessage.success).toHaveBeenCalledWith("已重新提交工艺识别，正在跳转到分析报告");
  });

  it("navigates to the report once when clicking a work card or its title", async () => {
    const first = await mountWorks();
    const firstPush = vi.spyOn(first.router, "push");
    await findCard(first.wrapper, "草稿青花梅瓶").find(".work-title").trigger("click");
    await flushPromises();
    expect(firstPush).toHaveBeenCalledTimes(1);
    expect(firstPush).toHaveBeenCalledWith({ name: "analysis-report", params: { workId: 1 } });

    const second = await mountWorks();
    const secondPush = vi.spyOn(second.router, "push");
    await findCard(second.wrapper, "已分析青花玉壶春瓶").trigger("click");
    await flushPromises();
    expect(secondPush).toHaveBeenCalledTimes(1);
    expect(secondPush).toHaveBeenCalledWith({ name: "analysis-report", params: { workId: 2 } });
  });

  it("clicking the view report button does not bubble into a second navigation", async () => {
    const { wrapper, router } = await mountWorks();
    const pushSpy = vi.spyOn(router, "push");
    const analyzedCard = findCard(wrapper, "已分析青花玉壶春瓶");
    const reportButton = analyzedCard.findAll("button").find((button) => button.text().includes("查看报告"));
    expect(reportButton).toBeDefined();

    await reportButton?.trigger("click");
    await flushPromises();

    expect(pushSpy).toHaveBeenCalledTimes(1);
    expect(pushSpy).toHaveBeenCalledWith({ name: "analysis-report", params: { workId: 2 } });
  });

  it("stays on the list, reports the error persistently and resets loading when creating the task fails", async () => {
    const { wrapper, router } = await mountWorks();
    vi.mocked(worksApi.createAnalysisTask).mockRejectedValueOnce(
      new ApiError({ status: 400, code: 40001, message: "草稿缺少已上传主图，请先完善作品信息" }),
    );
    const draftCard = findCard(wrapper, "草稿青花梅瓶");
    const draftButton = draftCard.find(".start-analysis-btn");

    await draftButton.trigger("click");
    await flushPromises();

    expect(worksApi.createAnalysisTask).toHaveBeenCalledTimes(1);
    expect(router.currentRoute.value.name).toBe("works");
    expect(ElMessage.error).toHaveBeenCalledWith("草稿缺少已上传主图，请先完善作品信息");
    const alert = wrapper.find(".start-analysis-alert");
    expect(alert.exists()).toBe(true);
    expect(alert.text()).toContain("草稿缺少已上传主图，请先完善作品信息");
    expect(alert.text()).toContain("识别任务未成功启动，可稍后重试");
    const resetButton = findCard(wrapper, "草稿青花梅瓶").find(".start-analysis-btn");
    expect(resetButton.attributes("disabled")).toBeUndefined();
    expect(resetButton.classes()).not.toContain("is-loading");

    await wrapper.find(".query-btn").trigger("click");
    await flushPromises();
    expect(wrapper.find(".start-analysis-alert").exists()).toBe(false);
  });

  it("loads public works for admin, hides upload and task buttons, and keeps read-only navigation", async () => {
    const { wrapper, router } = await mountWorks("admin");

    expect(worksApi.listPublicWorks).toHaveBeenCalledTimes(1);
    expect(worksApi.listPublicWorks).toHaveBeenCalledWith({
      keyword: undefined,
      status: undefined,
      craft_type: undefined,
      page: 1,
      page_size: 12,
    });
    expect(worksApi.listMyWorks).not.toHaveBeenCalled();
    expect(worksApi.createAnalysisTask).not.toHaveBeenCalled();
    expect(ElMessage.info).not.toHaveBeenCalled();
    expect(wrapper.find(".upload-btn").exists()).toBe(false);
    expect(wrapper.find(".start-analysis-btn").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("发起工艺识别");
    expect(wrapper.text()).not.toContain("重新识别");
    expect(wrapper.findAll("button, a").filter((node) => node.text().includes("上传作品"))).toHaveLength(0);
    expect(wrapper.text()).toContain(
      "平台管理员只读视角：可查看全部作品、分析报告与市场匹配数据，上传与发起识别由归属传承人执行。",
    );

    const draftCard = findCard(wrapper, "草稿青花梅瓶");
    expect(draftCard.findAll("button")).toHaveLength(0);
    expect(draftCard.text()).toContain("草稿");

    const analyzedCard = findCard(wrapper, "已分析青花玉壶春瓶");
    expect(analyzedCard.text()).toContain("查看报告");
    expect(analyzedCard.text()).toContain("市场匹配");
    expect(analyzedCard.find(".start-analysis-btn").exists()).toBe(false);

    const publishedCard = findCard(wrapper, "已发布苏绣屏心");
    expect(publishedCard.text()).toContain("查看报告");
    expect(publishedCard.text()).toContain("文案发布");

    const pushSpy = vi.spyOn(router, "push");
    const marketButton = analyzedCard.findAll("button").find((button) => button.text().includes("市场匹配"));
    expect(marketButton).toBeDefined();
    await marketButton?.trigger("click");
    await flushPromises();
    expect(pushSpy).toHaveBeenCalledWith({ name: "market-match", params: { workId: 2 } });
  });

  it("shows the admin empty-state copy without an upload hint", async () => {
    vi.mocked(worksApi.listPublicWorks).mockResolvedValue(makePage([]));
    const { wrapper } = await mountWorks("admin");

    expect(wrapper.find(".empty-card").text()).toContain("当前平台暂无作品记录");
    expect(wrapper.find(".empty-card").text()).not.toContain("上传作品");
    expect(wrapper.find(".upload-btn").exists()).toBe(false);
    expect(wrapper.find(".status-tabs").exists()).toBe(false);
  });

  it("exposes 未分析/已分析 quick tabs and labels draft status tags as 未分析", async () => {
    const { wrapper } = await mountWorks();
    const tabs = wrapper.findAll(".status-tab").map((node) => node.text());
    expect(tabs).toEqual(["全部作品", "未分析", "分析中", "已分析", "已定价"]);
    expect(findCard(wrapper, "草稿青花梅瓶").find(".work-foot-left").text()).toContain("未分析");

    const draftTab = wrapper.findAll(".status-tab").find((node) => node.text() === "未分析");
    expect(draftTab).toBeDefined();
    await draftTab?.trigger("click");
    await flushPromises();
    expect(worksApi.listMyWorks).toHaveBeenLastCalledWith(
      expect.objectContaining({ status: "draft", page: 1, page_size: 12 }),
    );
    expect(
      wrapper
        .findAll(".status-tab")
        .find((node) => node.text() === "未分析")
        ?.classes(),
    ).toContain("is-active");

    const analyzedTab = wrapper.findAll(".status-tab").find((node) => node.text() === "已分析");
    await analyzedTab?.trigger("click");
    await flushPromises();
    expect(worksApi.listMyWorks).toHaveBeenLastCalledWith(
      expect.objectContaining({ status: "analyzed", page: 1, page_size: 12 }),
    );
  });

  it("requests page 2 and updated page_size from the paginated API", async () => {
    const allItems = Array.from({ length: 30 }, (_, index) =>
      makeWork({ id: index + 1, title: `第${index + 1}号作品`, status: index % 2 === 0 ? "draft" : "analyzed" }),
    );
    vi.mocked(worksApi.listMyWorks).mockImplementation(async (query = {}) => {
      const page = Number(query.page ?? 1);
      const pageSize = Number(query.page_size ?? 12);
      const start = (page - 1) * pageSize;
      return {
        items: allItems.slice(start, start + pageSize),
        total: allItems.length,
        page,
        page_size: pageSize,
        total_pages: Math.ceil(allItems.length / pageSize),
      };
    });

    const { wrapper } = await mountWorks();
    expect(wrapper.findAll(".work-card")).toHaveLength(12);
    expect(wrapper.findComponent(ElPagination).props("total")).toBe(30);

    await wrapper.findComponent(ElPagination).vm.$emit("current-change", 2);
    await flushPromises();
    expect(worksApi.listMyWorks).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, page_size: 12 }));
    expect(wrapper.text()).toContain("第13号作品");
    expect(wrapper.text()).not.toContain("第1号作品");

    await wrapper.findComponent(ElPagination).vm.$emit("size-change", 24);
    await flushPromises();
    expect(worksApi.listMyWorks).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, page_size: 24 }));
    expect(wrapper.findAll(".work-card")).toHaveLength(24);
  });
});
