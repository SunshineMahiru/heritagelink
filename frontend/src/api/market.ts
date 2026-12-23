import { generateIdempotencyKey, request } from "./http";
import type {
  ConfirmPricingRequest,
  Intention,
  IntentionCreateRequest,
  MarketMatch,
  MarketTrend,
  Page,
  PricingConfirmation,
  PricingRequest,
  PricingSuggestion,
} from "./types";

export const marketApi = {
  getTrends(params: {
    craft_type: string;
    sub_type?: string;
    style?: string;
    time_range?: "1m" | "3m" | "6m" | "12m";
  }): Promise<MarketTrend> {
    return request<MarketTrend>("/market/trends", { query: params });
  },
  getMatches(
    workId: number,
    query: { status?: string; min_score?: number; page?: number; page_size?: number } = {},
  ): Promise<Page<MarketMatch>> {
    return request<Page<MarketMatch>>(`/market/matches/${workId}`, { query });
  },
  createPricing(payload: PricingRequest): Promise<PricingSuggestion> {
    return request<PricingSuggestion>("/market/pricing", { method: "POST", body: payload });
  },
  confirmPricing(pricingId: number, payload: ConfirmPricingRequest): Promise<PricingConfirmation> {
    return request<PricingConfirmation>(`/market/pricing/${pricingId}/confirm`, {
      method: "POST",
      body: payload,
      idempotencyKey: generateIdempotencyKey("confirm-pricing"),
    });
  },
  createWorkIntention(workId: number, payload: IntentionCreateRequest): Promise<Intention> {
    return request<Intention>(`/market/works/${workId}/interests`, {
      method: "POST",
      body: payload,
      idempotencyKey: generateIdempotencyKey("work-intention"),
    });
  },
};
