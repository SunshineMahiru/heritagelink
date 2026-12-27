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

export interface AnalysisModelVersion {
  image?: string;
  vl?: string;
  text?: string;
  [key: string]: unknown;
}

export interface AnalysisSuggestionReference {
  doc_id?: number;
  chunk_id?: number;
  title?: string;
  source?: string;
}

export interface AnalysisSuggestion {
  category?: string;
  priority?: string;
  title?: string;
  detail?: string;
  reference?: AnalysisSuggestionReference | string | null;
  [key: string]: unknown;
}

export interface AnalysisResult {
  work_id: number;
  task_id: number | null;
  craft_type_pred: string;
  craft_confidence: number;
  sub_type_pred: string | null;
  sub_confidence: number | null;
  style_tags: StyleTagPrediction[];
  complexity_score: number | null;
  quality_score: number | null;
  grad_cam_urls: string[];
  vl_review: VlReviewRaw | null;
  suggestions: AnalysisSuggestion[];
  model_version: AnalysisModelVersion;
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

export interface MarketTrend {
  trend_summary: string;
  price_range: {
    min: string | null;
    max: string | null;
    median: string | null;
    q1: string | null;
    q3: string | null;
  };
  hot_styles: Array<{ code: string; sample_count: number }>;
  demand_level: string | null;
  sample_count: number;
  data_deadline: string;
  disclaimer: string;
  sources: Array<{ source_url: string; collected_at: string }>;
}

export interface MarketMatch {
  match_id: number;
  work_id: number;
  buyer: {
    buyer_id: number;
    display_name: string;
    buyer_type: string;
    company_name: string | null;
    interested_crafts: string[];
  };
  match_score: number;
  match_reason: string;
  status: string;
  created_at: string;
  updated_at: string;
  data_deadline: string;
}

export interface PricingRequest {
  work_id: number;
  material_cost: string;
  hours_spent: number;
  hourly_rate?: string;
  complexity_score?: number | null;
}

export interface PricingSuggestion {
  pricing_id: number;
  work_id: number;
  currency: string;
  amount_unit: string;
  hours_unit: string;
  material_cost: string | number;
  hours_spent: string | number;
  hourly_rate: string | number;
  suggested_min: string;
  suggested_max: string;
  suggested_price: string;
  pricing_logic: string;
  limitations: string[];
  factors: Array<{ factor: string; weight: number; impact: string }>;
  data_deadline: string;
  disclaimer: string;
  created_at: string;
}

export interface PricingConfirmation {
  pricing_confirmation_id: number;
  pricing_id: number;
  work_id: number;
  price_min: string;
  price_max: string;
  currency: string;
  confirmed_by: number;
  confirmed_at: string;
  work: WorkDetail;
}

export interface ConfirmPricingRequest {
  price_min: string;
  price_max: string;
  note?: string | null;
  expected_work_status: "analyzed";
}

export interface CopyDraft {
  draft_id: number;
  work_id: number;
  content_type: "ecommerce" | "social" | "exhibition";
  title: string;
  content: string;
  tone: string | null;
  status: string;
  review_status: string;
  source: string;
  version: number;
  word_count: number;
  created_at: string;
  updated_at: string;
}

export interface GenerateCopyRequest {
  work_id: number;
  versions?: string[];
  instructions?: string | null;
}

export interface GenerateCopyResponse {
  session_id: number;
  work_id: number;
  status: string;
  phase: string;
  requested_versions: string[];
}

export interface UpdateDraftRequest {
  title?: string;
  content?: string;
  tone?: string | null;
  version: number;
}

export interface ConfirmPublishRequest {
  work_id: number;
  draft_id: number;
  expected_draft_version: number;
  platform: "heritage_link" | "external_manual";
  title: string;
  content: string;
}

export interface PublishRecord {
  publish_record_id: number;
  work_id: number;
  draft_id: number;
  platform: string;
  content_type: string;
  title: string;
  content: string;
  status: string;
  review_status: string;
  confirmed_by: number;
  published_url: string | null;
  copy_text: string | null;
  external_action: string | null;
  failure_reason: string | null;
  created_at: string;
  published_at: string | null;
}

export type AgentSessionType = "analysis" | "market_match" | "copywriting" | "chat";

export interface AgentSession {
  session_id: number;
  session_type: string;
  work_id: number | null;
  status: string;
  phase: string;
  resumable_phase: string | null;
  current_step: string | null;
  progress: number;
  last_message_preview: string | null;
  title?: string | null;
  total_tokens: number;
  total_latency: number;
  created_at: string;
  updated_at: string;
}

export interface AgentSessionCreateRequest {
  session_type: AgentSessionType;
  message?: string | null;
  work_id?: number | null;
}

export interface AgentSessionListQuery {
  session_type?: AgentSessionType | string;
  status?: string;
  work_id?: number;
  sort?: "updated_at_desc" | "created_at_desc" | "created_at_asc";
  page?: number;
  page_size?: number;
}

export interface AgentMessageCreateRequest {
  message: string;
  expected_phase?: string | null;
}

export interface AgentMessage {
  message_id: number;
  session_id: number;
  sender: string;
  content: string;
  content_type: string;
  sequence: number;
  created_at: string;
}

export interface AgentMessageSendResponse {
  message: AgentMessage;
  session: AgentSession;
}

export type AgentToolCallStatus = "success" | "error" | "timeout";

export interface AgentToolCall {
  id: number;
  session_id: number;
  tool_name: string;
  tool_input: Record<string, unknown> | null;
  tool_output: Record<string, unknown> | null;
  status: AgentToolCallStatus | string;
  error_message: string | null;
  latency: number;
  tokens_used: number;
  created_at: string;
}

export interface AgentMessageListQuery {
  after_sequence?: number;
  page?: number;
  page_size?: number;
}

export interface AgentToolCallListQuery {
  tool_name?: string;
  status?: string;
  page?: number;
  page_size?: number;
}

export interface KnowledgeDocDetail {
  doc_id: number;
  parent_doc_id: number | null;
  title: string;
  content: string;
  craft_type: string | null;
  sub_type: string | null;
  doc_type: string | null;
  source: string | null;
  source_url: string | null;
  collected_at: string | null;
  chunk_index: number | null;
}

export interface KnowledgeCitationItem {
  docId: number | null;
  chunkId: number | null;
  chunkIndex: number | null;
  title: string;
  snippet: string;
  source: string;
  similarity: number | null;
  searchMode: string;
}

export interface SearchKnowledgeSummary {
  total: number;
  degraded: boolean;
  searchMode: string;
  queryVersion: string | null;
  items: KnowledgeCitationItem[];
}

export interface IntentionCreateRequest {
  message: string;
  contact_method: "phone" | "email" | "wechat" | "other";
  contact_value: string;
  quantity?: number | null;
  intended_price?: string | null;
  expected_delivery_at?: string | null;
}

export interface IntentionReply {
  reply_id: number;
  intention_id: number;
  sender_id: number;
  sender_role: "inheritor" | "buyer";
  message: string;
  created_at: string;
}

export interface IntentionPartyBuyer {
  buyer_id: number;
  display_name: string;
  buyer_type: string;
  company_name: string | null;
  interested_crafts: string[];
  bio: string | null;
}

export interface IntentionPartyInheritor {
  inheritor_id: number;
  display_name: string;
  avatar_url: string | null;
  region: string | null;
  craft_types: string[];
  is_certified: boolean;
}

export interface Intention {
  intention_id: number;
  match_id: number | null;
  custom_request_id: number | null;
  work_id: number | null;
  work: WorkListItem | null;
  buyer: IntentionPartyBuyer;
  inheritor: IntentionPartyInheritor;
  message: string;
  contact_method: string;
  contact_value: string;
  quantity: number | null;
  intended_price: string | null;
  expected_delivery_at: string | null;
  status: "pending" | "accepted" | "rejected" | "closed";
  result: string | null;
  replies: IntentionReply[];
  created_at: string;
  updated_at: string;
  closed_at: string | null;
}

export interface IntentionStatusUpdateRequest {
  status: "accepted" | "rejected" | "closed";
  expected_status: "pending" | "accepted" | "rejected" | "closed";
  reason?: string | null;
  result?: string | null;
}

export interface NotificationItem {
  notification_id: number;
  title: string;
  content: string | null;
  type: "system" | "match" | "publish" | "message";
  is_read: boolean;
  link: string | null;
  created_at: string;
  read_at: string | null;
}

export interface NotificationListResponse extends Page<NotificationItem> {
  unread_count: number;
}
