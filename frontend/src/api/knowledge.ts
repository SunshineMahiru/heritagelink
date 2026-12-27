import { request } from "./http";
import type { KnowledgeDocDetail } from "./types";

export const knowledgeApi = {
  getDoc(docId: number, signal?: AbortSignal): Promise<KnowledgeDocDetail> {
    return request<KnowledgeDocDetail>(`/knowledge/docs/${docId}`, { signal });
  },
};
