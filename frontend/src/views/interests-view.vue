<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { marketApi } from "../api/market";
import type { Intention, IntentionReply, IntentionStatusUpdateRequest } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { toUserMessage } from "../utils/error";
import { formatDateTime, formatPrice } from "../utils/format";
import { INTENTION_STATUS_META } from "../utils/status";

const auth = useAuthStore();
const isBuyer = computed(() => auth.user?.role === "buyer");

const items = ref<Intention[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 10;
const statusFilter = ref("");
const loading = ref(false);
const errorMessage = ref("");

const selected = ref<Intention | null>(null);
const detailLoading = ref(false);
const detailError = ref("");
const actionError = ref("");
const actionLoading = ref(false);
const replyText = ref("");
const reasonText = ref("");
const resultText = ref("");

const STATUS_OPTIONS = [
  { value: "", label: "全部状态" },
  { value: "pending", label: "待处理" },
  { value: "accepted", label: "已接受" },
  { value: "rejected", label: "已拒绝" },
  { value: "closed", label: "已关闭" },
];

const CONTACT_LABELS: Record<string, string> = {
  phone: "手机号",
  email: "邮箱",
  wechat: "微信",
  other: "其他",
};

function statusMeta(status: string) {
  return INTENTION_STATUS_META[status] ?? { label: "未知", tagType: "info" as const };
}

function contactLabel(method: string): string {
  return CONTACT_LABELS[method] ?? method;
}

async function loadList() {
  loading.value = true;
  errorMessage.value = "";
  try {
    const query = {
      status: statusFilter.value || undefined,
      page: page.value,
      page_size: pageSize,
    };
    const result = isBuyer.value
      ? await marketApi.listSentIntentions(query)
      : await marketApi.listReceivedIntentions(query);
    items.value = result.items ?? [];
    total.value = result.total ?? items.value.length;
  } catch (error) {
    items.value = [];
    total.value = 0;
    errorMessage.value = toUserMessage(error);
  } finally {
    loading.value = false;
  }
}

async function selectIntention(intention: Intention) {
  actionError.value = "";
  detailError.value = "";
  detailLoading.value = true;
  replyText.value = "";
  reasonText.value = "";
  resultText.value = "";
  try {
    selected.value = await marketApi.getIntention(intention.intention_id);
  } catch (error) {
    selected.value = null;
    detailError.value = toUserMessage(error);
  } finally {
    detailLoading.value = false;
  }
}

async function refreshSelected() {
  if (!selected.value) {
    return;
  }
  selected.value = await marketApi.getIntention(selected.value.intention_id);
}

function handleSearch() {
  page.value = 1;
  selected.value = null;
  void loadList();
}

function handlePageChange(nextPage: number) {
  page.value = nextPage;
  selected.value = null;
  void loadList();
}

function buyerDisplay(intention: Intention): string {
  const buyer = intention.buyer;
  const company = buyer?.company_name ? `（${buyer.company_name}）` : "";
  return `${buyer?.display_name ?? "-"}${company}`;
}

async function submitStatus(payload: IntentionStatusUpdateRequest, successMessage: string): Promise<boolean> {
  if (!selected.value) {
    return false;
  }
  actionError.value = "";
  actionLoading.value = true;
  try {
    selected.value = await marketApi.updateIntentionStatus(selected.value.intention_id, payload);
    ElMessage.success(successMessage);
    await loadList();
    return true;
  } catch (error) {
    actionError.value = toUserMessage(error);
    return false;
  } finally {
    actionLoading.value = false;
  }
}

async function handleAccept() {
  await submitStatus({ status: "accepted", expected_status: "pending" }, "已接受对接意向");
}

async function handleReject() {
  const reason = reasonText.value.trim();
  if (reason.length < 1 || reason.length > 500) {
    ElMessage.warning("拒绝原因需为 1～500 字符");
    return;
  }
  if (await submitStatus({ status: "rejected", expected_status: "pending", reason }, "已拒绝对接意向")) {
    reasonText.value = "";
  }
}

async function handleClose() {
  const result = resultText.value.trim();
  if (result.length < 1 || result.length > 2000) {
    ElMessage.warning("合作结果需为 1～2000 字符");
    return;
  }
  if (await submitStatus({ status: "closed", expected_status: "accepted", result }, "已关闭对接意向并记录合作结果")) {
    resultText.value = "";
  }
}

async function handleReply() {
  if (!selected.value) {
    return;
  }
  const message = replyText.value.trim();
  if (message.length < 1 || message.length > 2000) {
    ElMessage.warning("回复内容需为 1～2000 字符");
    return;
  }
  actionError.value = "";
  actionLoading.value = true;
  try {
    const reply: IntentionReply = await marketApi.replyIntention(selected.value.intention_id, message);
    replyText.value = "";
    ElMessage.success("回复已发送");
    await refreshSelected();
    if (!selected.value?.replies.some((item) => item.reply_id === reply.reply_id)) {
      await refreshSelected();
    }
  } catch (error) {
    actionError.value = toUserMessage(error);
  } finally {
    actionLoading.value = false;
  }
}

onMounted(() => {
  void loadList();
});
</script>

<template>
  <div class="page-container" data-testid="interests-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">对接意向</h1>
        <p class="page-desc">
          {{
            isBuyer
              ? "查看已发出的对接意向、传承人回复与处理结果；待处理或已接受意向可继续回复。"
              : "查看作品收到的对接意向，查看联系方式、回复买家并接受、拒绝或关闭意向。"
          }}
        </p>
      </div>
      <el-button @click="loadList">刷新</el-button>
    </div>

    <section class="card">
      <div class="filter-row">
        <el-select v-model="statusFilter" placeholder="意向状态" style="width: 160px" @change="handleSearch">
          <el-option v-for="item in STATUS_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button type="primary" :loading="loading" @click="handleSearch">查询</el-button>
      </div>
      <el-alert v-if="errorMessage" type="error" :closable="false" class="mt-12" :title="errorMessage" />
    </section>

    <section class="card mt-16">
      <el-table
        v-loading="loading"
        :data="items"
        empty-text="暂无对接意向"
        style="width: 100%"
        row-key="intention_id"
        @row-click="selectIntention"
      >
        <el-table-column label="意向 ID" prop="intention_id" width="90" />
        <el-table-column label="作品" min-width="240" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.work?.title ?? `作品 #${row.work_id ?? "-"}` }}
          </template>
        </el-table-column>
        <el-table-column v-if="!isBuyer" label="买家" min-width="180">
          <template #default="{ row }">
            {{ buyerDisplay(row as Intention) }}
          </template>
        </el-table-column>
        <el-table-column label="意向说明" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.message }}</template>
        </el-table-column>
        <el-table-column label="期望" width="190">
          <template #default="{ row }">
            <div class="expect-cell small muted">
              <div>数量：{{ row.quantity ?? "—" }}</div>
              <div class="tabular-nums">单价：{{ row.intended_price ? formatPrice(row.intended_price) : "—" }}</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusMeta(row.status).tagType" size="small">{{ statusMeta(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="更新时间" width="160">
          <template #default="{ row }">{{ formatDateTime(row.updated_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="selectIntention(row as Intention)">查看详情</el-button>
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

    <section v-if="selected || detailLoading || detailError" v-loading="detailLoading" class="card mt-16">
      <h2 class="card-title">意向详情 #{{ selected?.intention_id ?? "" }}</h2>
      <el-alert v-if="detailError" type="error" :closable="false" :title="detailError" />
      <template v-if="selected">
        <div class="detail-grid mt-12">
          <div class="inset-box">
            <div class="metric-label">作品</div>
            <div>{{ selected.work?.title ?? `作品 #${selected.work_id ?? "-"}` }}</div>
          </div>
          <div class="inset-box">
            <div class="metric-label">状态</div>
            <el-tag :type="statusMeta(selected.status).tagType" size="small">
              {{ statusMeta(selected.status).label }}
            </el-tag>
          </div>
          <div class="inset-box">
            <div class="metric-label">买家</div>
            <div>{{ buyerDisplay(selected) }}</div>
          </div>
          <div class="inset-box">
            <div class="metric-label">联系方式</div>
            <div>{{ contactLabel(selected.contact_method) }}：{{ selected.contact_value }}</div>
          </div>
          <div class="inset-box">
            <div class="metric-label">期望数量 / 单价</div>
            <div>
              {{ selected.quantity ?? "—" }} /
              {{ selected.intended_price ? formatPrice(selected.intended_price) : "—" }}
            </div>
          </div>
          <div class="inset-box">
            <div class="metric-label">期望交付日期</div>
            <div>{{ selected.expected_delivery_at ?? "—" }}</div>
          </div>
        </div>
        <div class="mt-12">
          <div class="small muted">意向说明</div>
          <p class="message-text">{{ selected.message }}</p>
        </div>
        <el-alert
          v-if="selected.result"
          type="success"
          :closable="false"
          class="mt-12"
          :title="`合作结果：${selected.result}`"
        />

        <div class="mt-16">
          <div class="small muted">沟通回复（按时间升序）</div>
          <div v-if="selected.replies.length === 0" class="small muted mt-8">暂无回复</div>
          <div v-for="reply in selected.replies" :key="reply.reply_id" class="reply-item mt-8">
            <div class="small muted">
              {{ reply.sender_role === "inheritor" ? "传承人" : "买家" }} · {{ formatDateTime(reply.created_at) }}
            </div>
            <div>{{ reply.message }}</div>
          </div>
          <div v-if="selected.status !== 'rejected' && selected.status !== 'closed'" class="mt-12">
            <el-input
              v-model="replyText"
              data-testid="intention-reply-input"
              type="textarea"
              :rows="2"
              maxlength="2000"
              show-word-limit
              placeholder="输入回复内容（1～2000 字符）"
            />
            <el-button class="mt-8" data-testid="intention-reply-button" :loading="actionLoading" @click="handleReply">
              发送回复
            </el-button>
          </div>
        </div>

        <template v-if="!isBuyer && selected.status === 'pending'">
          <div class="action-box mt-16">
            <div class="small muted">处理待处理意向</div>
            <div class="flex-row mt-8">
              <el-button
                type="primary"
                data-testid="intention-accept-button"
                :loading="actionLoading"
                @click="handleAccept"
              >
                接受意向
              </el-button>
              <el-input
                v-model="reasonText"
                data-testid="intention-reject-reason"
                style="max-width: 360px"
                maxlength="500"
                placeholder="拒绝原因（1～500 字符，拒绝时必填）"
              />
              <el-button
                type="danger"
                plain
                data-testid="intention-reject-button"
                :loading="actionLoading"
                @click="handleReject"
              >
                拒绝意向
              </el-button>
            </div>
          </div>
        </template>

        <template v-if="!isBuyer && selected.status === 'accepted'">
          <div class="action-box mt-16">
            <div class="small muted">关闭已接受意向并记录合作结果</div>
            <div class="flex-row mt-8">
              <el-input
                v-model="resultText"
                data-testid="intention-close-result"
                style="max-width: 420px"
                maxlength="2000"
                placeholder="合作结果（1～2000 字符，关闭时必填）"
              />
              <el-button
                type="primary"
                plain
                data-testid="intention-close-button"
                :loading="actionLoading"
                @click="handleClose"
              >
                关闭意向
              </el-button>
            </div>
          </div>
        </template>

        <el-alert v-if="actionError" type="error" :closable="false" class="mt-12" :title="actionError" />
      </template>
    </section>
  </div>
</template>

<style scoped>
.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

.expect-cell {
  line-height: 1.5;
  white-space: nowrap;
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.message-text {
  margin: 6px 0 0;
  white-space: pre-wrap;
}

.reply-item {
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.action-box {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.flex-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
</style>
