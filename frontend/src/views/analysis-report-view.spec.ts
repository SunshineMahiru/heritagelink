import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElAlert, ElButton, ElOption, ElSelect, ElTag } from "element-plus";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw, type Router } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AnalysisResult, AnalysisTask, AgentSession, WorkDetail } from "../api/types";
import AnalysisReportView from "./analysis-report-view.vue";

vi.mock("../api/works", () => ({
  worksApi: {
    getWork: vi.fn(),
    getAnalysisResult: vi.fn(),
    getAnalysisTask: vi.fn(),
  },
}));

vi.mock("../api/agent", () => ({
  agentApi: {
    getSession: vi.fn(),
  },
}));

const taskProgressHarness = vi.hoisted(() => ({
  stopCalls: 0,
  onCompleted: null as (() => void) | null,
  onFailed: null as ((message: string) => void) | null,
}));

vi.mock("../composables/useTaskProgress", async () => {
  const { reactive } = await import("vue");
  const { worksApi } = await import("../api/works");
  return {
    useTaskProgress: (options: { onCompleted?: () => void; onFailed?: (message: string) => void } = {}) => {
      taskProgressHarness.onCompleted = options.onCompleted ?? null;
      taskProgressHarness.onFailed = options.onFailed ?? null;
      const state = reactive({
        status: "",
        phase: "",
        progress: 0,
        currentStep: "",
        streamText: "",
        lastSequence: 0,
        lastEventId: "",
        transport: "idle",
        connected: false,
        degradedReason: "",
        errorMessage: "",
      });
      let activeTaskId: number | null = null;
      const start = vi.fn(async (taskId: number) => {
        activeTaskId = taskId;
        Object.assign(state, {
          status: "",
          phase: "",
          progress: 0,
          currentStep: "",
          streamText: "",
          errorMessage: "",
        });
        try {
          const snapshot = await worksApi.getAnalysisTask(taskId);
          Object.assign(state, {
            status: snapshot.status,
            phase: snapshot.phase,
            progress: typeof snapshot.progress === "number" ? snapshot.progress : 0,
            currentStep: snapshot.current_step ?? "",
            errorMessage: snapshot.status === "failed" ? (snapshot.error?.message ?? "分析任务失败，请稍后重试。") : "",
          });
          if (snapshot.status === "succeeded") {
            state.status = "completed";
            state.phase = "completed";
            state.progress = 1;
            state.currentStep = "分析完成";
            options.onCompleted?.();
          } else if (snapshot.status === "failed") {
            options.onFailed?.(state.errorMessage);
          }
        } catch (error) {
          state.status = "failed";
          state.phase = "failed";
          state.errorMessage = error instanceof Error ? error.message : "分析任务失败，请稍后重试。";
          options.onFailed?.(state.errorMessage);
        }
      });
      const retry = vi.fn(async () => {
        if (activeTaskId !== null) {
          await start(activeTaskId);
        }
      });
      const stop = vi.fn(() => {
        taskProgressHarness.stopCalls += 1;
        activeTaskId = null;
      });
      return { state, start, retry, stop, pollOnce: retry };
    },
  };
});

import { agentApi } from "../api/agent";
import { worksApi } from "../api/works";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [
  { path: "/works", name: "works", component: DummyView },
  { path: "/works/:workId(\\d+)/report", name: "analysis-report", component: DummyView },
  { path: "/works/:workId(\\d+)/market", name: "market-match", component: DummyView },
];

function makeWork(): WorkDetail {
  return {
    id: 1,
    title: "青花山水纹梅瓶",
    craft_type: "ceramic",
    sub_type: "blue_and_white",
    style_tags: ["traditional_pattern"],
    status: "analyzed",
    review_status: "approved",
    primary_image: null,
    price_min: "1280.00",
    price_max: "1680.00",
    inheritor: { id: 101, display_name: "林师傅", avatar_url: null, is_certified: true },
    view_count: 10,
    like_count: 2,
    favorite_count: 1,
    created_at: "2026-12-20T09:00:00Z",
    updated_at: "2026-12-20T09:00:00Z",
    published_at: null,
    description: "青花瓷作品",
    images: [],
    analysis_summary: null,
    version: 1,
    archived_at: null,
  };
}

