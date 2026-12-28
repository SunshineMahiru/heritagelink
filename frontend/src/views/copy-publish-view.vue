<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { isApiError, toUserMessage } from "../utils/error";
import { publishApi } from "../api/publish";
import { worksApi } from "../api/works";
import type { CopyDraft, PublishRecord, WorkDetail } from "../api/types";
import { useAgentSessionProgress } from "../composables/useAgentSessionProgress";
import { useAuthStore } from "../stores/auth";
import { formatDateTime } from "../utils/format";
import { copyTextToClipboard, getContentTypeLabel, getDraftStatusLabel, PLATFORM_OPTIONS } from "../utils/publish";
import { getTaskPhaseLabel, getWorkStatusMeta, PUBLISH_STATUS_META } from "../utils/status";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const workId = computed(() => Number(route.params.workId));
const isAdmin = computed(() => auth.user?.role === "admin");

const work = ref<WorkDetail | null>(null);
const drafts = ref<CopyDraft[]>([]);
const selectedDraftId = ref<number | null>(null);
const loading = ref(false);
const draftsLoading = ref(false);
const errorMessage = ref("");
const draftsError = ref("");
const records = ref<PublishRecord[]>([]);
const recordsLoading = ref(false);
const recordsError = ref("");

const generatingError = ref("");
const instructions = ref("");

const editTitle = ref("");
const editContent = ref("");
const savingEdit = ref(false);
const editMessage = ref("");
const editError = ref("");

const platform = ref<"heritage_link" | "external_manual">("heritage_link");
const publishing = ref(false);
const publishError = ref("");
const publishResult = ref<PublishRecord | null>(null);

const {
  state: sessionState,
  start: startSession,
  stop: stopSession,
} = useAgentSessionProgress({
  onCompleted: () => {
    ElMessage.success("文案生成完成，已刷新草稿列表");
    void loadDrafts();
  },
  onFailed: (message) => {
    generatingError.value = message;
  },
});

const selectedDraft = computed(() => drafts.value.find((item) => item.draft_id === selectedDraftId.value) ?? null);
const sessionActive = computed(
  () =>
    sessionState.transport !== "idle" &&
    !["completed", "failed"].includes(sessionState.status) &&
    // 到达 reviewing 阶段表示草稿已生成并等待人工审阅，不再显示为“生成中”
    sessionState.phase !== "reviewing",
);

// 文案生成在 reviewing 阶段中断等待人工确认（不会收到 completed）；到达该阶段时自动刷新草稿列表，
// 避免用户必须手动点击“刷新草稿”才能看到生成结果（P4-04 流程 2 实测发现）。
watch(
  () => sessionState.phase,
  (phase) => {
    if (phase === "reviewing") {
      void loadDrafts();
    }
  },
);
const canUsePublishing = computed(() => {
  if (!work.value) {
    return false;
  }
  return ["matched", "published"].includes(work.value.status);
});

function publishRecordStatusLabel(record: PublishRecord): string {
  if (record.platform === "external_manual" && record.status === "approved") {
    return "已记录，待外部平台发布";
  }
  return PUBLISH_STATUS_META[record.status]?.label ?? "—";
}
const isDirty = computed(() => {
  if (!selectedDraft.value) {
    return false;
  }
  return editTitle.value !== selectedDraft.value.title || editContent.value !== selectedDraft.value.content;
});

// 仅在切换草稿时重置编辑区；保存后刷新同一草稿列表不应清空“已保存，当前版本”提示
watch(
  () => selectedDraft.value?.draft_id,
  () => {
    const draft = selectedDraft.value;
    editTitle.value = draft?.title ?? "";
    editContent.value = draft?.content ?? "";
    editMessage.value = "";
    editError.value = "";
  },
);

async function loadWork() {
  if (!Number.isFinite(workId.value) || workId.value <= 0) {
    errorMessage.value = "作品 ID 不合法";
    return;
  }
  try {
    work.value = await worksApi.getWork(workId.value);
  } catch (error) {
    errorMessage.value = toUserMessage(error);
  }
}

async function loadDrafts() {
  draftsLoading.value = true;
  draftsError.value = "";
  try {
    const result = await publishApi.listDrafts({ work_id: workId.value, page: 1, page_size: 50 });
    drafts.value = result.items ?? [];
    if (drafts.value.length > 0) {
      const stillExists = drafts.value.some((item) => item.draft_id === selectedDraftId.value);
      if (!stillExists) {
        selectedDraftId.value = drafts.value[0].draft_id;
      }
    } else {
      selectedDraftId.value = null;
    }
  } catch (error) {
    drafts.value = [];
    draftsError.value = toUserMessage(error);
  } finally {
    draftsLoading.value = false;
  }
}

