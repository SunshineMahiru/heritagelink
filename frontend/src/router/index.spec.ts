import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthUser } from "../api/types";
import { useAuthStore } from "../stores/auth";
import router from "./index";

vi.mock("../components/app-layout.vue", () => ({ default: { template: "<router-view />" } }));
vi.mock("../views/works-list-view.vue", () => ({ default: { template: "<div />" } }));
vi.mock("../views/profile-view.vue", () => ({ default: { template: "<div />" } }));
vi.mock("../views/notifications-view.vue", () => ({ default: { template: "<div />" } }));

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

  it("restricts work-upload to inheritor and opens notifications/profile to admin", () => {
    expect(router.resolve({ name: "work-upload" }).meta.roles).toEqual(["inheritor"]);
    expect(router.resolve({ name: "notifications" }).meta.roles).toEqual(["inheritor", "buyer", "admin"]);
    expect(router.resolve({ name: "profile" }).meta.roles).toEqual(["inheritor", "buyer", "admin"]);
    expect(router.resolve({ name: "works" }).meta.roles).toContain("admin");
    expect(router.resolve({ name: "analysis-report", params: { workId: "1" } }).meta.roles).toContain("admin");
    expect(router.resolve({ name: "market-match", params: { workId: "1" } }).meta.roles).toContain("admin");
    expect(router.resolve({ name: "copy-publish", params: { workId: "1" } }).meta.roles).toContain("admin");
    expect(router.resolve({ name: "ai-assistant" }).meta.roles).toContain("admin");
  });
});

describe("router admin role guards", () => {
  beforeEach(() => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const auth = useAuthStore();
    const adminUser: AuthUser = {
      id: 303,
      username: "hl_admin_ops",
      phone: "139****0000",
      email: "admin@example.invalid",
      role: "admin",
      avatar_url: null,
      is_active: true,
      is_verified: true,
      cert_status: null,
      created_at: "2026-12-01T08:00:00+08:00",
      updated_at: "2026-12-01T08:00:00+08:00",
    };
    auth.$patch({ initialized: true, accessToken: "test-token", user: adminUser });
  });

  it("redirects admin away from work-upload and allows profile and notifications", async () => {
    await router.push("/works");
    expect(router.currentRoute.value.name).toBe("works");

    await router.push("/works/upload");
    expect(router.currentRoute.value.name).toBe("works");
    expect(router.currentRoute.value.path).toBe("/works");

    await router.push("/profile");
    expect(router.currentRoute.value.name).toBe("profile");
    expect(router.currentRoute.value.path).toBe("/profile");

    await router.push("/notifications");
    expect(router.currentRoute.value.name).toBe("notifications");
    expect(router.currentRoute.value.path).toBe("/notifications");
  });
});
