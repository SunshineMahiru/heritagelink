import { describe, expect, it } from "vitest";

import { getConfidenceMeta, getConfidenceTier, getTaskPhaseLabel, getWorkStatusMeta } from "./status";

describe("status utils", () => {
  it("maps confidence to the three-tier rule", () => {
    expect(getConfidenceTier(0.95)).toBe("accept");
    expect(getConfidenceTier(0.8)).toBe("accept");
    expect(getConfidenceTier(0.799)).toBe("suggest");
    expect(getConfidenceTier(0.6)).toBe("suggest");
    expect(getConfidenceTier(0.599)).toBe("confirm");
    expect(getConfidenceTier(0)).toBe("confirm");
  });

  it("treats missing or NaN confidence as needing confirmation", () => {
    expect(getConfidenceTier(null)).toBe("confirm");
    expect(getConfidenceTier(Number.NaN)).toBe("confirm");
    expect(getConfidenceMeta(null).label).toBe("请确认工艺类型");
  });

  it("returns labels for confidence tiers", () => {
    expect(getConfidenceMeta(0.9).label).toBe("自动接受");
    expect(getConfidenceMeta(0.7).label).toBe("建议确认");
    expect(getConfidenceMeta(0.5).label).toBe("请确认工艺类型");
    expect(getConfidenceMeta(0.5).message).toBe("模型置信度偏低，当前识别结果仅供参考。");
  });

  it("maps work status and task phase labels", () => {
    expect(getWorkStatusMeta("analyzed")).toEqual({ label: "已分析", tagType: "primary" });
    expect(getWorkStatusMeta("unknown-status")).toEqual({ label: "未知", tagType: "info" });
    expect(getTaskPhaseLabel("searching")).toBe("检索技艺知识库");
    expect(getTaskPhaseLabel("x")).toBe("处理中");
  });
});
