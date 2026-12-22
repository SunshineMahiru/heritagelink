import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../utils/error";
import { generateIdempotencyKey, request, setAccessToken } from "./http";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("http request wrapper", () => {
  afterEach(() => {
    setAccessToken(null);
    vi.unstubAllGlobals();
  });

  it("unwraps the unified envelope and attaches auth and idempotency headers", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        jsonResponse({ code: 0, message: "success", data: { items: [], total: 0 }, request_id: "r1" }),
      );
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("token-123");

    const data = await request<{ items: unknown[]; total: number }>("/works/mine", {
      query: { page: 1, page_size: 10, keyword: undefined },
      idempotencyKey: "key-1",
    });

    expect(data).toEqual({ items: [], total: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/works/mine?page=1&page_size=10");
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer token-123");
    expect(headers["Idempotency-Key"]).toBe("key-1");
    expect(headers["X-Request-ID"]).toBeTruthy();
    expect(init.credentials).toBe("include");
  });

  it("throws ApiError with field errors and retry-after", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            code: 42901,
            message: "请求过于频繁",
            detail: "限流",
            errors: [{ field: "body.phone", code: "rate_limited", message: "稍后再试" }],
            request_id: "r2",
          },
          429,
          { "Retry-After": "30", "X-Request-ID": "r2" },
        ),
      ),
    );

    await expect(request("/auth/login", { method: "POST", body: {}, auth: false })).rejects.toMatchObject({
      status: 429,
      code: 42901,
      retryAfter: 30,
      errors: [{ field: "body.phone", code: "rate_limited", message: "稍后再试" }],
    });
  });

  it("returns undefined for 204 responses", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));

    await expect(request<void>("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });

  it("generates a unique idempotency key with prefix", () => {
    const first = generateIdempotencyKey("create-work");
    const second = generateIdempotencyKey("create-work");
    expect(first.startsWith("create-work-")).toBe(true);
    expect(first).not.toBe(second);
  });

  it("exposes ApiError class for callers", () => {
    const error = new ApiError({ message: "x", status: 400, code: 40001 });
    expect(error.name).toBe("ApiError");
    expect(error.errors).toEqual([]);
  });
});
