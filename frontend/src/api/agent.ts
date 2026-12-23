import { request } from "./http";
import type { AgentSession } from "./types";

export const agentApi = {
  getSession(sessionId: number): Promise<AgentSession> {
    return request<AgentSession>(`/agent/sessions/${sessionId}`);
  },
};