async function loadRecords() {
  recordsLoading.value = true;
  recordsError.value = "";
  try {
    const result = await publishApi.listRecords({ work_id: workId.value, page: 1, page_size: 20 });
    records.value = result.items ?? [];
  } catch (error) {
    records.value = [];
    recordsError.value = toUserMessage(error);
  } finally {
    recordsLoading.value = false;
  }
}

async function initialize() {
  loading.value = true;
  await loadWork();
  if (work.value && canUsePublishing.value) {
    await Promise.all([loadDrafts(), loadRecords()]);
  }
  loading.value = false;
}

async function handleGenerateCopy() {
  if (isAdmin.value) {
    return;
  }
  if (!work.value || work.value.status !== "matched") {
    ElMessage.warning("仅已定价（matched）作品可生成营销文案");
    return;
  }
  generatingError.value = "";
  publishResult.value = null;
  try {
    const response = await publishApi.generateCopy({
      work_id: workId.value,
      instructions: instructions.value.trim() || null,
    });
    ElMessage.success("已提交文案生成任务，正在等待生成进度");
    await startSession(response.session_id);
  } catch (error) {
    generatingError.value = toUserMessage(error);
  }
}

async function handleSaveDraft() {
  if (isAdmin.value) {
    return;
  }
  const draft = selectedDraft.value;
  if (!draft) {
    return;
  }
  const title = editTitle.value.trim();
  if (title.length < 1 || title.length > 200) {
    ElMessage.warning("文案标题需为 1～200 字符");
    return;
  }
  if (editContent.value.length < 1 || editContent.value.length > 20000) {
    ElMessage.warning("文案正文需为 1～20000 字符");
    return;
  }
  savingEdit.value = true;
  editError.value = "";
  editMessage.value = "";
  try {
    const updated = await publishApi.updateDraft(draft.draft_id, {
      title,
      content: editContent.value,
      version: draft.version,
    });
    drafts.value = drafts.value.map((item) => (item.draft_id === updated.draft_id ? updated : item));
    editTitle.value = updated.title;
    editMessage.value = `已保存，当前版本 v${updated.version}`;
    ElMessage.success("文案已保存");
  } catch (error) {
    if (isApiError(error) && error.code === 40903) {
      editError.value = "草稿版本冲突（旧确认已失效或草稿已被修改），请刷新草稿列表后重新编辑。";
    } else {
      editError.value = toUserMessage(error);
    }
  } finally {
    savingEdit.value = false;
  }
}

async function handleConfirmPublish() {
  if (isAdmin.value) {
    return;
  }
  const draft = selectedDraft.value;
  if (!draft) {
    ElMessage.warning("请先选择要发布的文案版本");
    return;
  }
  if (isDirty.value) {
    ElMessage.warning("当前有未保存的编辑，请先保存再确认发布");
    return;
  }
  const title = editTitle.value.trim();
  if (title.length < 1 || title.length > 200) {
    ElMessage.warning("最终标题需为 1～200 字符");
    return;
  }
  publishing.value = true;
  publishError.value = "";
  publishResult.value = null;
  try {
    const result = await publishApi.confirmPublish({
      work_id: workId.value,
      draft_id: draft.draft_id,
      expected_draft_version: draft.version,
      platform: platform.value,
      title,
      content: editContent.value,
    });
    publishResult.value = result;
    if (platform.value === "heritage_link") {
      ElMessage.success("已确认发布到遗脉平台");
      await loadWork();
    } else {
      ElMessage.success("已生成外部平台发布记录，请复制文案后自行粘贴发布");
    }
    await Promise.all([loadDrafts(), loadRecords()]);
  } catch (error) {
    if (isApiError(error) && error.code === 40903) {
      publishError.value = "草稿已被修改或状态不符（旧确认已失效），请刷新草稿列表后重新确认。";
    } else {
      publishError.value = toUserMessage(error);
    }
  } finally {
    publishing.value = false;
  }
}

async function handleCopyExternally() {
  const text = publishResult.value?.copy_text || editContent.value;
  const ok = await copyTextToClipboard(text);
  if (ok) {
    ElMessage.success("已复制到剪贴板");
  } else {
    ElMessage.warning("当前环境不支持自动复制，请手动选择文案复制");
  }
}

function goMarket() {
  void router.push({ name: "market-match", params: { workId: workId.value } });
}

function goWorks() {
  void router.push({ name: "works" });
}

