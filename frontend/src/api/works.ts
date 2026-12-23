import { generateIdempotencyKey, request } from "./http";
import type {
  AnalysisResult,
  AnalysisTask,
  CreateWorkRequest,
  Page,
  PageParams,
  UploadedImage,
  WorkDetail,
  WorkListItem,
} from "./types";

export const worksApi = {
  uploadImage(file: File, purpose: "work" | "certification" = "work"): Promise<UploadedImage> {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("purpose", purpose);
    return request<UploadedImage>("/works/upload-image", {
      method: "POST",
      body: formData,
    });
  },
  createWork(payload: CreateWorkRequest): Promise<WorkDetail> {
    return request<WorkDetail>("/works", {
      method: "POST",
      body: payload,
      idempotencyKey: generateIdempotencyKey("create-work"),
    });
  },
  listMyWorks(query: PageParams = {}): Promise<Page<WorkListItem>> {
    return request<Page<WorkListItem>>("/works/mine", { query });
  },
  listPublicWorks(query: PageParams = {}): Promise<Page<WorkListItem>> {
    return request<Page<WorkListItem>>("/works", { query });
  },
  getWork(workId: number): Promise<WorkDetail> {
    return request<WorkDetail>(`/works/${workId}`);
  },
  createAnalysisTask(workId: number, expectedStatus: "draft" | "analyzed" = "draft"): Promise<AnalysisTask> {
    return request<AnalysisTask>(`/works/${workId}/analysis`, {
      method: "POST",
      body: { expected_status: expectedStatus },
      idempotencyKey: generateIdempotencyKey("create-analysis"),
    });
  },
  getAnalysisTask(taskId: number): Promise<AnalysisTask> {
    return request<AnalysisTask>(`/analysis-tasks/${taskId}`);
  },
  getAnalysisResult(workId: number): Promise<AnalysisResult> {
    return request<AnalysisResult>(`/works/${workId}/analysis`);
  },
};
