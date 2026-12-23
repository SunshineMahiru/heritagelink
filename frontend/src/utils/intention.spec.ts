import { describe, expect, it } from "vitest";

import { buildIntentionPayload, todayDateString, validateContactValue } from "./intention";

function baseForm(overrides: Partial<Parameters<typeof buildIntentionPayload>[0]> = {}) {
  return {
    message: "希望采购一件用于品牌联名开发",
    contactMethod: "phone" as const,
    contactValue: "13800138000",
    quantity: "2",
    intendedPrice: "2600.00",
    expectedDeliveryAt: "2026-12-30",
    ...overrides,
  };
}

describe("intention utils", () => {
  it("validates contact values by method", () => {
    expect(validateContactValue("phone", "13800138000")).toBeNull();
    expect(validateContactValue("phone", "12345")).toContain("手机号");
    expect(validateContactValue("email", "buyer@example.com")).toBeNull();
    expect(validateContactValue("email", "not-an-email")).toContain("邮箱");
    expect(validateContactValue("wechat", "wx_heritage")).toBeNull();
    expect(validateContactValue("other", "  ")).toContain("1～100");
  });

  it("builds a valid intention payload", () => {
    const { payload, error } = buildIntentionPayload(baseForm(), "2026-12-23");
    expect(error).toBeNull();
    expect(payload).toEqual({
      message: "希望采购一件用于品牌联名开发",
      contact_method: "phone",
      contact_value: "13800138000",
      quantity: 2,
      intended_price: "2600.00",
      expected_delivery_at: "2026-12-30",
    });
  });

  it("allows optional fields to be empty", () => {
    const { payload, error } = buildIntentionPayload(
      baseForm({ quantity: "", intendedPrice: "", expectedDeliveryAt: "" }),
      "2026-12-23",
    );
    expect(error).toBeNull();
    expect(payload?.quantity).toBeNull();
    expect(payload?.intended_price).toBeNull();
    expect(payload?.expected_delivery_at).toBeNull();
  });

  it("rejects invalid message, quantity, price and past delivery dates", () => {
    expect(buildIntentionPayload(baseForm({ message: " " }), "2026-12-23").error).toContain("意向说明");
    expect(buildIntentionPayload(baseForm({ quantity: "1.5" }), "2026-12-23").error).toContain("采购数量");
    expect(buildIntentionPayload(baseForm({ intendedPrice: "-1" }), "2026-12-23").error).toContain("期望单价");
    expect(buildIntentionPayload(baseForm({ expectedDeliveryAt: "2026-12-22" }), "2026-12-23").error).toContain(
      "不得早于当天",
    );
    expect(buildIntentionPayload(baseForm({ expectedDeliveryAt: "2026/12/30" }), "2026-12-23").error).toContain(
      "YYYY-MM-DD",
    );
  });

  it("formats today's date as YYYY-MM-DD", () => {
    expect(todayDateString(new Date(2026, 11, 23))).toBe("2026-12-23");
  });
});