onMounted(() => {
  void initialize();
});

function stopGeneration() {
  stopSession();
}
</script>

<template>
  <div v-loading="loading" class="page-container" data-testid="copy-publish-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">文案确认与发布</h1>
        <p v-if="work" class="page-desc">
          {{ work.title }} · 状态：<el-tag :type="getWorkStatusMeta(work.status).tagType" size="small">{{
            getWorkStatusMeta(work.status).label
          }}</el-tag>
        </p>
      </div>
      <div class="flex-row">
        <el-button @click="goWorks">返回作品管理</el-button>
        <el-button @click="goMarket">返回市场匹配</el-button>
      </div>
    </div>

    <el-alert v-if="errorMessage" type="error" :closable="false" class="mb-16" :title="errorMessage" />
    <el-alert v-if="work && !canUsePublishing" type="warning" :closable="false" class="mb-16">
      <template #title
        >作品当前状态为“{{ getWorkStatusMeta(work.status).label }}”，需先完成定价确认后方可生成与发布文案。</template
      >
    </el-alert>

    <el-alert
      v-if="isAdmin && work && canUsePublishing"
      type="info"
      :closable="false"
      class="mb-16"
      data-testid="publish-admin-readonly-alert"
      title="管理员只读预览：文案生成、修改与确认发布仅作品归属传承人可操作。"
    />

    <template v-if="work && canUsePublishing">
      <section v-if="!isAdmin" class="card">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">生成多版本文案</h2>
            <p class="card-subtitle">
              系统将生成电商详情、社交媒体与展览介绍三类文案；重新生成会另存为新草稿，不覆盖已编辑版本。
            </p>
          </div>
          <el-button
            type="primary"
            data-testid="generate-copy-button"
            :loading="sessionActive"
            @click="handleGenerateCopy"
          >
            生成文案（至少 2 版）
          </el-button>
        </div>
        <el-form label-position="top" class="mt-12">
          <el-form-item label="额外要求（选填，1000 字以内）">
            <el-input
              v-model="instructions"
              type="textarea"
              :rows="2"
              maxlength="1000"
              show-word-limit
              placeholder="如：突出缠枝莲纹的寓意，语气克制专业"
            />
          </el-form-item>
        </el-form>

        <el-alert v-if="generatingError" type="error" :closable="false" class="mt-12" :title="generatingError" />

        <div v-if="sessionActive" class="session-box mt-12">
          <div class="flex-between">
            <strong>文案生成中：{{ sessionState.currentStep || getTaskPhaseLabel(sessionState.phase) }}</strong>
            <span class="small muted">{{ Math.round((sessionState.progress || 0) * 100) }}%</span>
          </div>
          <div class="progress-bar-track mt-8">
            <div class="progress-bar-fill" :style="{ width: `${Math.round((sessionState.progress || 0) * 100)}%` }" />
          </div>
          <div class="flex-between mt-8 small muted">
            <span>
              进度更新：{{ sessionState.transport === "websocket" && sessionState.connected ? "实时同步" : "定时同步" }}
            </span>
            <el-button link size="small" @click="stopGeneration">暂停进度刷新</el-button>
          </div>
          <el-alert
            v-if="sessionState.degradedReason"
            type="warning"
            :closable="false"
            class="mt-8"
            :title="sessionState.degradedReason"
          />
        </div>
      </section>

      <el-alert v-if="draftsError" type="error" :closable="false" class="mt-16" :title="draftsError">
        <template #default>
          <el-button size="small" class="mt-8" @click="loadDrafts">重新加载草稿</el-button>
        </template>
      </el-alert>

      <section v-loading="draftsLoading" class="card mt-16">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">文案版本（共 {{ drafts.length }} 版）</h2>
            <p class="card-subtitle">
              {{
                isAdmin
                  ? "选择任一版本查看文案标题与正文（只读）。"
                  : "选择任一版本即可编辑标题与正文；外部平台仅提供文案复制，不会自动发布。"
              }}
            </p>
          </div>
          <el-button size="small" @click="loadDrafts">刷新草稿</el-button>
        </div>

        <div v-if="drafts.length === 0" class="placeholder-box mt-16" data-testid="drafts-empty-state">
          <div>
            <strong>{{ isAdmin ? "该作品暂无文案草稿" : "暂无文案草稿" }}</strong>
            <p v-if="!isAdmin" class="small">点击「生成文案」后，各版本文案将分别保存为草稿；生成完成后可刷新查看。</p>
          </div>
        </div>

        <template v-else>
          <div class="draft-cards mt-16">
            <button
              v-for="draft in drafts"
              :key="draft.draft_id"
              type="button"
              class="draft-card"
              :class="{ active: draft.draft_id === selectedDraftId }"
              @click="selectedDraftId = draft.draft_id"
            >
              <div class="flex-between">
                <strong>{{ getContentTypeLabel(draft.content_type) }}</strong>
                <el-tag size="small" type="info">v{{ draft.version }}</el-tag>
              </div>
              <div class="draft-title" :title="draft.title">{{ draft.title }}</div>
              <div class="small muted mt-8">
                {{ getDraftStatusLabel(draft.status) }} · 来源
                {{ draft.source === "agent" ? "智能生成" : "手动创建" }} · {{ draft.word_count }} 字
              </div>
              <div class="small muted">更新于 {{ formatDateTime(draft.updated_at) }}</div>
            </button>
          </div>

          <div v-if="selectedDraft" class="edit-panel mt-16">
            <template v-if="isAdmin">
              <div class="flex-between">
                <h3 class="card-title" style="margin: 0">
                  只读预览：{{ getContentTypeLabel(selectedDraft.content_type) }}（草稿 #{{
                    selectedDraft.draft_id
                  }}，v{{ selectedDraft.version }}）
                </h3>
                <el-tag size="small" type="info">{{ getDraftStatusLabel(selectedDraft.status) }}</el-tag>
              </div>
              <div class="admin-draft-readonly mt-12" data-testid="admin-draft-readonly">
                <div class="admin-draft-field">
                  <span class="admin-draft-label">标题</span>
                  <p class="admin-draft-title" data-testid="admin-draft-title">{{ selectedDraft.title }}</p>
                </div>
                <div class="admin-draft-field">
                  <span class="admin-draft-label">正文</span>
                  <p class="admin-draft-content" data-testid="admin-draft-content">{{ selectedDraft.content }}</p>
                </div>
              </div>
            </template>
            <template v-else>
              <div class="flex-between">
                <h3 class="card-title" style="margin: 0">
                  编辑：{{ getContentTypeLabel(selectedDraft.content_type) }}（草稿 #{{ selectedDraft.draft_id }}，v{{
                    selectedDraft.version
                  }}）
                </h3>
                <span v-if="isDirty" class="small warning-text">有未保存修改</span>
              </div>
              <el-form label-position="top" class="mt-12">
                <el-form-item label="标题（1～200 个字符）" required>
                  <el-input v-model="editTitle" data-testid="draft-title-input" maxlength="200" show-word-limit />
                </el-form-item>
                <el-form-item label="正文（1～20000 个字符）" required>
                  <el-input
                    v-model="editContent"
                    data-testid="draft-content-input"
                    type="textarea"
                    :rows="10"
                    maxlength="20000"
                    show-word-limit
                  />
                </el-form-item>
              </el-form>
              <el-alert v-if="editError" type="error" :closable="false" class="mb-12" :title="editError" />
              <div class="flex-row">
                <el-button
                  data-testid="save-draft-button"
                  :loading="savingEdit"
                  :disabled="!isDirty"
                  @click="handleSaveDraft"
                >
                  保存编辑
                </el-button>
                <span v-if="editMessage" class="small success-text">{{ editMessage }}</span>
              </div>
            </template>
          </div>
        </template>
      </section>

      <section v-if="!isAdmin && selectedDraft" class="card mt-16">
        <h2 class="card-title">确认与发布</h2>
        <p class="card-subtitle">确认发布时将校验草稿版本与内容是否一致；若草稿有修改或确认已过期，需重新确认。</p>

        <el-radio-group v-model="platform" class="mt-12">
          <el-radio v-for="item in PLATFORM_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</el-radio>
        </el-radio-group>

        <el-alert
          v-if="platform === 'external_manual'"
          type="info"
          :closable="false"
          class="mt-12"
          title="外部平台发布：本平台仅生成文案并记录发布操作，不会改动作品状态，也不会代为发布至外部平台。"
        />

        <div class="publish-summary inset-box mt-12">
          <div class="small muted">
            将发布：{{ getContentTypeLabel(selectedDraft.content_type) }} · 草稿 #{{ selectedDraft.draft_id }} · v{{
              selectedDraft.version
            }}
          </div>
          <div class="mt-8">
            <strong>{{ editTitle }}</strong>
          </div>
        </div>

        <el-alert v-if="publishError" type="error" :closable="false" class="mt-12" :title="publishError" />
        <div class="flex-row mt-12">
          <el-button
            type="primary"
            data-testid="confirm-publish-button"
            :loading="publishing"
            :disabled="isDirty"
            @click="handleConfirmPublish"
          >
            确认发布
          </el-button>
          <span v-if="isDirty" class="small warning-text">请先保存当前编辑后再确认发布</span>
        </div>

        <div v-if="publishResult" class="publish-result mt-16">
          <el-alert
            :type="publishResult.platform === 'heritage_link' ? 'success' : 'info'"
            :closable="false"
            :title="`发布记录 #${publishResult.publish_record_id} · ${publishResult.platform === 'heritage_link' ? '遗脉平台' : '外部手工'} · 状态 ${publishRecordStatusLabel(publishResult)}`"
          />
          <template v-if="publishResult.platform === 'external_manual'">
            <p class="small muted mt-8">以下为可直接复制的最终文案（不会自动发布至外部平台）：</p>
            <div class="copy-box">
              <div>
                <strong>{{ publishResult.title }}</strong>
              </div>
              <pre class="copy-content">{{ publishResult.copy_text || publishResult.content }}</pre>
            </div>
            <el-button type="primary" plain class="mt-8" @click="handleCopyExternally">复制外部平台文案</el-button>
          </template>
          <template v-else>
            <p class="small muted mt-8">
              作品已在遗脉平台发布，买家端可见；发布链接：
              {{ publishResult.published_url || "由买家端公开列表查看" }}
            </p>
          </template>
        </div>
      </section>

      <section v-loading="recordsLoading" class="card mt-16" data-testid="publish-records-section">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">发布记录（共 {{ records.length }} 条）</h2>
            <p class="card-subtitle">仅展示已确认发布的历史记录，按时间倒序排列。</p>
          </div>
          <el-button size="small" @click="loadRecords">刷新记录</el-button>
        </div>

        <el-alert v-if="recordsError" type="error" :closable="false" class="mt-12" :title="recordsError">
          <template #default>
            <el-button size="small" class="mt-8" @click="loadRecords">重新加载发布记录</el-button>
          </template>
        </el-alert>

        <div v-else-if="records.length === 0" class="placeholder-box mt-16">
          <div>
            <strong>暂无发布记录</strong>
          </div>
        </div>

        <div v-else class="publish-record-list mt-16">
          <article v-for="record in records" :key="record.publish_record_id" class="publish-record-item">
            <div class="flex-between">
              <strong>{{ record.title }}</strong>
              <el-tag size="small" type="info">{{ publishRecordStatusLabel(record) }}</el-tag>
            </div>
            <p class="small muted mt-8">
              记录 #{{ record.publish_record_id }} ·
              {{ record.platform === "heritage_link" ? "遗脉平台" : "外部手工" }} ·
              {{ getContentTypeLabel(record.content_type) }} · 确认于 {{ formatDateTime(record.created_at) }}
            </p>
            <p class="publish-record-content">{{ record.content }}</p>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.session-box {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.draft-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}

