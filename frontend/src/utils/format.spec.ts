import { describe, expect, it } from "vitest";

import { formatDuration } from "./format";

describe("format utils", () => {
  it("formats duration with two decimals and a space before the unit", () => {
    expect(formatDuration(3.846)).toBe("3.85 s");
    expect(formatDuration(0)).toBe("0.00 s");
    expect(formatDuration(14.36)).toBe("14.36 s");
  });

  it("returns an em dash for missing or invalid durations", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(undefined)).toBe("—");
    expect(formatDuration(Number.NaN)).toBe("—");
    expect(formatDuration(Number.POSITIVE_INFINITY)).toBe("—");
  });
});
