import type {
  AgentMessage,
  AgentSession,
  AgentToolCall,
  KnowledgeCitationItem,
  SearchKnowledgeSummary,
} from "../api/types";
import { getWorkStatusMeta } from "./status";

export type ChatTagType = "primary" | "success" | "warning" | "danger" | "info";

const SESSION_TITLE_PREFIXES = [
  "请问一下",
  "请问",
  "您好",
  "你好",
  "麻烦帮我",
  "请帮我",
  "帮我介绍一下",
  "帮我介绍",
  "帮我",
  "请介绍一下",
  "请介绍",
  "介绍一下",
  "给我讲讲",
  "我想了解",
  "介绍",
];

const LEADING_TITLE_PUNCTUATION = /^[\s，,。.、：:；;！!？?～~—\-\u3000]+/;
const TRAILING_TITLE_PUNCTUATION = /[\s，,。.、：:；;！!？?～~—\-\u3000]+$/;

function truncateSessionTitle(text: string, maxChars: number): string {
  const limit = Number.isFinite(maxChars) ? Math.max(0, Math.floor(maxChars)) : 16;
  if (limit === 0) {
    return text ? "…" : "";
  }
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

export function deriveSessionSummaryTitle(text: string, maxChars = 16): string {
  const normalized = (text || "").replace(/\s+/g, " ").trim();
  if (!normalized) {
    return "";
  }
  let current = normalized.replace(LEADING_TITLE_PUNCTUATION, "");
  for (let layer = 0; layer < 3; layer += 1) {
    const matched = SESSION_TITLE_PREFIXES.find((prefix) => current.startsWith(prefix));
    if (!matched) {
      break;
    }
    current = current.slice(matched.length).replace(LEADING_TITLE_PUNCTUATION, "").trim();
    if (!current) {
      break;
    }
  }
  current = current.replace(TRAILING_TITLE_PUNCTUATION, "").trim();
  if (!current) {
    return truncateSessionTitle(normalized, maxChars);
  }
  return truncateSessionTitle(current, maxChars);
}

export function cleanSessionCustomTitle(input: string, maxChars = 40): string {
  const normalized = (input || "").replace(/\s+/g, " ").trim();
  const limit = Number.isFinite(maxChars) ? Math.max(0, Math.floor(maxChars)) : 40;
  return normalized.slice(0, limit).trim();
}

export function displaySessionTitle(session: Pick<AgentSession, "title" | "last_message_preview">): string {
  if (typeof session.title === "string" && session.title.trim().length > 0) {
    return session.title;
  }
  const derived = deriveSessionSummaryTitle(session.last_message_preview ?? "");
  return derived || "新对话";
}

export function getChatToolLabel(toolName: string): string {
  if (toolName === "search_knowledge") {
    return "知识库检索";
  }
  if (toolName === "list_inheritor_works") {
    return "我的作品查询";
  }
  if (toolName === "get_work_detail") {
    return "作品详情读取";
  }
  return toolName || "工具调用";
}

export function getChatSessionStatusMeta(status: string): { label: string; tagType: ChatTagType } {
  if (status === "active") {
    return { label: "进行中", tagType: "warning" };
  }
  if (status === "completed") {
    return { label: "已完成", tagType: "success" };
  }
  if (status === "failed") {
    return { label: "已失败", tagType: "danger" };
  }
  if (status === "paused") {
    return { label: "已暂停", tagType: "info" };
  }
  if (status === "interrupted") {
    return { label: "已中断", tagType: "info" };
  }
  return { label: status || "未知", tagType: "info" };
}

export function getChatInputPlaceholder(session: AgentSession | null, awaitingReply: boolean): string {
  if (session === null) {
    return "输入非遗技艺、工艺知识相关问题，Enter 发送（Shift+Enter 换行）";
  }
  if (awaitingReply) {
    return "正在检索文献并整理答复，请稍候…";
  }
  if (session.status === "active" || session.status === "completed") {
    return "继续追问（Enter 发送，Shift+Enter 换行）";
  }
  return "当前会话已结束，发送将开启新一轮对话";
}

export function getChatSendStrategy(session: AgentSession | null): "send" | "create" {
  if (session !== null && (session.status === "active" || session.status === "completed")) {
    return "send";
  }
  return "create";
}

export function getWorkStatusLabel(status: string): string {
  return getWorkStatusMeta(status).label;
}

export function canOpenWorkReport(role: string | null | undefined, workStatus: unknown): boolean {
  return (
    (role === "inheritor" || role === "admin") &&
    typeof workStatus === "string" &&
    ["analyzed", "matched", "published", "archived"].includes(workStatus)
  );
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toFiniteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function toPositiveInteger(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value > 0 ? value : null;
}

function toNonNegativeInteger(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

export function parseSearchKnowledgeOutput(call: AgentToolCall): SearchKnowledgeSummary | null {
  if (call.tool_name !== "search_knowledge" || !isPlainObject(call.tool_output)) {
    return null;
  }
  const output = call.tool_output;
  const rawItems = Array.isArray(output.items) ? output.items : Array.isArray(output.results) ? output.results : [];
  const searchMode = typeof output.search_mode === "string" ? output.search_mode : "vector";
  const items: KnowledgeCitationItem[] = rawItems
    .filter((item): item is Record<string, unknown> => isPlainObject(item))
    .map((item) => ({
      docId: toPositiveInteger(item.doc_id),
      chunkId: toPositiveInteger(item.chunk_id),
      chunkIndex: toNonNegativeInteger(item.chunk_index),
      title: typeof item.title === "string" ? item.title : "",
      snippet: typeof item.snippet === "string" ? item.snippet : typeof item.content === "string" ? item.content : "",
      source: typeof item.source === "string" ? item.source : "",
      similarity: toFiniteNumber(item.similarity),
      searchMode: typeof item.search_mode === "string" ? item.search_mode : searchMode,
    }));
  const total = typeof output.total === "number" && Number.isFinite(output.total) ? output.total : items.length;
  return {
    total,
    degraded: output.degraded === true,
    searchMode,
    queryVersion: typeof output.query_version === "string" ? output.query_version : null,
    items,
  };
}

export function isSearchDegraded(summary: SearchKnowledgeSummary | null): boolean {
  return summary !== null && (summary.degraded || summary.searchMode === "keyword");
}

export interface WorkListItemSummary {
  workId: number;
  title: string;
  craftType: string;
  subType: string | null;
  status: string;
}

export interface WorkDetailSummary {
  workId: number;
  title: string;
  craftType: string;
  subType: string | null;
  status: string;
  priceMin: number | null;
  priceMax: number | null;
}

export function extractWorkListItems(toolOutput: Record<string, unknown> | null): WorkListItemSummary[] {
  if (!isPlainObject(toolOutput) || !Array.isArray(toolOutput.items)) {
    return [];
  }
  const items: WorkListItemSummary[] = [];
  for (const raw of toolOutput.items) {
    if (!isPlainObject(raw)) {
      continue;
    }
    const workId = toPositiveInteger(raw.work_id);
    if (workId === null) {
      continue;
    }
    items.push({
      workId,
      title: typeof raw.title === "string" ? raw.title : "",
      craftType: typeof raw.craft_type === "string" ? raw.craft_type : "",
      subType: typeof raw.sub_type === "string" ? raw.sub_type : null,
      status: typeof raw.status === "string" ? raw.status : "",
    });
  }
  return items;
}

export function extractWorkListTotal(toolOutput: Record<string, unknown> | null): number {
  if (!isPlainObject(toolOutput)) {
    return 0;
  }
  const total = toFiniteNumber(toolOutput.total);
  return total !== null ? total : extractWorkListItems(toolOutput).length;
}

export function extractWorkDetail(toolOutput: Record<string, unknown> | null): WorkDetailSummary | null {
  if (!isPlainObject(toolOutput)) {
    return null;
  }
  const workId = toPositiveInteger(toolOutput.work_id);
  if (workId === null) {
    return null;
  }
  return {
    workId,
    title: typeof toolOutput.title === "string" ? toolOutput.title : "",
    craftType: typeof toolOutput.craft_type === "string" ? toolOutput.craft_type : "",
    subType: typeof toolOutput.sub_type === "string" ? toolOutput.sub_type : null,
    status: typeof toolOutput.status === "string" ? toolOutput.status : "",
    priceMin: toFiniteNumber(toolOutput.price_min),
    priceMax: toFiniteNumber(toolOutput.price_max),
  };
}

export interface ChatTurnGroup {
  key: string;
  messages: AgentMessage[];
  toolCalls: AgentToolCall[];
}

export interface GroupedChatData {
  turns: ChatTurnGroup[];
  pendingToolCalls: AgentToolCall[];
  orphanToolCalls: AgentToolCall[];
}

export function groupChatTurns(messages: AgentMessage[], toolCalls: AgentToolCall[]): GroupedChatData {
  const sortedMessages = [...messages].sort((a, b) => {
    if (a.sequence !== b.sequence) {
      return a.sequence - b.sequence;
    }
    return a.message_id - b.message_id;
  });

  const turns: ChatTurnGroup[] = [];
  let current: ChatTurnGroup | null = null;
  for (const message of sortedMessages) {
    if (message.sender === "user") {
      current = { key: `turn-${message.message_id}`, messages: [message], toolCalls: [] };
      turns.push(current);
    } else {
      if (!current) {
        current = { key: `turn-init-${message.message_id}`, messages: [], toolCalls: [] };
        turns.push(current);
      }
      current.messages.push(message);
    }
  }

  const candidates: Array<{ group: ChatTurnGroup; anchorTime: number; order: number }> = [];
  turns.forEach((group, order) => {
    let anchorTime: number | null = null;
    for (let i = group.messages.length - 1; i >= 0; i -= 1) {
      const message = group.messages[i];
      if (message.sender !== "user") {
        anchorTime = Date.parse(message.created_at);
        break;
      }
    }
    if (anchorTime !== null && !Number.isNaN(anchorTime)) {
      candidates.push({ group, anchorTime, order });
    }
  });
  candidates.sort((a, b) => (a.anchorTime !== b.anchorTime ? a.anchorTime - b.anchorTime : a.order - b.order));

  const pendingToolCalls: AgentToolCall[] = [];
  const orphanToolCalls: AgentToolCall[] = [];
  const validTools: Array<{ call: AgentToolCall; time: number }> = [];
  for (const call of toolCalls) {
    const time = Date.parse(call.created_at);
    if (Number.isNaN(time)) {
      orphanToolCalls.push(call);
    } else {
      validTools.push({ call, time });
    }
  }
  validTools.sort((a, b) => {
    if (a.time !== b.time) {
      return a.time - b.time;
    }
    return a.call.id - b.call.id;
  });

  let j = 0;
  for (const { call, time } of validTools) {
    while (j < candidates.length && time > candidates[j].anchorTime) {
      j += 1;
    }
    if (j < candidates.length) {
      candidates[j].group.toolCalls.push(call);
    } else {
      pendingToolCalls.push(call);
    }
  }

  return {
    turns,
    pendingToolCalls,
    orphanToolCalls,
  };
}

export type ChatRichSegment = { type: "text" | "strong" | "em" | "code"; text: string };
export type ChatRichBlock = { type: "paragraph" | "ul" | "ol"; items: ChatRichSegment[][]; start?: number };

function appendTextSegment(segments: ChatRichSegment[], text: string): void {
  if (!text) {
    return;
  }
  const last = segments[segments.length - 1];
  if (last && last.type === "text") {
    last.text += text;
  } else {
    segments.push({ type: "text", text });
  }
}

function parseChatInlineSegments(text: string): ChatRichSegment[] {
  const segments: ChatRichSegment[] = [];
  let index = 0;
  while (index < text.length) {
    if (text.startsWith("**", index)) {
      const close = text.indexOf("**", index + 2);
      if (close > index + 2) {
        segments.push({ type: "strong", text: text.slice(index + 2, close) });
        index = close + 2;
        continue;
      }
      appendTextSegment(segments, "**");
      index += 2;
      continue;
    }
    if (text[index] === "`") {
      const close = text.indexOf("`", index + 1);
      if (close > index + 1) {
        segments.push({ type: "code", text: text.slice(index + 1, close) });
        index = close + 1;
        continue;
      }
      appendTextSegment(segments, "`");
      index += 1;
      continue;
    }
    if (text[index] === "*") {
      let close = -1;
      for (let j = index + 1; j < text.length; j += 1) {
        if (text[j] !== "*") {
          continue;
        }
        if (text[j + 1] === "*") {
          j += 1;
          continue;
        }
        close = j;
        break;
      }
      if (close > index + 1) {
        segments.push({ type: "em", text: text.slice(index + 1, close) });
        index = close + 1;
        continue;
      }
      appendTextSegment(segments, "*");
      index += 1;
      continue;
    }
    let next = index + 1;
    while (next < text.length && text[next] !== "*" && text[next] !== "`") {
      next += 1;
    }
    appendTextSegment(segments, text.slice(index, next));
    index = next;
  }
  return segments;
}

const UNORDERED_LIST_LINE = /^\s*[-*•]\s+(.+)$/;
const ORDERED_LIST_LINE = /^\s*(\d+)(?:\.(?!\d)|、)\s*(.+)$/;

export function parseChatRichBlocks(text: string): ChatRichBlock[] {
  if (!text) {
    return [];
  }
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ChatRichBlock[] = [];
  let paragraphLines: string[] = [];
  let currentList: ChatRichBlock | null = null;
  let currentListType: "ul" | "ol" | null = null;

  const flushParagraph = (): void => {
    if (paragraphLines.length === 0) {
      return;
    }
    const segments = parseChatInlineSegments(paragraphLines.join("\n"));
    if (segments.length > 0) {
      blocks.push({ type: "paragraph", items: [segments] });
    }
    paragraphLines = [];
  };

  const flushList = (): void => {
    if (currentList) {
      blocks.push(currentList);
      currentList = null;
      currentListType = null;
    }
  };

  for (const line of lines) {
    if (line.trim() === "") {
      flushParagraph();
      flushList();
      continue;
    }
    const unordered = UNORDERED_LIST_LINE.exec(line);
    if (unordered) {
      flushParagraph();
      if (currentListType !== "ul") {
        flushList();
        currentList = { type: "ul", items: [] };
        currentListType = "ul";
      }
      currentList?.items.push(parseChatInlineSegments(unordered[1]));
      continue;
    }
    const ordered = ORDERED_LIST_LINE.exec(line);
    if (ordered) {
      flushParagraph();
      const start = Number(ordered[1]);
      if (currentListType !== "ol") {
        flushList();
        currentList = { type: "ol", items: [], start: Number.isFinite(start) ? start : 1 };
        currentListType = "ol";
      }
      currentList?.items.push(parseChatInlineSegments(ordered[2]));
      continue;
    }
    flushList();
    paragraphLines.push(line);
  }
  flushParagraph();
  flushList();
  return blocks;
}

export interface SessionMarkdownMessage {
  sender: string;
  content: string;
  sequence?: number;
}

export interface SessionMarkdownExportInput {
  sessionTitle: string;
  messages: SessionMarkdownMessage[];
  citationTitles?: string[];
}

export function buildSessionMarkdownExport(input: SessionMarkdownExportInput): string {
  const title = input.sessionTitle.trim() || "新对话";
  const orderedMessages = input.messages
    .map((message, index) => ({ message, index }))
    .sort((a, b) => {
      const aSeq =
        typeof a.message.sequence === "number" && Number.isFinite(a.message.sequence) ? a.message.sequence : null;
      const bSeq =
        typeof b.message.sequence === "number" && Number.isFinite(b.message.sequence) ? b.message.sequence : null;
      if (aSeq !== null && bSeq !== null && aSeq !== bSeq) {
        return aSeq - bSeq;
      }
      return a.index - b.index;
    })
    .map((entry) => entry.message);

  let markdown = `# ${title}\n\n> 遗脉 · AI 助手会话记录导出\n\n`;
  for (const message of orderedMessages) {
    if (message.sender === "user") {
      markdown += `## 提问\n\n${message.content}\n\n`;
    } else if (message.sender === "agent") {
      markdown += `## 回答\n\n${message.content}\n\n`;
    } else if (message.sender === "system") {
      markdown += `> 系统提示：${message.content}\n\n`;
    }
  }

  const seenTitles = new Set<string>();
  const uniqueTitles: string[] = [];
  for (const rawTitle of input.citationTitles ?? []) {
    const citationTitle = typeof rawTitle === "string" ? rawTitle.trim() : "";
    if (citationTitle && !seenTitles.has(citationTitle)) {
      seenTitles.add(citationTitle);
      uniqueTitles.push(citationTitle);
    }
  }
  if (uniqueTitles.length > 0) {
    markdown += "## 引用来源汇总\n\n";
    for (const citationTitle of uniqueTitles) {
      markdown += `- 《${citationTitle}》\n`;
    }
  }
  return markdown;
}