.draft-card {
  padding: 12px;
  text-align: left;
  background: #fff;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  cursor: pointer;
  font: inherit;
}

.draft-card.active {
  border-color: var(--hl-primary);
  box-shadow: 0 0 0 1px var(--hl-primary) inset;
}

.draft-title {
  display: -webkit-box;
  min-height: calc(1.5em * 2);
  margin-top: 8px;
  overflow: hidden;
  font-size: 13px;
  line-height: 1.5;
  text-overflow: clip;
  white-space: normal;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.edit-panel {
  padding-top: 16px;
  border-top: 1px solid var(--hl-border);
}

.warning-text {
  color: var(--hl-warning);
}

.success-text {
  color: var(--hl-success);
}

.publish-summary {
  min-height: auto;
}

.copy-box {
  max-height: 220px;
  overflow-y: auto;
  padding: 10px 12px;
  margin-top: 8px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.copy-content {
  margin: 6px 0 0;
  font-family: inherit;
  font-size: 13px;
  white-space: pre-wrap;
}

.admin-draft-readonly {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
}

.admin-draft-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.admin-draft-label {
  color: var(--hl-muted);
  font-size: 12px;
  font-weight: 600;
}

.admin-draft-title {
  margin: 0;
  color: var(--hl-text);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.6;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.admin-draft-content {
  margin: 0;
  color: var(--hl-text);
  font-size: 13.5px;
  line-height: 1.8;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.publish-record-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.publish-record-item {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.publish-record-item p {
  margin: 0;
}

.publish-record-content {
  margin-top: 8px !important;
  color: var(--hl-text);
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
</style>
