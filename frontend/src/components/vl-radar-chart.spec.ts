import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import VlRadarChart from "./vl-radar-chart.vue";

const review = {
  is_degraded: false,
  craft_completeness: { score: 4, reason: "器型规整" },
  pattern_standard: { score: 5, reason: "纹样清晰" },
  color_harmony: { score: 4, reason: "发色沉稳" },
  form_composition: { score: 4, reason: "构图饱满" },
  innovation: { score: 3, reason: "以传统题材为主" },
};

describe("VlRadarChart", () => {
  it("shows a degraded placeholder instead of fake scores", () => {
    const wrapper = mount(VlRadarChart, { props: { review: null } });

    expect(wrapper.find("[data-testid='vl-radar-degraded']").exists()).toBe(true);
    expect(wrapper.text()).toContain("不展示虚构评分");
    expect(wrapper.find("svg").exists()).toBe(false);
  });

  it("hides scores when the review is explicitly degraded", () => {
    const wrapper = mount(VlRadarChart, { props: { review, isDegraded: true } });

    expect(wrapper.find("[data-testid='vl-radar-degraded']").exists()).toBe(true);
    expect(wrapper.text()).not.toContain("4 / 5");
  });

  it("renders the five-dimension radar and reasons", () => {
    const wrapper = mount(VlRadarChart, { props: { review } });

    expect(wrapper.find("svg").exists()).toBe(true);
    expect(wrapper.findAll("polygon")).toHaveLength(4);
    expect(wrapper.text()).toContain("工艺完成度");
    expect(wrapper.text()).toContain("5 / 5");
    expect(wrapper.text()).toContain("以传统题材为主");
  });
});
