import { describe, expect, it } from "vitest";

import router from "./index";

describe("router ai-assistant route", () => {
  it("registers ai-assistant route with expected path and meta", () => {
    const records = router.getRoutes().filter((record) => record.name === "ai-assistant");
    expect(records).toHaveLength(1);

    const resolved = router.resolve({ name: "ai-assistant" });
    expect(resolved.path).toBe("/assistant");
    expect(resolved.meta.title).toBe("AI 助手");
    expect(resolved.meta.requiresAuth).toBe(true);
    expect(resolved.meta.roles).toEqual(["inheritor", "buyer", "admin"]);
  });
});
