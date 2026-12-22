import { ApiError } from "../utils/error";
import type { ApiEnvelope, ApiFieldError } from "./types";

const API_BASE = "/api/v1";

let accessToken: string | null = null;
let refreshHandler: (() => Promise<string | null>) | null = null;
let authFailureHandler: (() => void) | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function getAccessToken(): string | null {
  return accessToken;
}

export function configureHttp(options: { refresh?: () => Promise<string | null>; onAuthFailure?: () => void }): void {
  if (options.refresh) {
    refreshHandler = options.refresh;
  }
  if (options.onAuthFailure) {
    authFailureHandler = options.onAuthFailure;
  }
}

function createRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null | string[]>;
  auth?: boolean;
  idempotencyKey?: string;
  skipAuthRefresh?: boolean;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

function buildUrl(path: string, query?: RequestOptions["query"]): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const params = new URLSearchParams();
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === "") {
        continue;
      }
      if (Array.isArray(value)) {
        for (const item of value) {
          params.append(key, item);
        }
      } else {
        params.append(key, String(value));
      }
    }
  }
  const queryString = params.toString();
  return `${API_BASE}${normalizedPath}${queryString ? `?${queryString}` : ""}`;
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  let payload: Partial<ApiEnvelope<unknown>> & { detail?: string; errors?: ApiFieldError[] } = {};
  try {
    payload = (await response.json()) as typeof payload;
  } catch {
    payload = {};
  }
  const retryAfterHeader = response.headers.get("Retry-After");
  const retryAfter = retryAfterHeader != null && retryAfterHeader !== "" ? Number(retryAfterHeader) : null;
  const message =
    typeof payload.message === "string" && payload.message ? payload.message : `请求失败（HTTP ${response.status}）`;
  return new ApiError({
    message,
    status: response.status,
    code: typeof payload.code === "number" ? payload.code : -1,
    detail: typeof payload.detail === "string" ? payload.detail : null,
    errors: Array.isArray(payload.errors) ? payload.errors : [],
    requestId: typeof payload.request_id === "string" ? payload.request_id : response.headers.get("X-Request-ID"),
    retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
  });
}

async function performRequest<T>(path: string, options: RequestOptions): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {
    Accept: "application/json",
    "X-Request-ID": createRequestId(),
    ...options.headers,
  };
  if (options.auth !== false && accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  if (options.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }

  let body: BodyInit | undefined;
  if (options.body instanceof FormData) {
    body = options.body;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  const response = await fetch(buildUrl(path, options.query), {
    method,
    headers,
    body,
    credentials: "include",
    signal: options.signal,
  });

  if (response.status === 204) {
    return undefined as T;
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  let payload: ApiEnvelope<T>;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    throw new ApiError({ message: "响应解析失败", status: response.status });
  }

  if (typeof payload.code !== "undefined" && payload.code !== 0) {
    throw new ApiError({
      message: payload.message ?? "请求失败",
      status: response.status,
      code: payload.code,
      requestId: payload.request_id ?? null,
      errors: Array.isArray((payload as { errors?: ApiFieldError[] }).errors)
        ? ((payload as { errors?: ApiFieldError[] }).errors ?? [])
        : [],
    });
  }
  return payload.data;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  try {
    return await performRequest<T>(path, options);
  } catch (error) {
    const shouldRefresh =
      error instanceof ApiError &&
      error.status === 401 &&
      (error.code === 40101 || error.code === 40102) &&
      !options.skipAuthRefresh &&
      options.auth !== false &&
      refreshHandler !== null;

    if (!shouldRefresh) {
      if (error instanceof ApiError && error.status === 401 && options.auth !== false && authFailureHandler) {
        authFailureHandler();
      }
      throw error;
    }

    const newToken = await refreshHandler!();
    if (!newToken) {
      authFailureHandler?.();
      throw error;
    }
    return performRequest<T>(path, { ...options, skipAuthRefresh: true });
  }
}

export function generateIdempotencyKey(prefix = "frontend"): string {
  return `${prefix}-${createRequestId()}`;
}
