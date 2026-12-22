export class ApiError extends Error {
  status: number;
  code: number;
  detail: string | null;
  errors: Array<{ field?: string; code?: string; message?: string }>;
  requestId: string | null;
  retryAfter: number | null;

  constructor(params: {
    message: string;
    status: number;
    code?: number;
    detail?: string | null;
    errors?: Array<{ field?: string; code?: string; message?: string }>;
    requestId?: string | null;
    retryAfter?: number | null;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code ?? -1;
    this.detail = params.detail ?? null;
    this.errors = params.errors ?? [];
    this.requestId = params.requestId ?? null;
    this.retryAfter = params.retryAfter ?? null;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function toUserMessage(error: unknown): string {
  if (isApiError(error)) {
    if (error.code === 42901) {
      return error.retryAfter != null ? `${error.message}（请 ${error.retryAfter} 秒后重试）` : error.message;
    }
    return error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "操作失败，请稍后重试。";
}

export function getFieldErrors(error: unknown): Record<string, string> {
  const result: Record<string, string> = {};
  if (!isApiError(error)) {
    return result;
  }
  for (const item of error.errors) {
    if (item.field && item.message) {
      result[item.field] = item.message;
    }
  }
  return result;
}
