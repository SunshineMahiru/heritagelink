import { afterEach, describe, expect, it, vi } from "vitest";

import { knowledgeApi } from "./knowledge";
import { setAccessToken } from "./http";

describe("knowledgeApi.getDoc", () => {
  afterEach(() => {
    setAccessToken(null);
    vi.unstubAllGlobals();
  });

  it("requests the exact chunk URL with GET and unwraps KnowledgeDocDetail", async () => {
    const doc = {
      doc_id: 17,
      parent_doc_id: 2,
      title: "青花瓷分水技法与烧成工艺",
      content: "第 17 号分块正文",
      craft_type: "ceramic",
      sub_type: "blue_and_white",
      doc_type: "technique",
      source: "中国非物质文化遗产网",
      source_url: null,
      collected_at: "2026-12-01T00:00:00Z",
      chunk_index: 3,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ code: 0, message: "success", data: doc, request_id: "r" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await knowledgeApi.getDoc(17);

    expect(result.doc_id).toBe(17);
    expect(result.parent_doc_id).toBe(2);
    expect(result.content).toBe("第 17 号分块正文");
    const call = fetchMock.mock.calls[0] as unknown[];
    expect(String(call[0])).toBe("/api/v1/knowledge/docs/17");
    const init = (call[1] ?? {}) as RequestInit;
    expect(init.method ?? "GET").toBe("GET");
  });
});
