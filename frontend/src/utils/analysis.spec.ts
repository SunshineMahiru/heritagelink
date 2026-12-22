import { describe, expect, it } from "vitest";

import { extractVlDimensions, getSuggestionPriorityMeta, isVlDegraded } from "./analysis";

const completeReview = {
  is_degraded: false,
  craft_completeness: { score: 4, reason: "器型规整" },
  pattern_standard: { score: 5, reason: "缠枝莲纹清晰" },
  color_harmony: { score: 4, reason: "青花发色沉稳" },
  form_composition: { score: 4, reason: "构图饱满" },
  innovation: { score: 3, reason: "传统题材为主" },
};

describe("analysis utils", () => {
  it("extracts five VL dimensions in fixed order", () => {
    const dims = extractVlDimensions(completeReview);
    expect(dims?.map((item) => item.label)).toEqual(["工艺完成度", "纹样/针法规范性", "配色", "器型/构图", "创新性"]);
    expect(dims?.[0].score).toBe(4);
    expect(isVlDegraded(completeReview)).toBe(false);
  });

  it("supports dimensions provided as a list", () => {
    const dims = extractVlDimensions({
      dimensions: [
        { key: "innovation", score: 2, reason: "创新有限" },
        { key: "craft_completeness", score: 5, reason: "完成度高" },
        { key: "pattern_standard", score: 4, reason: "针法规范" },
        { key: "color_harmony", score: 4, reason: "配色协调" },
        { key: "form_composition", score: 3, reason: "构图一般" },
      ],
    });
    expect(dims?.map((item) => item.key)).toEqual([
      "craft_completeness",
      "pattern_standard",
      "color_harmony",
      "form_composition",
      "innovation",
    ]);
    expect(dims?.[4].score).toBe(2);
  });

  it("treats degraded or incomplete reviews as unavailable", () => {
    expect(extractVlDimensions(null)).toBeNull();
    expect(isVlDegraded(null)).toBe(true);
    expect(extractVlDimensions({ ...completeReview, is_degraded: true })).toBeNull();
    expect(extractVlDimensions({ craft_completeness: { score: 4, reason: "" } })).toBeNull();
    expect(extractVlDimensions({ ...completeReview, color_harmony: { score: 9, reason: "越界" } })).toBeNull();
  });

  it("maps suggestion priorities", () => {
    expect(getSuggestionPriorityMeta("high").label).toBe("高优先级");
    expect(getSuggestionPriorityMeta("medium").tagType).toBe("warning");
    expect(getSuggestionPriorityMeta(undefined).label).toBe("一般");
  });
});
