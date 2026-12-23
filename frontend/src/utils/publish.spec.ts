import { describe, expect, it, vi } from "vitest";

import {
  copyTextToClipboard,
  getContentTypeLabel,
  getDraftStatusLabel,
  isValidDecimalMoney,
  isValidPriceRange,
} from "./publish";

describe("publish utils", () => {
  it("maps content types and draft statuses", () => {
    expect(getContentTypeLabel("ecommerce")).toBe("电商详情");
    expect(getContentTypeLabel("social")).toBe("社交媒体");
    expect(getContentTypeLabel("exhibition")).toBe("展览介绍");
    expect(getContentTypeLabel("unknown")).toBe("unknown");
    expect(getDraftStatusLabel("published")).toBe("已发布");
    expect(getDraftStatusLabel(null)).toBe("—");
  });

  it("validates money and price ranges", () => {
    expect(isValidDecimalMoney("1200")).toBe(true);
    expect(isValidDecimalMoney("1200.50")).toBe(true);
    expect(isValidDecimalMoney("-1")).toBe(false);
    expect(isValidDecimalMoney("12.345")).toBe(false);
    expect(isValidPriceRange("100", "200")).toBe(true);
    expect(isValidPriceRange("200", "100")).toBe(false);
    expect(isValidPriceRange("abc", "100")).toBe(false);
  });

  it("copies text using the clipboard API and reports failure", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    await expect(copyTextToClipboard("hello", { writeText })).resolves.toBe(true);
    expect(writeText).toHaveBeenCalledWith("hello");

    const failing = vi.fn().mockRejectedValue(new Error("denied"));
    await expect(copyTextToClipboard("hello", { writeText: failing })).resolves.toBe(false);
    await expect(copyTextToClipboard("hello", {})).resolves.toBe(false);
  });
});
