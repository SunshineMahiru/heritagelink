import { describe, expect, it } from "vitest";

import { getBuyerTypeLabel, getDocTypeLabel } from "./taxonomy";

describe("taxonomy enum labels", () => {
  it("maps buyer types to Chinese labels", () => {
    expect(getBuyerTypeLabel("brand")).toBe("品牌方");
    expect(getBuyerTypeLabel("platform")).toBe("平台 / 渠道");
    expect(getBuyerTypeLabel("collector")).toBe("收藏者");
    expect(getBuyerTypeLabel("designer")).toBe("设计师");
    expect(getBuyerTypeLabel("other")).toBe("其他");
  });

  it("maps knowledge doc types to Chinese labels", () => {
    expect(getDocTypeLabel("technique")).toBe("工艺技法");
    expect(getDocTypeLabel("history")).toBe("历史沿革");
    expect(getDocTypeLabel("market")).toBe("市场行情");
    expect(getDocTypeLabel("policy")).toBe("政策法规");
    expect(getDocTypeLabel("case")).toBe("案例资料");
  });

  it("never exposes raw English codes for unknown values", () => {
    expect(getBuyerTypeLabel("unknown_buyer")).toBe("其他渠道");
    expect(getDocTypeLabel("unknown_doc")).toBe("其他资料");
    expect(getBuyerTypeLabel("unknown_buyer")).not.toBe("unknown_buyer");
    expect(getDocTypeLabel("unknown_doc")).not.toBe("unknown_doc");
    expect(getBuyerTypeLabel(null)).toBe("—");
    expect(getDocTypeLabel(undefined)).toBe("—");
  });
});
