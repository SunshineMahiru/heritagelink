import type {
  AgentMessage,
  AgentSession,
  AgentToolCall,
  KnowledgeCitationItem,
  SearchKnowledgeSummary,
} from "../api/types";
import { getWorkStatusMeta } from "./status";

export type ChatTagType = "primary" | "success" | "warning" | "danger" | "info";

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
    return "AI 正在检索与生成回复，请稍候…";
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
