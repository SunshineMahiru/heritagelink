import { describe, expect, it } from "vitest";

import type { AgentMessage, AgentSession, AgentToolCall } from "../api/types";
import {
  buildSessionMarkdownExport,
  canOpenWorkReport,
  cleanSessionCustomTitle,
  deriveSessionSummaryTitle,
  displaySessionTitle,
  extractWorkDetail,
  extractWorkListItems,
  extractWorkListTotal,
  getChatInputPlaceholder,
  getChatSendStrategy,
  getChatSessionStatusMeta,
  getChatToolLabel,
  groupChatTurns,
  isSearchDegraded,
  parseChatRichBlocks,
  parseSearchKnowledgeOutput,
} from "./chat";

function makeSession(overrides: Partial<AgentSession> = {}): AgentSession {
  return {
    session_id: 10,
    session_type: "chat",
    work_id: null,
    status: "completed",
    phase: "completed",
    resumable_phase: null,
    current_step: "生成回复",
    progress: 1,
    last_message_preview: "问题",
    total_tokens: 100,
    total_latency: 2.5,
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

function makeToolCall(overrides: Partial<AgentToolCall> = {}): AgentToolCall {
  return {
    id: 1,
    session_id: 10,
    tool_name: "search_knowledge",
    tool_input: { query: "青花" },
    tool_output: null,
    status: "success",
    error_message: null,
    latency: 1.2,
    tokens_used: 0,
    created_at: "2026-12-27T10:00:01Z",
    ...overrides,
  };
}

function makeMessage(overrides: Partial<AgentMessage> = {}): AgentMessage {
  return {
    message_id: 1,
    session_id: 10,
    sender: "user",
    content: "问题",
    content_type: "text",
    sequence: 1,
    created_at: "2026-12-27T10:00:00Z",
    ...overrides,
  };
}

describe("chat pure functions", () => {
  it("maps tool labels and session status meta", () => {
    expect(getChatToolLabel("search_knowledge")).toBe("知识库检索");
    expect(getChatToolLabel("list_inheritor_works")).toBe("我的作品查询");
    expect(getChatToolLabel("get_work_detail")).toBe("作品详情读取");
    expect(getChatToolLabel("custom_tool")).toBe("custom_tool");
    expect(getChatToolLabel("")).toBe("工具调用");

    expect(getChatSessionStatusMeta("active")).toEqual({ label: "进行中", tagType: "warning" });
    expect(getChatSessionStatusMeta("completed")).toEqual({ label: "已完成", tagType: "success" });
    expect(getChatSessionStatusMeta("failed")).toEqual({ label: "已失败", tagType: "danger" });
    expect(getChatSessionStatusMeta("paused")).toEqual({ label: "已暂停", tagType: "info" });
    expect(getChatSessionStatusMeta("interrupted")).toEqual({ label: "已中断", tagType: "info" });
    expect(getChatSessionStatusMeta("")).toEqual({ label: "未知", tagType: "info" });
  });

  it("parses search_knowledge output with whitelisted fields and without doubling items/results", () => {
    const item = {
      doc_id: 2,
      chunk_id: 17,
      chunk_index: 1,
      title: "青花瓷传统烧制技艺",
      source: "中国非物质文化遗产网",
      snippet: "摘要片段",
      similarity: 0.862,
      search_mode: "vector",
      secret_field: "should-not-leak",
      extra: { nested: true },
      source_url: "https://example.invalid/very/long/url",
    };
    const call = makeToolCall({
      tool_output: {
        total: 2,
        degraded: false,
        search_mode: "vector",
        query_version: "q-v2",
        llm_usage: { input_tokens: 999 },
        items: [item, { ...item, chunk_id: 18, title: "釉下彩与釉上彩" }],
        results: [item, { ...item, chunk_id: 18, title: "釉下彩与釉上彩" }],
      },
    });

    const summary = parseSearchKnowledgeOutput(call);
    expect(summary).not.toBeNull();
    expect(summary?.items).toHaveLength(2);
    expect(summary?.total).toBe(2);
    expect(summary?.searchMode).toBe("vector");
    expect(summary?.queryVersion).toBe("q-v2");
    expect(summary?.items[0]).toEqual({
      docId: 2,
      chunkId: 17,
      chunkIndex: 1,
      title: "青花瓷传统烧制技艺",
      snippet: "摘要片段",
      source: "中国非物质文化遗产网",
      similarity: 0.862,
      searchMode: "vector",
    });
    expect(Object.keys(summary?.items[0] ?? {})).not.toContain("secret_field");
    expect(Object.keys(summary?.items[0] ?? {})).not.toContain("extra");
    expect(Object.keys(summary?.items[0] ?? {})).not.toContain("source_url");

    const fromResultsOnly = parseSearchKnowledgeOutput(
      makeToolCall({
        tool_output: {
          search_mode: "keyword",
          degraded: true,
          results: [{ doc_id: 3, chunk_id: 9, title: "T", source: "S", snippet: "X", similarity: 0.45 }],
        },
      }),
    );
    expect(fromResultsOnly?.items).toHaveLength(1);
    expect(fromResultsOnly?.items[0].searchMode).toBe("keyword");
    expect(fromResultsOnly?.total).toBe(1);
    expect(fromResultsOnly?.degraded).toBe(true);

    expect(parseSearchKnowledgeOutput(makeToolCall({ tool_name: "get_work_detail" }))).toBeNull();
    expect(parseSearchKnowledgeOutput(makeToolCall({ tool_output: null }))).toBeNull();
  });

  it("detects degraded search in all three branches", () => {
    expect(isSearchDegraded({ total: 0, degraded: false, searchMode: "keyword", queryVersion: null, items: [] })).toBe(
      true,
    );
    expect(isSearchDegraded({ total: 0, degraded: true, searchMode: "vector", queryVersion: null, items: [] })).toBe(
      true,
    );
    expect(isSearchDegraded({ total: 0, degraded: false, searchMode: "vector", queryVersion: null, items: [] })).toBe(
      false,
    );
    expect(isSearchDegraded(null)).toBe(false);
  });

  it("computes placeholder and send strategy for each session status", () => {
    expect(getChatSendStrategy(null)).toBe("create");
    expect(getChatInputPlaceholder(null, false)).toBe("输入非遗技艺、工艺知识相关问题，Enter 发送（Shift+Enter 换行）");

    const active = makeSession({ status: "active" });
    const completed = makeSession({ status: "completed" });
    expect(getChatSendStrategy(active)).toBe("send");
    expect(getChatSendStrategy(completed)).toBe("send");
    expect(getChatInputPlaceholder(active, false)).toBe("继续追问（Enter 发送，Shift+Enter 换行）");
    expect(getChatInputPlaceholder(completed, false)).toBe("继续追问（Enter 发送，Shift+Enter 换行）");
    expect(getChatInputPlaceholder(completed, true)).toBe("正在检索文献并整理答复，请稍候…");

    for (const status of ["failed", "paused", "interrupted"]) {
      const session = makeSession({ status });
      expect(getChatSendStrategy(session)).toBe("create");
      expect(getChatInputPlaceholder(session, false)).toBe("当前会话已结束，发送将开启新一轮对话");
    }
  });

  it("groups turns and assigns tools by reply anchor time without losing orphan tools", () => {
    const messages: AgentMessage[] = [
      makeMessage({
        message_id: 2,
        sender: "agent",
        content: "第一答",
        sequence: 2,
        created_at: "2026-12-27T10:00:10Z",
      }),
      makeMessage({
        message_id: 4,
        sender: "agent",
        content: "第二答",
        sequence: 4,
        created_at: "2026-12-27T10:01:00Z",
      }),
      makeMessage({
        message_id: 1,
        sender: "user",
        content: "第一问",
        sequence: 1,
        created_at: "2026-12-27T10:00:00Z",
      }),
      makeMessage({
        message_id: 3,
        sender: "user",
        content: "第二问",
        sequence: 3,
        created_at: "2026-12-27T10:00:30Z",
      }),
    ];
    const tools: AgentToolCall[] = [
      makeToolCall({ id: 1, created_at: "2026-12-27T10:00:02Z" }),
      makeToolCall({ id: 2, created_at: "2026-12-27T10:00:05Z" }),
      makeToolCall({ id: 3, created_at: "2026-12-27T10:01:05Z" }),
      makeToolCall({ id: 4, created_at: "not-a-date" }),
    ];

    const grouped = groupChatTurns(messages, tools);
    expect(grouped.turns).toHaveLength(2);
    expect(grouped.turns[0].messages.map((m) => m.message_id)).toEqual([1, 2]);
    expect(grouped.turns[1].messages.map((m) => m.message_id)).toEqual([3, 4]);
    expect(grouped.turns[0].toolCalls.map((t) => t.id)).toEqual([1, 2]);
    expect(grouped.turns[1].toolCalls).toHaveLength(0);
    expect(grouped.pendingToolCalls.map((t) => t.id)).toEqual([3]);
    expect(grouped.orphanToolCalls.map((t) => t.id)).toEqual([4]);
  });

  it("checks work report permission and extracts whitelisted work tool outputs", () => {
    expect(canOpenWorkReport("inheritor", "analyzed")).toBe(true);
    expect(canOpenWorkReport("inheritor", "draft")).toBe(false);
    expect(canOpenWorkReport("buyer", "published")).toBe(false);
    expect(canOpenWorkReport("admin", "published")).toBe(true);
    expect(canOpenWorkReport(null, "analyzed")).toBe(false);

    const output = {
      total: 2,
      items: [
        {
          work_id: 12,
          title: "青花梅瓶",
          craft_type: "ceramic",
          sub_type: "blue_and_white",
          status: "analyzed",
          images: [{ raw: "secret" }],
        },
        { work_id: 0, title: "非法" },
      ],
    };
    expect(extractWorkListItems(output)).toEqual([
      {
        workId: 12,
        title: "青花梅瓶",
        craftType: "ceramic",
        subType: "blue_and_white",
        status: "analyzed",
      },
    ]);
    expect(extractWorkListTotal(output)).toBe(2);

    expect(
      extractWorkDetail({
        work_id: 12,
        title: "青花梅瓶",
        craft_type: "ceramic",
        sub_type: "blue_and_white",
        status: "analyzed",
        price_min: 1280,
        price_max: 1680,
        analysis: { secret: true },
      }),
    ).toEqual({
      workId: 12,
      title: "青花梅瓶",
      craftType: "ceramic",
      subType: "blue_and_white",
      status: "analyzed",
      priceMin: 1280,
      priceMax: 1680,
    });
    expect(extractWorkDetail({ title: "无 id" })).toBeNull();
  });

  it("parses safe rich chat blocks without generating HTML strings", () => {
    const blocks = parseChatRichBlocks(
      "**加粗词** 与 `命令` 及 *斜体* 和 **残片\n- 条目一\n- 条目二\n1. 第一\n2. 第二\n\n<script>alert(1)</script><b>粗</b>",
    );

    expect(blocks.map((block) => block.type)).toEqual(["paragraph", "ul", "ol", "paragraph"]);
    const firstParagraph = blocks[0].items.flat();
    expect(firstParagraph).toContainEqual({ type: "strong", text: "加粗词" });
    expect(firstParagraph).toContainEqual({ type: "code", text: "命令" });
    expect(firstParagraph).toContainEqual({ type: "em", text: "斜体" });
    expect(firstParagraph.map((segment) => segment.text).join("")).toContain("**残片");
    expect(firstParagraph.find((segment) => segment.type === "strong")?.text).not.toContain("**");

    expect(blocks[1].items.map((segments) => segments.map((segment) => segment.text).join(""))).toEqual([
      "条目一",
      "条目二",
    ]);
    expect(blocks[2].start).toBe(1);
    expect(blocks[2].items.map((segments) => segments.map((segment) => segment.text).join(""))).toEqual([
      "第一",
      "第二",
    ]);

    const injectionParagraph = blocks[3].items.flat();
    expect(injectionParagraph.every((segment) => segment.type === "text")).toBe(true);
    expect(injectionParagraph.map((segment) => segment.text).join("")).toBe("<script>alert(1)</script><b>粗</b>");
  });

  it("supports ordered list markers without spaces and leaves unclosed markers literal", () => {
    const ordered = parseChatRichBlocks("3.第三\n4、第四");
    expect(ordered).toHaveLength(1);
    expect(ordered[0].type).toBe("ol");
    expect(ordered[0].start).toBe(3);
    expect(ordered[0].items.map((segments) => segments.map((segment) => segment.text).join(""))).toEqual([
      "第三",
      "第四",
    ]);

    const literal = parseChatRichBlocks("未闭合 *斜体 与 `代码");
    expect(literal).toHaveLength(1);
    expect(literal[0].items.flat().every((segment) => segment.type === "text")).toBe(true);
    expect(
      literal[0].items
        .flat()
        .map((segment) => segment.text)
        .join(""),
    ).toBe("未闭合 *斜体 与 `代码");
  });

  it("derives readable session titles by stripping up to three prefix layers and trailing punctuation", () => {
    expect(deriveSessionSummaryTitle("  请问一下，帮我介绍苏绣的历史渊源。  ")).toBe("苏绣的历史渊源");
    expect(deriveSessionSummaryTitle("您好，请问一下，帮我介绍一下青花瓷与粉彩瓷！")).toBe("青花瓷与粉彩瓷");
    expect(deriveSessionSummaryTitle("请对比青花瓷与粉彩瓷在原料呈色机理工序与烧成气氛方面的差异", 8)).toBe(
      "请对比青花瓷与粉…",
    );
    expect(deriveSessionSummaryTitle("请问一下，帮我介绍")).toBe("请问一下，帮我介绍");
    expect(deriveSessionSummaryTitle("帮我介绍。", 4)).toBe("帮我介绍…");
    expect(deriveSessionSummaryTitle("   ")).toBe("");
  });

  it("cleans custom session titles and falls back safely when displaying sidebar titles", () => {
    expect(cleanSessionCustomTitle("  青花\n 粉彩   专题  ")).toBe("青花 粉彩 专题");
    expect(cleanSessionCustomTitle("长".repeat(50)).length).toBe(40);
    expect(cleanSessionCustomTitle("  A\nB  ", 2)).toBe("A");

    expect(displaySessionTitle(makeSession({ title: "服务端标题", last_message_preview: "旧预览" }))).toBe(
      "服务端标题",
    );
    expect(
      displaySessionTitle(makeSession({ title: null, last_message_preview: "请问一下，帮我介绍苏绣的历史渊源" })),
    ).toBe("苏绣的历史渊源");
    expect(displaySessionTitle(makeSession({ title: "   ", last_message_preview: "" }))).toBe("新对话");
  });

  it("builds session Markdown exports with ordered turns and deduplicated citation titles", () => {
    const markdown = buildSessionMarkdownExport({
      sessionTitle: "青花粉彩专题对谈",
      messages: [
        { sender: "agent", content: "回答正文", sequence: 2 },
        { sender: "system", content: "预算提示", sequence: 3 },
        { sender: "user", content: "问题正文", sequence: 1 },
      ],
      citationTitles: ["青花瓷传统烧制技艺", " 釉下彩与釉上彩 ", "青花瓷传统烧制技艺", "   "],
    });

    expect(markdown).toBe(
      "# 青花粉彩专题对谈\n\n" +
        "> 遗脉 · AI 助手会话记录导出\n\n" +
        "## 提问\n\n问题正文\n\n" +
        "## 回答\n\n回答正文\n\n" +
        "> 系统提示：预算提示\n\n" +
        "## 引用来源汇总\n\n" +
        "- 《青花瓷传统烧制技艺》\n" +
        "- 《釉下彩与釉上彩》\n",
    );
    const withoutCitations = buildSessionMarkdownExport({
      sessionTitle: "无出处",
      messages: [{ sender: "user", content: "只有问题" }],
    });
    expect(withoutCitations).not.toContain("## 引用来源汇总");
    expect(withoutCitations).toContain("## 提问\n\n只有问题\n\n");
  });
});
