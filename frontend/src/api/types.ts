export interface ApiEnvelope<T> {
  code: number;
  message: string;
  data: T;
  request_id: string;
}

export interface ApiFieldError {
  field?: string;
  code?: string;
  message?: string;
}

export interface AuthUser {
  id: number;
  username: string;
  phone: string | null;
  email: string | null;
  role: "admin" | "inheritor" | "buyer";
  avatar_url: string | null;
  is_active: boolean;
  is_verified: boolean;
  cert_status: "unverified" | "pending" | "verified" | null;
  created_at: string;
  updated_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

export interface VerificationCodeRequest {
  target_type: "phone" | "email";
  target: string;
  purpose: "register";
}

export interface VerificationCodeResponse {
  challenge_id: number;
  target_type: "phone" | "email";
  target_masked: string;
  expires_in: number;
  resend_after: number;
}

export interface LoginRequest {
  identifier: string;
  password: string;
}

interface RegisterBase {
  username: string;
  password: string;
  phone?: string | null;
  email?: string | null;
  challenge_id: number;
  verification_code: string;
}

export interface InheritorRegisterRequest extends RegisterBase {
  role: "inheritor";
  phone: string;
  real_name: string;
  craft_types: Array<"ceramic" | "embroidery">;
  sub_types: string[];
  region: string;
  studio_name?: string | null;
  years_exp?: number | null;
  bio?: string | null;
  awards?: string[];
}

export interface BuyerRegisterRequest extends RegisterBase {
  role: "buyer";
  buyer_type: "brand" | "platform" | "collector" | "designer" | "other";
  interested_crafts: Array<"ceramic" | "embroidery">;
  company_name?: string | null;
  budget_range?: string | null;
  bio?: string | null;
}

export type RegisterRequest = InheritorRegisterRequest | BuyerRegisterRequest;

export interface WorkImage {
  image_id: number;
  original_url: string;
  thumbnail_url: string;
  sort_order: number;
  is_primary: boolean;
  width: number;
  height: number;
  file_size: number;
}

export interface InheritorSummary {
  id: number;
  display_name: string;
  avatar_url: string | null;
  is_certified: boolean;
}

export interface WorkListItem {
  id: number;
  title: string;
  craft_type: "ceramic" | "embroidery";
  sub_type: string | null;
  style_tags: string[];
  status: string;
  review_status: string;
  primary_image: WorkImage | null;
  price_min: string | null;
  price_max: string | null;
  inheritor: InheritorSummary;
  view_count: number;
  like_count: number;
  favorite_count: number;
  created_at: string;
  updated_at: string;
  published_at: string | null;
}

export interface WorkDetail extends WorkListItem {
  description: string | null;
  images: WorkImage[];
  analysis_summary: Record<string, unknown> | null;
  version: number;
  archived_at: string | null;
}

export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
  total_pages?: number;
}

export interface UploadedImage {
  image_id: number;
  owner_user_id: number;
  purpose: string;
  original_url: string;
  thumbnail_url: string;
  width: number;
  height: number;
  file_size: number;
  expires_at: string;
}

export interface CreateWorkRequest {
  title: string;
  description: string | null;
  craft_type: "ceramic" | "embroidery";
  sub_type: string;
  style_tags: string[];
  image_ids: number[];
}

export interface AnalysisTask {
  task_id: number;
  work_id: number;
  session_id: number;
  status: "queued" | "running" | "succeeded" | "failed";
  phase: string;
  progress: number;
  current_step: string | null;
  result_work_id: number | null;
  error: { code?: string; message?: string } | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface StyleTagPrediction {
  code: string;
  confidence: number;
}

export interface VlReviewRaw {
  is_degraded?: boolean;
  dimensions?: unknown;
  [key: string]: unknown;
}

export interface AnalysisSuggestion {
  category?: string;
  priority?: string;
  title?: string;
  detail?: string;
  reference?: string;
  [key: string]: unknown;
}

export interface AnalysisResult {
  work_id: number;
  task_id: number;
  craft_type_pred: string;
  craft_confidence: number;
  sub_type_pred: string;
  sub_confidence: number;
  style_tags: StyleTagPrediction[];
  complexity_score: number | null;
  quality_score: number | null;
  grad_cam_urls: string[];
  vl_review: VlReviewRaw | null;
  suggestions: AnalysisSuggestion[];
  model_version: Record<string, unknown>;
  inference_time: number;
  created_at: string;
}

export interface WsTicketRequest {
  channel_type: "agent_session" | "analysis_task";
  resource_id: number;
}

export interface WsTicketResponse {
  ticket: string;
  expires_in: number;
  websocket_url: string;
}

export interface PageParams {
  page?: number;
  page_size?: number;
  [key: string]: string | number | boolean | undefined | string[];
}
