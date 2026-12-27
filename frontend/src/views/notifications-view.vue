<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { notificationsApi } from "../api/notifications";
import type { NotificationItem } from "../api/types";
import { toUserMessage } from "../utils/error";
import { formatDateTime } from "../utils/format";

const router = useRouter();

const items = ref<NotificationItem[]>([]);
const total = ref(0);
const unreadCount = ref(0);
const page = ref(1);
const pageSize = 10;
const readFilter = ref<"" | "false" | "true">("");
const typeFilter = ref<"" | "system" | "match" | "publish" | "message">("");
const loading = ref(false);
const errorMessage = ref("");
const actionError = ref("");

const TYPE_LABELS: Record<string, string> = {
  system: "系统通知",
  match: "对接通知",
  publish: "发布通知",
  message: "沟通消息",
};

const hasUnread = computed(() => unreadCount.value > 0);

function typeLabel(type: string): string {
  return TYPE_LABELS[type] ?? type;
}

function typeTag(type: string): "info" | "success" | "warning" | "primary" {
  if (type === "match") {
    return "warning";
  }
  if (type === "publish") {
    return "success";
  }
  if (type === "message") {
    return "primary";
  }
  return "info";
}

async function loadNotifications() {
  loading.value = true;
  errorMessage.value = "";
  actionError.value = "";
  try {
    const result = await notificationsApi.list({
      is_read: readFilter.value || undefined,
      type: typeFilter.value || undefined,
      page: page.value,
      page_size: pageSize,
    });
    items.value = result.items ?? [];
    total.value = result.total ?? items.value.length;
    unreadCount.value = result.unread_count ?? 0;
  } catch (error) {
    items.value = [];
    total.value = 0;
    errorMessage.value = toUserMessage(error);
  } finally {
    loading.value = false;
  }
}

function handleFilterChange() {
  page.value = 1;
  void loadNotifications();
}

function handlePageChange(nextPage: number) {
  page.value = nextPage;
  void loadNotifications();
}

function applyNotificationRead(updated: NotificationItem | null | undefined, fallbackId: number): void {
  const previous = items.value.find((current) => current.notification_id === fallbackId);
  const nextItem = updated ?? (previous ? { ...previous, is_read: true, read_at: new Date().toISOString() } : null);
  if (!nextItem) {
    return;
  }
  items.value = items.value.map((current) =>
    current.notification_id === nextItem.notification_id ? nextItem : current,
  );
  if (previous && !previous.is_read && nextItem.is_read) {
    unreadCount.value = Math.max(0, unreadCount.value - 1);
  }
}

async function handleMarkRead(item: NotificationItem) {
  actionError.value = "";
  try {
    const updated = await notificationsApi.markRead(item.notification_id);
    applyNotificationRead(updated, item.notification_id);
    ElMessage.success("已标记为已读");
  } catch (error) {
    actionError.value = toUserMessage(error);
  }
}

async function handleOpen(item: NotificationItem) {
  if (!item.link) {
    return;
  }
  actionError.value = "";
  if (!item.is_read) {
    try {
      const updated = await notificationsApi.markRead(item.notification_id);
      applyNotificationRead(updated, item.notification_id);
    } catch {
      actionError.value = "标记已读失败，可稍后刷新列表同步";
    }
  }
  await router.push(item.link);
}

onMounted(() => {
  void loadNotifications();
});
</script>

<template>
  <div class="page-container" data-testid="notifications-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">通知中心</h1>
        <p class="page-desc">展示当前账号收到的系统、对接、发布与沟通通知；未读提醒以服务端计数为准。</p>
      </div>
      <div class="flex-row">
        <el-tag v-if="hasUnread" type="warning" data-testid="notifications-unread-count">
          未读 {{ unreadCount }} 条
        </el-tag>
        <el-tag v-else type="success" data-testid="notifications-unread-count">全部已读</el-tag>
        <el-button @click="loadNotifications">刷新</el-button>
      </div>
    </div>

    <section class="card">
      <div class="filter-row">
        <el-select
          v-model="readFilter"
          placeholder="阅读状态"
          aria-label="阅读状态"
          style="width: 160px"
          @change="handleFilterChange"
        >
          <el-option label="全部" value="" />
          <el-option label="未读" value="false" />
          <el-option label="已读" value="true" />
        </el-select>
        <el-select
          v-model="typeFilter"
          placeholder="通知类型"
          aria-label="通知类型"
          style="width: 170px"
          @change="handleFilterChange"
        >
          <el-option label="全部类型" value="" />
          <el-option label="系统通知" value="system" />
          <el-option label="对接通知" value="match" />
          <el-option label="发布通知" value="publish" />
          <el-option label="沟通消息" value="message" />
        </el-select>
      </div>
      <el-alert v-if="errorMessage" type="error" :closable="false" class="mt-12" :title="errorMessage" />
      <el-alert v-if="actionError" type="error" :closable="false" class="mt-12" :title="actionError" />
    </section>

    <section class="card mt-16">
      <el-table v-loading="loading" :data="items" empty-text="暂无通知" style="width: 100%" row-key="notification_id">
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <el-tag :type="typeTag(row.type)" size="small">{{ typeLabel(row.type) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="标题" min-width="180">
          <template #default="{ row }">
            <strong :class="{ 'unread-title': !row.is_read }">{{ row.title }}</strong>
          </template>
        </el-table-column>
        <el-table-column label="内容" min-width="260" show-overflow-tooltip>
          <template #default="{ row }">{{ row.content || "—" }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.is_read ? 'info' : 'warning'" size="small">
              {{ row.is_read ? "已读" : "未读" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="170">
          <template #default="{ row }">
            <el-button
              v-if="!row.is_read"
              link
              type="primary"
              :data-testid="`notification-read-${row.notification_id}`"
              @click="handleMarkRead(row as NotificationItem)"
            >
              标记已读
            </el-button>
            <el-button
              v-if="row.link"
              link
              type="primary"
              :data-testid="`notification-open-${row.notification_id}`"
              @click="handleOpen(row as NotificationItem)"
            >
              查看
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="total > 0" class="pagination-row">
        <el-pagination
          v-model:current-page="page"
          :page-size="pageSize"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="handlePageChange"
        />
      </div>
    </section>
  </div>
</template>

<style scoped>
.flex-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.unread-title {
  color: var(--hl-text);
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
