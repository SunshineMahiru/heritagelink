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

  it("matches unknown paths to the friendly not-found route instead of redirecting home", () => {
    const resolved = router.resolve({ path: "/not-a-real-page" });
    expect(resolved.name).toBe("not-found");
    expect(resolved.path).toBe("/not-a-real-page");
    expect(resolved.meta.title).toBe("页面未找到");
    expect(resolved.redirectedFrom).toBeUndefined();
  });
});
