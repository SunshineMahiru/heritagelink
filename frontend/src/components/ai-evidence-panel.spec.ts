import { mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnalysisResult, AnalysisSuggestionReference, MarketMatch, WorkDetail } from "../api/types";
import AiEvidencePanel from "./ai-evidence-panel.vue";

const wrappers: VueWrapper[] = [];

function makeReference(reference: AnalysisSuggestionReference & { excerpt?: string }): AnalysisSuggestionReference {
  return reference;
}

function makeResult(overrides: Partial<AnalysisResult> = {}): AnalysisResult {
  return {
    work_id: 1,
    task_id: 42,
    craft_type_pred: "ceramic",
    craft_confidence: 0.92,
    sub_type_pred: "blue_and_white",
    sub_confidence: 0.88,
    style_tags: [],
    complexity_score: 72,
    quality_score: 85,
    grad_cam_urls: ["/signed/gradcam-1.png"],
    vl_review: {
      is_degraded: false,
      dimensions: {
        craftsmanship: { score: 4, reason: "工艺完整" },
        design: { score: 4, reason: "纹样协调" },
        material: { score: 4, reason: "材质呈现稳定" },
        technique: { score: 4, reason: "技法清楚" },
        innovation: { score: 4, reason: "有新意" },
      },
    },
    suggestions: [
      {
        title: "改进纹样均匀度",
        detail: "建议在分水渲染时注意层次过渡。",
        reference: makeReference({
          doc_id: 101,
          chunk_id: 17,
          title: "青花瓷烧制规范",
          source: "非遗网",
          excerpt:
            "青花瓷分水应控制料水比例与运笔节奏，使纹样层次由深到浅自然过渡，并在施釉前保持坯体干燥洁净，避免因水分不均造成发色斑驳或烧成后色泽灰暗。",
        }),
      },
    ],
    model_version: { image: "efficientnet_b0-v4", vl: "qwen3-vl-plus", text: "qwen-plus" },
    inference_time: 2.3,
    created_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makeWork(overrides: Partial<WorkDetail> = {}): WorkDetail {
  return {
    id: 1,
    title: "青花山水纹梅瓶",
    craft_type: "ceramic",
    sub_type: "blue_and_white",
    style_tags: ["traditional_pattern"],
    status: "analyzed",
    review_status: "approved",
    primary_image: {
      image_id: 1,
      original_url: "/signed/original-1.png",
      thumbnail_url: "/signed/original-1-thumb.png",
      sort_order: 1,
      is_primary: true,
      width: 800,
      height: 600,
      file_size: 1024,
    },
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
    ...overrides,
  };
}

function makeMatch(id: number, score: number): MarketMatch {
  return {
    match_id: id,
    work_id: 1,
    buyer: {
      buyer_id: 300 + id,
      display_name: `买家 ${id}`,
      buyer_type: "brand",
      company_name: `机构 ${id}`,
      interested_crafts: ["ceramic"],
    },
    match_score: score,
    match_reason: `匹配理由 ${id}`,
    status: "suggested",
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:00:00Z",
    data_deadline: "2026-12-20",
  };
}

function mountPanel(props: Record<string, unknown>): VueWrapper {
  const wrapper = mount(AiEvidencePanel, {
    props: props as never,
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  return wrapper;
}

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) {
    wrapper.unmount();
  }
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("ai-evidence-panel", () => {
  it("renders the three evidence sections from real props and caps buyer matches at three", () => {
    const wrapper = mountPanel({
      result: makeResult({
        suggestions: [
          {
            title: "建议一",
            reference: makeReference({
              doc_id: 101,
              chunk_id: 17,
              title: "青花瓷烧制规范",
              source: "非遗网",
              excerpt: "青花瓷分水应控制料水比例与运笔节奏，使纹样层次由深到浅自然过渡。",
            }),
          },
        ],
      }),
      work: makeWork(),
      pricing: {
        pricing_id: 9,
        work_id: 1,
        currency: "CNY",
        amount_unit: "元",
        hours_unit: "小时",
        material_cost: "320.00",
        hours_spent: "12",
        hourly_rate: "80.00",
        suggested_min: "900.00",
        suggested_max: "1100.00",
        suggested_price: "1000.00",
        pricing_logic: "成本底线 + 市场样本中位数加权",
        limitations: ["未包含税费与物流"],
        factors: [{ factor: "材料与人工成本", weight: 0.4, impact: "成本底线 1280 元" }],
        formula_version: "pricing-v1",
        input_snapshot: {
          material_cost: "320.00",
          hours_spent: "12",
          hourly_rate: "80.00",
          complexity_score: 72,
          market_sample_count: 25,
          market_median: "980.00",
          empty_field: null,
          blank_text: "  ",
        },
        data_deadline: "2026-12-20",
        disclaimer: "基于人工整理样本，非实时行情",
        created_at: "2026-12-27T10:00:00Z",
      },
      matches: [makeMatch(1, 0.92), makeMatch(2, 0.85), makeMatch(3, 0.8), makeMatch(4, 0.7)],
    });

    expect(wrapper.find('[data-testid="evidence-image-algorithm"]').text()).toContain("图像与算法依据");
    const imageText = wrapper.find('[data-testid="evidence-image-algorithm"]').text();
    expect(imageText).toContain("预测子类");
    expect(imageText).toContain("青花瓷");
    expect(imageText).toContain("88.0%");
    expect(imageText).toContain("efficientnet_b0-v4");
    expect(imageText).toContain("qwen3-vl-plus");
    expect(wrapper.find('[data-testid="evidence-media-original"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="evidence-media-heatmap"]').exists()).toBe(true);

    const knowledgeText = wrapper.find('[data-testid="evidence-knowledge"]').text();
    expect(knowledgeText).toContain("青花瓷烧制规范");
    expect(knowledgeText).toContain("非遗网");
    expect(knowledgeText).toContain("知识条目编号：101");
    expect(knowledgeText).toContain("分块编号：17");
    expect(knowledgeText).toContain("青花瓷分水应控制料水比例与运笔节奏");

    const pricingText = wrapper.find('[data-testid="evidence-pricing-market"]').text();
    expect(pricingText).toContain("建议价");
    expect(pricingText).toContain("¥1000.00");
    expect(pricingText).toContain("建议区间");
    expect(pricingText).toContain("¥900.00 – ¥1100.00");
    expect(pricingText).toContain("公式版本");
    expect(pricingText).toContain("pricing-v1");
    expect(pricingText).toContain("材料成本");
    expect(pricingText).toContain("320.00");
    expect(pricingText).toContain("投入工时");
    expect(pricingText).toContain("12");
    expect(pricingText).toContain("小时费率");
    expect(pricingText).toContain("80.00");
    expect(pricingText).toContain("复杂度评分");
    expect(pricingText).toContain("72");
    expect(pricingText).toContain("行情中位价");
    expect(pricingText).toContain("980.00");
    expect(pricingText).not.toContain("empty_field");
    expect(pricingText).not.toContain("blank_text");
    expect(pricingText).toContain("定价逻辑");
    expect(pricingText).toContain("成本底线 + 市场样本中位数加权");
    expect(pricingText).toContain("材料与人工成本 · 权重 0.4：成本底线 1280 元");
    expect(pricingText).toContain("数据截止：2026-12-20");
    expect(pricingText).toContain("非实时行情声明：基于人工整理样本，非实时行情");
    expect(wrapper.findAll(".evidence-match-item")).toHaveLength(3);
    expect(wrapper.findAll(".evidence-match-item").map((item) => item.text())).toEqual([
      expect.stringContaining("买家 1"),
      expect.stringContaining("买家 2"),
      expect.stringContaining("买家 3"),
    ]);
    expect(pricingText).toContain("匹配度 92%");
    expect(pricingText).toContain("匹配理由 1");
    expect(pricingText).not.toContain("买家 4");
  });

  it("hides absent fields and shows honest empty states without fake defaults", () => {
    const wrapper = mountPanel({
      result: makeResult({
        sub_type_pred: null,
        sub_confidence: null,
        grad_cam_urls: [],
        suggestions: [],
        model_version: {},
        vl_review: null,
      }),
      work: makeWork({ primary_image: null, images: [], price_min: null, price_max: null }),
      matches: [],
    });

    const imageText = wrapper.find('[data-testid="evidence-image-algorithm"]').text();
    expect(imageText).toContain("当前报告未返回可展示的图像与算法字段");
    expect(imageText).not.toContain("预测子类");
    expect(imageText).not.toContain("子类置信度");
    expect(imageText).not.toContain("图像模型");
    expect(imageText).not.toContain("视觉模型（VL）");
    expect(imageText).not.toContain("—");
    expect(wrapper.find('[data-testid="evidence-media-original"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="evidence-media-heatmap"]').exists()).toBe(false);

    expect(wrapper.find('[data-testid="evidence-knowledge"]').text()).toContain("本次报告未附带知识库引用");
    const pricingText = wrapper.find('[data-testid="evidence-pricing-market"]').text();
    expect(pricingText).toContain("当前报告页未加载定价建议公式与行情参数");
    expect(pricingText).toContain("当前暂无生成买家匹配记录，定价依据见上方成本与行情参数");
    expect(pricingText).not.toContain("建议价");
    expect(pricingText).not.toContain("公式版本");
    expect(pricingText).not.toContain("输入快照");
    expect(pricingText).not.toContain("非实时行情声明");
    expect(pricingText).not.toContain("—");
  });

  it("falls back to real work price range and hides missing pricing detail when pricing is absent", () => {
    const wrapper = mountPanel({
      result: makeResult(),
      work: makeWork({ price_min: "1280.00", price_max: "1680.00" }),
      matches: [],
    });
    const pricingText = wrapper.find('[data-testid="evidence-pricing-market"]').text();
    expect(pricingText).toContain("作品已记录价格区间");
    expect(pricingText).toContain("¥1280.00 – ¥1680.00");
    expect(pricingText).not.toContain("建议价");
    expect(pricingText).not.toContain("公式版本");
  });

  it("deduplicates references by chunk_id/doc_id, truncates long excerpts and scrolls to anchors", async () => {
    const longExcerpt = "分水".repeat(90);
    const wrapper = mountPanel({
      result: makeResult({
        suggestions: [
          {
            title: "建议一",
            reference: makeReference({
              doc_id: 101,
              chunk_id: 17,
              title: "青花瓷烧制规范",
              source: "非遗网",
              excerpt: longExcerpt,
            }),
          },
          {
            title: "建议二",
            reference: { doc_id: 101, chunk_id: 17, title: "重复引用", source: "非遗网" },
          },
          {
            title: "建议三",
            reference: { doc_id: 202, chunk_id: 28, title: "粉彩装饰工艺", source: "非遗网" },
          },
          {
            title: "建议四",
            reference: "仅字符串参考文献",
          },
        ],
      }),
      work: makeWork(),
      matches: [],
    });

    const knowledge = wrapper.find('[data-testid="evidence-knowledge"]');
    expect(wrapper.findAll(".evidence-citation-item")).toHaveLength(3);
    expect(knowledge.text()).toContain("青花瓷烧制规范");
    expect(knowledge.text()).toContain("粉彩装饰工艺");
    expect(knowledge.text()).toContain("仅字符串参考文献");
    const excerptText = wrapper.find(".evidence-excerpt").text();
    expect(excerptText.endsWith("…")).toBe(true);
    expect([...excerptText].length).toBeLessThanOrEqual(97);

    const citationTarget = document.createElement("div");
    citationTarget.dataset.citationKey = "chunk-17";
    const citationScroll = vi.fn();
    citationTarget.scrollIntoView = citationScroll;
    document.body.appendChild(citationTarget);

    const mediaTarget = document.createElement("div");
    mediaTarget.id = "report-media-anchor";
    const mediaScroll = vi.fn();
    mediaTarget.scrollIntoView = mediaScroll;
    document.body.appendChild(mediaTarget);

    await wrapper.find(".evidence-citation-jump").trigger("click");
    expect(citationScroll).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
    expect(wrapper.emitted("focus-citation")?.[0]).toEqual(["chunk-17"]);

    await wrapper.find('[data-testid="evidence-media-original"]').trigger("click");
    expect(mediaScroll).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
    expect(wrapper.emitted("focus-media")).toHaveLength(1);
  });

  it("renders VL degraded badges and backend degraded reasons only when present", () => {
    const wrapper = mountPanel({
      result: makeResult({ vl_review: { is_degraded: true } }),
      degradedReasons: ["知识向量检索降级"],
      matches: [],
    });
    const imageText = wrapper.find('[data-testid="evidence-image-algorithm"]').text();
    expect(imageText).toContain("VL 评价已降级");
    expect(imageText).toContain("存在降级标记");
    expect(imageText).toContain("知识向量检索降级");

    const cleanWrapper = mountPanel({
      result: makeResult(),
      matches: [],
    });
    expect(cleanWrapper.find('[data-testid="evidence-degraded-badge"]').exists()).toBe(false);
    expect(cleanWrapper.text()).not.toContain("存在降级标记");
  });
});
