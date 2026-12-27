import { afterEach, describe, expect, it, vi } from "vitest";

import { agentApi } from "./agent";
import { setAccessToken } from "./http";

function envelopeResponse(data: unknown): Response {
  return new Response(JSON.stringify({ code: 0, message: "success", data, request_id: "r" }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function parseCall(fetchMock: ReturnType<typeof vi.fn>, index = 0) {
  const call = fetchMock.mock.calls[index] as unknown[];
  const url = String(call[0]);
  const init = (call[1] ?? {}) as RequestInit;
  const headers = (init.headers ?? {}) as Record<string, string>;
  return { url, init, headers };
}

describe("agentApi", () => {
  afterEach(() => {
    setAccessToken(null);
    vi.unstubAllGlobals();
  });

  it("creates a chat session with POST body and idempotency key", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        envelopeResponse({
          session_id: 101,
          session_type: "chat",
          work_id: null,
          status: "active",
          phase: "queued",
          resumable_phase: null,
          current_step: "排队中",
          progress: 0,
          last_message_preview: "青花瓷",
          total_tokens: 0,
          total_latency: 0,
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:00:00Z",
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const created = await agentApi.createSession({ session_type: "chat", message: "青花瓷与粉彩瓷区别？" });

    expect(created.session_id).toBe(101);
    const { url, init, headers } = parseCall(fetchMock);
    expect(url).toBe("/api/v1/agent/sessions");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ session_type: "chat", message: "青花瓷与粉彩瓷区别？" });
    expect(headers["Idempotency-Key"]).toMatch(/^agent-chat-/);

    fetchMock.mockClear();
    await agentApi.createSession({ session_type: "chat", message: "自定义键" }, { idempotencyKey: "custom-key-1" });
    expect(parseCall(fetchMock).headers["Idempotency-Key"]).toBe("custom-key-1");
  });

  it("sends a follow-up message without expected_phase and unwraps { message, session }", async () => {
    const session = {
      session_id: 101,
      session_type: "chat",
      work_id: null,
      status: "active",
      phase: "generating",
      resumable_phase: null,
      current_step: "生成回复",
      progress: 0,
      last_message_preview: "追问",
      total_tokens: 10,
      total_latency: 1.2,
      created_at: "2026-12-27T10:00:00Z",
      updated_at: "2026-12-27T10:00:05Z",
    };
    const message = {
      message_id: 3,
      session_id: 101,
      sender: "user",
      content: "追问",
      content_type: "text",
      sequence: 3,
      created_at: "2026-12-27T10:00:05Z",
    };
    const fetchMock = vi.fn().mockResolvedValue(envelopeResponse({ message, session }));
    vi.stubGlobal("fetch", fetchMock);

    const response = await agentApi.sendMessage(101, { message: "追问" }, { idempotencyKey: "msg-key-2" });

    expect(response.session.session_id).toBe(101);
    expect(response.message.content).toBe("追问");
    const { url, init, headers } = parseCall(fetchMock);
    expect(url).toBe("/api/v1/agent/sessions/101/messages");
    expect(init.method).toBe("POST");
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(body).toEqual({ message: "追问" });
    expect("expected_phase" in body).toBe(false);
    expect(headers["Idempotency-Key"]).toBe("msg-key-2");
  });

  it("renames a session with PATCH { title } and unwraps the updated session", async () => {
    const updated = {
      session_id: 12,
      session_type: "chat",
      work_id: null,
      status: "completed",
      phase: "completed",
      resumable_phase: null,
      current_step: "生成回复",
      progress: 1,
      last_message_preview: "青花瓷",
      title: "青花粉彩专题对谈",
      total_tokens: 10,
      total_latency: 1.2,
      created_at: "2026-12-27T10:00:00Z",
      updated_at: "2026-12-27T10:00:05Z",
    };
    const fetchMock = vi.fn().mockResolvedValue(envelopeResponse(updated));
    vi.stubGlobal("fetch", fetchMock);

    const result = await agentApi.updateSessionTitle(12, "青花粉彩专题对谈");

    expect(result.session_id).toBe(12);
    expect(result.title).toBe("青花粉彩专题对谈");
    const { url, init, headers } = parseCall(fetchMock);
    expect(url).toBe("/api/v1/agent/sessions/12");
    expect(init.method).toBe("PATCH");
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(body).toEqual({ title: "青花粉彩专题对谈" });
    expect(Object.keys(body)).toEqual(["title"]);
    expect(headers["Idempotency-Key"]).toBeUndefined();
  });

  it("applies default and explicit query parameters for list endpoints", async () => {
    const pageData = { items: [], page: 1, page_size: 20, total: 0, total_pages: 0 };
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelopeResponse(pageData)));
    vi.stubGlobal("fetch", fetchMock);

    await agentApi.listSessions({ session_type: "chat", page: 2, page_size: 20 });
    const sessionCall = parseCall(fetchMock, 0);
    expect(sessionCall.url).toContain("/api/v1/agent/sessions?");
    expect(sessionCall.url).toContain("session_type=chat");
    expect(sessionCall.url).toContain("page=2");
    expect(sessionCall.url).toContain("page_size=20");
    expect(sessionCall.url).toContain("sort=updated_at_desc");

    await agentApi.listMessages(101);
    const messageCall = parseCall(fetchMock, 1);
    expect(messageCall.url).toContain("/api/v1/agent/sessions/101/messages?");
    expect(messageCall.url).toContain("page_size=200");
    expect(messageCall.url).toContain("after_sequence=0");

    await agentApi.listToolCalls(101);
    const toolCall = parseCall(fetchMock, 2);
    expect(toolCall.url).toContain("/api/v1/agent/sessions/101/tool-calls?");
    expect(toolCall.url).toContain("page_size=50");
  });
});
