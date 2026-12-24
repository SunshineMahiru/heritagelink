import { request } from "./http";
import type { NotificationItem, NotificationListResponse } from "./types";

export const notificationsApi = {
  list(
    query: {
      is_read?: "true" | "false";
      type?: "system" | "match" | "publish" | "message";
      page?: number;
      page_size?: number;
    } = {},
  ): Promise<NotificationListResponse> {
    return request<NotificationListResponse>("/notifications", { query });
  },
  markRead(notificationId: number): Promise<NotificationItem> {
    return request<NotificationItem>(`/notifications/${notificationId}/read`, { method: "PUT" });
  },
};
