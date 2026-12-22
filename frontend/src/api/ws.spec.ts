import { describe, expect, it } from "vitest";

import { buildTicketWebSocketUrl } from "./ws";

describe("websocket ticket url", () => {
  it("appends ticket without long-lived token", () => {
    expect(buildTicketWebSocketUrl("wss://example.com/ws/tasks/1", "one-time-ticket")).toBe(
      "wss://example.com/ws/tasks/1?ticket=one-time-ticket",
    );
  });

  it("supports reconnect with after_sequence and existing query", () => {
    expect(buildTicketWebSocketUrl("wss://example.com/ws/agent/2?foo=bar", "ticket", 12)).toBe(
      "wss://example.com/ws/agent/2?foo=bar&ticket=ticket&after_sequence=12",
    );
  });
});
