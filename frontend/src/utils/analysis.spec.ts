import { describe, expect, it } from "vitest";

import { extractVlDimensions, getSuggestionPriorityMeta, isVlDegraded } from "./analysis";

const completeReview = {
  is_degraded: false,
  craftsmanship: { score: 4, reason: "器型规整" },
  design: { score: 5, reason: "缠枝莲纹清晰" },
  material: { score: 4, reason: "青花发色沉稳" },
  technique: { score: 4, reason: "分水层次自然" },
  innovation: { score: 3, reason: "传统题材为主" },
};

describe("analysis utils", () => {
  it("extracts five VL dimensions in fixed order", () => {
    const dims = extractVlDimensions(completeReview);
    expect(dims?.map((item) => item.label)).toEqual(["工艺水准", "设计表现", "材质呈现", "技法运用", "创新表现"]);
    expect(dims?.[0].score).toBe(4);
    expect(isVlDegraded(completeReview)).toBe(false);
  });

  it("supports dimensions provided as a list", () => {
    const dims = extractVlDimensions({
      dimensions: [
        { key: "innovation", score: 2, reason: "创新有限" },
        { key: "craftsmanship", score: 5, reason: "完成度高" },
        { key: "design", score: 4, reason: "针法规范" },
        { key: "material", score: 4, reason: "配色协调" },
        { key: "technique", score: 3, reason: "构图一般" },
      ],
    });
    expect(dims?.map((item) => item.key)).toEqual(["craftsmanship", "design", "material", "technique", "innovation"]);
    expect(dims?.[4].score).toBe(2);
  });

  it("accepts the backend nested five-dimension review shape", () => {
    const reasons = [
      "釉色匀净莹润，青花发色沉稳。",
      "缠枝莲纹层次清楚，分水过渡自然。",
      "青白对比清朗，釉面光泽柔和。",
      "瓶身比例舒展，双耳与肩线协调。",
      "沿用传统纹样，局部构图略有新意。",
    ];
    const review = {
      is_degraded: false,
      dimensions: {
        craftsmanship: { score: 4, reason: reasons[0] },
        design: { score: 4, reason: reasons[1] },
        material: { score: 5, reason: reasons[2] },
        technique: { score: 4, reason: reasons[3] },
        innovation: { score: 3, reason: reasons[4] },
      },
    };

    expect(isVlDegraded(review)).toBe(false);
    const dims = extractVlDimensions(review);
    expect(dims).toHaveLength(5);
    expect(dims?.map((item) => item.key)).toEqual(["craftsmanship", "design", "material", "technique", "innovation"]);
    expect(dims?.map((item) => item.label)).toEqual(["工艺水准", "设计表现", "材质呈现", "技法运用", "创新表现"]);
    expect(dims?.map((item) => item.reason)).toEqual(reasons);
  });

  it("treats degraded or incomplete reviews as unavailable", () => {
    expect(extractVlDimensions(null)).toBeNull();
    expect(isVlDegraded(null)).toBe(true);
    expect(extractVlDimensions({ ...completeReview, is_degraded: true })).toBeNull();
    expect(extractVlDimensions({ craftsmanship: { score: 4, reason: "" } })).toBeNull();
    expect(extractVlDimensions({ ...completeReview, material: { score: 9, reason: "越界" } })).toBeNull();
  });

  it("maps suggestion priorities", () => {
    expect(getSuggestionPriorityMeta("high").label).toBe("高优先级");
    expect(getSuggestionPriorityMeta("medium").tagType).toBe("warning");
    expect(getSuggestionPriorityMeta(undefined).label).toBe("一般");
  });
});
