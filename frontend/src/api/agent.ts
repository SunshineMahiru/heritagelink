import { generateIdempotencyKey, request } from "./http";
import type {
  AgentMessage,
  AgentMessageCreateRequest,
  AgentMessageListQuery,
  AgentMessageSendResponse,
  AgentSession,
  AgentSessionCreateRequest,
  AgentSessionListQuery,
  AgentToolCall,
  AgentToolCallListQuery,
  Page,
} from "./types";

export interface AgentSessionDeleteResponse {
  session_id: number;
  deleted?: boolean;
}

export const agentApi = {
  getSession(sessionId: number, signal?: AbortSignal): Promise<AgentSession> {
    return request<AgentSession>(`/agent/sessions/${sessionId}`, { signal });
  },
  updateSessionTitle(sessionId: number, title: string): Promise<AgentSession> {
    return request<AgentSession>(`/agent/sessions/${sessionId}`, {
      method: "PATCH",
      body: { title },
    });
  },
  deleteSession(sessionId: number): Promise<AgentSessionDeleteResponse> {
    return request<AgentSessionDeleteResponse>(`/agent/sessions/${sessionId}`, {
      method: "DELETE",
    });
  },
  createSession(
    payload: AgentSessionCreateRequest,
    options: { idempotencyKey?: string; signal?: AbortSignal } = {},
  ): Promise<AgentSession> {
    return request<AgentSession>("/agent/sessions", {
      method: "POST",
      body: payload,
      idempotencyKey: options.idempotencyKey ?? generateIdempotencyKey("agent-chat"),
      signal: options.signal,
    });
  },
  listSessions(query: AgentSessionListQuery = {}, signal?: AbortSignal): Promise<Page<AgentSession>> {
    return request<Page<AgentSession>>("/agent/sessions", {
      query: {
        sort: "updated_at_desc",
        page: 1,
        page_size: 20,
        ...query,
      },
      signal,
    });
  },
  sendMessage(
    sessionId: number,
    payload: AgentMessageCreateRequest,
    options: { idempotencyKey?: string; signal?: AbortSignal } = {},
  ): Promise<AgentMessageSendResponse> {
    return request<AgentMessageSendResponse>(`/agent/sessions/${sessionId}/messages`, {
      method: "POST",
      body: payload,
      idempotencyKey: options.idempotencyKey ?? generateIdempotencyKey("agent-chat"),
      signal: options.signal,
    });
  },
  listMessages(
    sessionId: number,
    query: AgentMessageListQuery = {},
    signal?: AbortSignal,
  ): Promise<Page<AgentMessage>> {
    return request<Page<AgentMessage>>(`/agent/sessions/${sessionId}/messages`, {
      query: { after_sequence: 0, page: 1, page_size: 200, ...query },
      signal,
    });
  },
  listToolCalls(
    sessionId: number,
    query: AgentToolCallListQuery = {},
    signal?: AbortSignal,
  ): Promise<Page<AgentToolCall>> {
    return request<Page<AgentToolCall>>(`/agent/sessions/${sessionId}/tool-calls`, {
      query: { page: 1, page_size: 50, ...query },
      signal,
    });
  },
};