function makeResult(overrides: Partial<AnalysisResult> = {}): AnalysisResult {
  return {
    work_id: 1,
    task_id: 42,
    craft_type_pred: "ceramic",
    craft_confidence: 0.92,
    sub_type_pred: "blue_and_white",
    sub_confidence: 0.88,
    style_tags: [{ code: "traditional_pattern", confidence: 0.8 }],
    complexity_score: 72,
    quality_score: 85,
    grad_cam_urls: [],
    vl_review: { is_degraded: true, dimensions: {} },
    suggestions: [
      {
        category: "工艺",
        priority: "medium",
        title: "改进纹样均匀度",
        detail: "建议在分水渲染时注意层次过渡。",
        reference: { doc_id: 101, chunk_id: 17, title: "青花瓷烧制规范", source: "非遗网" },
      },
    ],
    model_version: {
      image: "efficientnet-v1",
      vl: "qwen-vl-max",
      text: "qwen-plus",
      extra_encoder: "v2",
    },
    inference_time: 2.345,
    created_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makeTask(overrides: Partial<AnalysisTask> = {}): AnalysisTask {
  return {
    task_id: 42,
    work_id: 1,
    session_id: 88,
    status: "succeeded",
    phase: "completed",
    progress: 1,
    current_step: "分析完成",
    result_work_id: 1,
    error: null,
    created_at: "2026-12-27T09:59:00Z",
    started_at: "2026-12-27T09:59:05Z",
    finished_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makeAgentSession(): AgentSession {
  return {
    session_id: 88,
    session_type: "analysis",
    work_id: 1,
    status: "completed",
    phase: "completed",
    resumable_phase: null,
    current_step: "分析完成",
    progress: 1,
    last_message_preview: null,
    total_tokens: 4560,
    total_latency: 4.321,
    created_at: "2026-12-27T09:59:05Z",
    updated_at: "2026-12-27T10:00:00Z",
  };
}

const wrappers: VueWrapper[] = [];

async function mountReport(path = "/works/1/report", options: { onRouter?: (router: Router) => void } = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(path);
  await router.isReady();
  options.onRouter?.(router);
  const wrapper = mount(AnalysisReportView, {
    global: {
      plugins: [router],
      components: { ElAlert, ElButton, ElOption, ElSelect, ElTag },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  await flushPromises();
  return wrapper;
}

describe("analysis-report-view", () => {
  beforeEach(() => {
    taskProgressHarness.stopCalls = 0;
    taskProgressHarness.onCompleted = null;
    taskProgressHarness.onFailed = null;
    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult());
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    vi.resetAllMocks();
  });

  it("renders friendly model version labels, extra keys, inference time and VL degraded note", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());

    const wrapper = await mountReport();
    const panel = wrapper.find('[data-testid="ai-trust-panel"]');
    expect(panel.exists()).toBe(true);

    const text = panel.text();
    expect(text).toContain("图像分类模型");
    expect(text).toContain("efficientnet-v1");
    expect(text).toContain("视觉评价模型（VL）");
    expect(text).toContain("qwen-vl-max");
    expect(text).toContain("文本生成模型");
    expect(text).toContain("qwen-plus");
    expect(text).toContain("extra_encoder");
    expect(text).toContain("v2");
    expect(text).toContain("2.35");
    expect(text).toContain(" s");
    expect(text).toContain("VL 评价已降级");
    expect(text).toContain("不推断具体降级原因");
    expect(text).not.toContain('{"image":"efficientnet-v1"');
    expect(text).not.toContain("[object Object]");
  });

  it("fixes object references without [object Object] and shows reference overview", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());

    const wrapper = await mountReport();
    const text = wrapper.text();
    expect(text).not.toContain("[object Object]");
    expect(text).toContain("青花瓷烧制规范");
    expect(text).toContain("非遗网");
    expect(text).toContain("知识条目编号：101");
    expect(text).toContain("分块编号：17");
    expect(text).toContain("知识引用概览");
    expect(text).toContain("1 条可核对引用");
    expect(wrapper.find(".reference-open-btn").exists()).toBe(true);
  });

  it("hides chunk drawer button when reference only has parent doc_id", async () => {
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(
      makeResult({
        suggestions: [
          {
            category: "工艺",
            priority: "medium",
            title: "仅父文档引用",
            detail: "引用缺少分块编号。",
            reference: { doc_id: 101, title: "青花瓷烧制规范", source: "非遗网" },
          },
        ],
      }),
    );

    const wrapper = await mountReport();
    expect(wrapper.text()).toContain("知识条目编号：101");
    expect(wrapper.find(".reference-open-btn").exists()).toBe(false);
  });

  it("renders real session token metrics from task -> session chain", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());

    const wrapper = await mountReport();
    const metrics = wrapper.find('[data-testid="session-token-metrics"]');
    expect(metrics.exists()).toBe(true);
    expect(metrics.text()).toContain("4560");
    expect(metrics.text()).toContain("4.32");
    expect(metrics.text()).not.toContain("4,560");
    expect(worksApi.getAnalysisTask).toHaveBeenCalledWith(42);
    expect(agentApi.getSession).toHaveBeenCalledWith(88);
    expect(wrapper.text()).not.toContain("成本（元）");
  });

  it("shows placeholder and never fakes zero when token chain fails", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockRejectedValueOnce(new Error("network"));

    const wrapper = await mountReport();
    const metrics = wrapper.find('[data-testid="session-token-metrics"]');
    expect(metrics.exists()).toBe(true);
    expect(metrics.text()).toContain("未获取到会话统计");
    expect(metrics.text()).not.toContain("0");
    expect(agentApi.getSession).not.toHaveBeenCalled();
    expect(wrapper.text()).not.toContain("成本（元）");
  });

  it("does not call task/session APIs when task_id is null", async () => {
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ task_id: null }));

    const wrapper = await mountReport();
    const metrics = wrapper.find('[data-testid="session-token-metrics"]');
    expect(metrics.text()).toContain("未获取到会话统计");
    expect(worksApi.getAnalysisTask).not.toHaveBeenCalled();
    expect(agentApi.getSession).not.toHaveBeenCalled();
    expect(metrics.text()).not.toContain("4560");
  });

  it("renders disabled placeholder controls when confidence requires manual confirmation", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ sub_confidence: 0.5 }));

    const wrapper = await mountReport();
    const confirmButton = wrapper.findAll("button").find((button) => button.text().includes("人工确认暂未开放"));

    expect(confirmButton).toBeDefined();
    expect(confirmButton?.attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("当前识别置信度偏低，人工确认提交功能将在后续版本开放。");
    expect(wrapper.text()).not.toContain("确认子类");
  });

  it("renders the five VL dimension reasons and algorithm source descriptions", async () => {
    const reasons = [
      "釉色匀净莹润，青花发色沉稳。",
      "缠枝莲纹层次清楚，分水过渡自然。",
      "青白对比清朗，釉面光泽柔和。",
      "瓶身比例舒展，双耳与肩线协调。",
      "沿用传统纹样，局部构图略有新意。",
    ];
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(
      makeResult({
        vl_review: {
          is_degraded: false,
          dimensions: {
            craftsmanship: { score: 4, reason: reasons[0] },
            design: { score: 4, reason: reasons[1] },
            material: { score: 5, reason: reasons[2] },
            technique: { score: 4, reason: reasons[3] },
            innovation: { score: 3, reason: reasons[4] },
          },
        },
      }),
    );

    const wrapper = await mountReport();
    const text = wrapper.text();
    for (const reason of reasons) {
      expect(text).toContain(reason);
    }
    for (const label of ["工艺水准", "设计表现", "材质呈现", "技法运用", "创新表现"]) {
      expect(text).toContain(label);
    }
    expect(wrapper.find('[data-testid="vl-dimension-details"]').exists()).toBe(true);
    expect(wrapper.findAll(".vl-detail-item")).toHaveLength(5);
    expect(text).not.toContain("VL 评价已降级");
    expect(text).toContain("VL 评价正常");
    expect(text).toContain("来源：视觉分类模型预测结果");
    expect(text).toContain("来源：风格分类模型概率输出（仅列模型识别显著风格）");
    expect(text).toContain("来源：视觉分类模型的复杂度预测输出");
    expect(text).toContain("来源：视觉语言模型（VL）评审成功时采用其质量评分，未调用或降级时采用分类模型的质量输出。");
    expect(text).toContain("来源：分类模型最后一层卷积特征的类激活热力图（Grad-CAM），用于展示模型关注的图像区域");
    expect(text).toContain("来源：视觉语言模型（VL）五维评审（1–5 分）");
    expect(text).toContain("LLM 文本生成与文献参考建议");
    expect(text).not.toContain("VL 评价已降级 / 暂无数据");
    expect(text).not.toContain("本次未返回该维文字评语");
  });

  it("replaces unknown standard model versions with a Chinese placeholder", async () => {
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(
      makeResult({
        task_id: null,
        model_version: {
          image: "unknown",
          vl: "UNKNOWN",
          text: "未记录",
          extra_encoder: "v2",
        },
      }),
    );

    const wrapper = await mountReport();
    const panel = wrapper.find('[data-testid="ai-trust-panel"]');
    const text = panel.text();

    expect(text).toContain("未记录版本信息");
    expect((text.match(/未记录版本信息/g) ?? []).length).toBe(3);
    expect(text.toLowerCase()).not.toContain("unknown");
    expect(text).toContain("extra_encoder");
    expect(text).toContain("v2");
  });

  it("renders em dash safely when sub type prediction and confidence are null", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ sub_type_pred: null, sub_confidence: null }));

    const wrapper = await mountReport();
    const text = wrapper.text();

    expect(text).toContain("图像分类模型识别");
    expect(text).toContain("子类");
    expect(text).toContain("—");
    expect(text).toContain("置信度 —");
  });

  it("retries task progress after failure instead of no-op polling", async () => {
    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ task_id: null }));
    vi.mocked(worksApi.getAnalysisTask).mockRejectedValueOnce(new Error("网络异常")).mockResolvedValueOnce(makeTask());

    const wrapper = await mountReport("/works/1/report?taskId=42");
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("网络异常");
    const retryButton = wrapper.findAll("button").find((button) => button.text().includes("重试跟踪进度"));
    expect(retryButton).toBeDefined();

    await retryButton?.trigger("click");
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(2);
    expect(wrapper.text()).not.toContain("网络异常");
    expect(worksApi.getAnalysisResult).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("图像分类模型识别");
  });

  it("offers a reload action when report loading fails without a task id", async () => {
    vi.mocked(worksApi.getAnalysisResult)
      .mockRejectedValueOnce(new Error("报告服务暂不可用"))
      .mockResolvedValueOnce(makeResult({ task_id: null }));

    const wrapper = await mountReport();
    expect(wrapper.text()).toContain("报告服务暂不可用");
    const reloadButton = wrapper.findAll("button").find((button) => button.text().includes("重新加载报告"));
    expect(reloadButton).toBeDefined();

    await reloadButton?.trigger("click");
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(worksApi.getAnalysisResult).toHaveBeenCalledTimes(2);
    expect(wrapper.text()).not.toContain("报告服务暂不可用");
    expect(wrapper.text()).toContain("图像分类模型识别");
  });

  it("shows a refresh action for an analyzing work without a task id", async () => {
    vi.mocked(worksApi.getWork).mockResolvedValueOnce({ ...makeWork(), status: "analyzing" });
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ task_id: null }));

    const wrapper = await mountReport();
    expect(wrapper.text()).toContain("分析任务进行中");
    expect(wrapper.text()).toContain("刷新状态");
    expect(wrapper.text()).toContain("返回作品管理");
    const refreshButton = wrapper.findAll("button").find((button) => button.text().includes("刷新状态"));
    expect(refreshButton).toBeDefined();

    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    await refreshButton?.trigger("click");
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(worksApi.getWork).toHaveBeenCalledTimes(2);
    expect(wrapper.text()).not.toContain("分析任务进行中");
    expect(wrapper.text()).toContain("图像分类模型识别");
  });

  it("stops old task tracking and ignores stale failures after switching to a report without taskId", async () => {
    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    vi.mocked(worksApi.getAnalysisResult).mockResolvedValue(makeResult({ task_id: null }));
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(
      makeTask({ task_id: 42, status: "running", phase: "analyzing", progress: 0.3 }),
    );
    const routerHolder: { current?: Router } = {};

    const wrapper = await mountReport("/works/1/report?taskId=42", {
      onRouter: (value) => {
        routerHolder.current = value;
      },
    });
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);
    const stopCallsBeforeLeave = taskProgressHarness.stopCalls;

    await routerHolder.current?.push("/works/1/report");
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(taskProgressHarness.stopCalls).toBeGreaterThan(stopCallsBeforeLeave);
    expect(worksApi.getAnalysisTask).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("图像分类模型识别");
    expect(wrapper.text()).not.toContain("分析任务进度");

    taskProgressHarness.onFailed?.("旧任务 401 失败");
    await flushPromises();
    expect(wrapper.text()).not.toContain("旧任务 401 失败");
  });

  it("reloads work details together with task progress when retrying a task-backed report", async () => {
    let workShouldFail = true;
    vi.mocked(worksApi.getWork).mockImplementation(() =>
      workShouldFail ? Promise.reject(new Error("作品加载失败")) : Promise.resolve(makeWork()),
    );
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(
      makeTask({ task_id: 42, status: "running", phase: "analyzing", progress: 0.3 }),
    );

    const wrapper = await mountReport("/works/1/report?taskId=42");
    const getWorkCallsBeforeRetry = vi.mocked(worksApi.getWork).mock.calls.length;
    expect(getWorkCallsBeforeRetry).toBeGreaterThanOrEqual(1);
    expect(wrapper.text()).not.toContain("青花山水纹梅瓶");
    const retryButton = wrapper.findAll("button").find((button) => button.text().includes("重试跟踪进度"));
    expect(retryButton).toBeDefined();

    workShouldFail = false;
    await retryButton?.trigger("click");
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(vi.mocked(worksApi.getWork).mock.calls.length).toBeGreaterThan(getWorkCallsBeforeRetry);
    expect(wrapper.text()).toContain("青花山水纹梅瓶");
  });

  it("mounts the evidence panel with anchor links and highlights the matching citation card", async () => {
    vi.mocked(worksApi.getAnalysisTask).mockResolvedValue(makeTask());
    vi.mocked(agentApi.getSession).mockResolvedValue(makeAgentSession());

    const wrapper = await mountReport();
    const panel = wrapper.find('[data-testid="ai-evidence-panel"]');
    expect(panel.exists()).toBe(true);
    expect(panel.attributes("id")).toBe("evidence-panel-anchor");
    expect(wrapper.find('[data-testid="evidence-jump-link"]').attributes("href")).toBe("#evidence-panel-anchor");
    expect(wrapper.find('[data-testid="evidence-jump-link"]').text()).toBe("三证依据");
    expect(wrapper.find("#report-media-anchor").exists()).toBe(true);

    const suggestionItem = wrapper.find('.suggestion-item[data-citation-key="chunk-17"]');
    expect(suggestionItem.exists()).toBe(true);
    expect(panel.text()).toContain("青花瓷烧制规范");
    expect(panel.text()).toContain("知识条目编号：101");
    expect(panel.text()).toContain("分块编号：17");

    const scrollSpy = vi.fn();
    suggestionItem.element.scrollIntoView = scrollSpy;
    const jumpButton = panel.find('[data-testid="evidence-citation-jump"]');
    expect(jumpButton.exists()).toBe(true);
    await jumpButton.trigger("click");
    await nextTick();

    expect(scrollSpy).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
    expect(suggestionItem.classes()).toContain("is-evidence-highlighted");
  });
});
