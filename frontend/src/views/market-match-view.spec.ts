import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElTable, ElTableColumn, ElTag } from "element-plus";
import { h } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { MarketMatch, MarketTrend, WorkDetail } from "../api/types";
import MarketMatchView from "./market-match-view.vue";

vi.mock("../api/market", () => ({
  marketApi: {
    getTrends: vi.fn(),
    getMatches: vi.fn(),
    createPricing: vi.fn(),
    confirmPricing: vi.fn(),
  },
}));

vi.mock("../api/works", () => ({
  worksApi: {
    getWork: vi.fn(),
  },
}));

import { marketApi } from "../api/market";
import { worksApi } from "../api/works";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [{ path: "/works/:workId(\\d+)/market", name: "market-match", component: DummyView }];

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
    price_min: "128000.00",
    price_max: "256800.00",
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

function makeTrend(): MarketTrend {
  return {
    trend_summary: "近 6 个月同子类样本价格稳定，青花分水工艺溢价明显。",
    price_range: {
      min: "12800.00",
      max: "68000.00",
      median: "32000.00",
      q1: "20000.00",
      q3: "48000.00",
    },
    hot_styles: [
      { code: "traditional_pattern", sample_count: 15 },
      { code: "antique_replica", sample_count: 10 },
    ],
    demand_level: "medium",
    sample_count: 25,
    data_deadline: "2026-12-20",
    disclaimer: "基于人工整理样本，非实时行情",
    sources: [{ source_url: "https://example.invalid/market-sample", collected_at: "2026-12-20" }],
  };
}

function makeMatches(): MarketMatch[] {
  return [
    {
      match_id: 501,
      work_id: 1,
      buyer: {
        buyer_id: 301,
        display_name: "雅集瓷坊",
        buyer_type: "brand",
        company_name: "雅集瓷坊文创有限公司",
        interested_crafts: ["ceramic", "embroidery"],
      },
      match_score: 0.92,
      match_reason: "长期关注青花瓷与粉彩瓷品类，采购预算与参考定价区间匹配。",
      status: "suggested",
      created_at: "2026-12-27T10:00:00Z",
      updated_at: "2026-12-27T10:00:00Z",
      data_deadline: "2026-12-20",
    },
    {
      match_id: 502,
      work_id: 1,
      buyer: {
        buyer_id: 302,
        display_name: "云上茶器集采",
        buyer_type: "platform",
        company_name: "云上茶器电商平台",
        interested_crafts: ["ceramic"],
      },
      match_score: 0.85,
      match_reason: "平台茶器类目有稳定采购需求，偏好传统纹样与青花分水技法。",
      status: "suggested",
      created_at: "2026-12-27T10:05:00Z",
      updated_at: "2026-12-27T10:05:00Z",
      data_deadline: "2026-12-20",
    },
  ];
}

const wrappers: VueWrapper[] = [];

async function mountMarket() {
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push("/works/1/market");
  await router.isReady();
  const wrapper = mount(MarketMatchView, {
    global: {
      plugins: [router],
      components: { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElTable, ElTableColumn, ElTag },
      directives: { loading: {} },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  await flushPromises();
  return { wrapper, router };
}

describe("market-match-view", () => {
  beforeEach(() => {
    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    vi.mocked(marketApi.getTrends).mockResolvedValue(makeTrend());
    vi.mocked(marketApi.getMatches).mockResolvedValue({
      items: [],
      page: 1,
      page_size: 10,
      total: 0,
      total_pages: 0,
    });
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    vi.resetAllMocks();
  });

  it("renders the 25-sample trend and an honest empty match state without misleading sample copy", async () => {
    const { wrapper } = await mountMarket();
    const text = wrapper.text();

    expect(text).toContain("样本数 25");
    expect(text).toContain("¥12800.00");
    expect(text).toContain("¥68000.00");
    expect(text).toContain("¥32000.00");
    expect(marketApi.getTrends).toHaveBeenCalledWith({
      craft_type: "ceramic",
      sub_type: "blue_and_white",
      time_range: "6m",
    });
    expect(marketApi.getMatches).toHaveBeenCalledWith(1, { page: 1, page_size: 10 });
    expect(text).not.toContain("样本不足，暂无匹配建议");
    expect(text).toContain("暂未生成买家匹配记录");
    expect(text).toContain("当前作品尚未生成已计算的买家匹配结果");
    expect(text).toContain("左侧参考价格区间来自同工艺历史行情样本统计，不受影响");
    expect(text).toContain("您仍可继续使用下方定价建议与确认功能");
  });

  it("renders buyer matches with names, score and reasons when backend returns records", async () => {
    vi.mocked(marketApi.getMatches).mockResolvedValue({
      items: makeMatches(),
      page: 1,
      page_size: 10,
      total: 2,
      total_pages: 1,
    });

    const { wrapper } = await mountMarket();
    const text = wrapper.text();

    expect(text).toContain("雅集瓷坊");
    expect(text).toContain("云上茶器集采");
    expect(text).toContain("匹配度 92%");
    expect(text).toContain("匹配度 85%");
    expect(text).toContain("长期关注青花瓷与粉彩瓷品类，采购预算与参考定价区间匹配。");
    expect(text).toContain("平台茶器类目有稳定采购需求，偏好传统纹样与青花分水技法。");
    expect(text).not.toContain("暂未生成买家匹配记录");
  });
});
