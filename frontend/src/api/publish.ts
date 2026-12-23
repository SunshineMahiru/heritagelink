import { generateIdempotencyKey, request } from "./http";
import type {
  ConfirmPublishRequest,
  CopyDraft,
  GenerateCopyRequest,
  GenerateCopyResponse,
  Page,
  PublishRecord,
  UpdateDraftRequest,
} from "./types";

export const publishApi = {
  generateCopy(payload: GenerateCopyRequest): Promise<GenerateCopyResponse> {
    return request<GenerateCopyResponse>("/publish/generate-copy", {
      method: "POST",
      body: payload,
      idempotencyKey: generateIdempotencyKey("generate-copy"),
    });
  },
  listDrafts(query: {
    work_id?: number;
    content_type?: string;
    status?: string;
    sort?: string;
    page?: number;
    page_size?: number;
  }): Promise<Page<CopyDraft>> {
    return request<Page<CopyDraft>>("/publish/drafts", { query });
  },
  getDraft(draftId: number): Promise<CopyDraft> {
    return request<CopyDraft>(`/publish/drafts/${draftId}`);
  },
  updateDraft(draftId: number, payload: UpdateDraftRequest): Promise<CopyDraft> {
    return request<CopyDraft>(`/publish/drafts/${draftId}`, { method: "PUT", body: payload });
  },
  confirmPublish(payload: ConfirmPublishRequest): Promise<PublishRecord> {
    return request<PublishRecord>("/publish/confirm", {
      method: "POST",
      body: payload,
      idempotencyKey: generateIdempotencyKey("confirm-publish"),
    });
  },
  listRecords(query: {
    work_id?: number;
    platform?: string;
    status?: string;
    page?: number;
    page_size?: number;
  }): Promise<Page<PublishRecord>> {
    return request<Page<PublishRecord>>("/publish/records", { query });
  },
};
