import { request } from "./http";
import type { WsTicketRequest, WsTicketResponse } from "./types";

export const wsApi = {
  createTicket(payload: WsTicketRequest): Promise<WsTicketResponse> {
    return request<WsTicketResponse>("/ws/tickets", {
      method: "POST",
      body: payload,
    });
  },
};

export function buildTicketWebSocketUrl(websocketUrl: string, ticket: string, afterSequence?: number): string {
  const separator = websocketUrl.includes("?") ? "&" : "?";
  const params = new URLSearchParams({ ticket });
  if (typeof afterSequence === "number" && afterSequence > 0) {
    params.set("after_sequence", String(afterSequence));
  }
  return `${websocketUrl}${separator}${params.toString()}`;
}
