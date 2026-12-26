<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { isApiError, toUserMessage } from "../utils/error";
import { publishApi } from "../api/publish";
import { worksApi } from "../api/works";
import type { CopyDraft, PublishRecord, WorkDetail } from "../api/types";
import { useAgentSessionProgress } from "../composables/useAgentSessionProgress";
import { formatDateTime } from "../utils/format";
import { copyTextToClipboard, getContentTypeLabel, getDraftStatusLabel, PLATFORM_OPTIONS } from "../utils/publish";
import { getTaskPhaseLabel } from "../utils/status";

const route = useRoute();
const router = useRouter();
const workId = computed(() => Number(route.params.workId));

const work = ref<WorkDetail | null>(null);
const drafts = ref<CopyDraft[]>([]);
const selectedDraftId = ref<number | null>(null);
const loading = ref(false);
const draftsLoading = ref(false);
const errorMessage = ref("");
const draftsError = ref("");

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

async function initialize() {
  loading.value = true;
  await loadWork();
  if (work.value && canUsePublishing.value) {
    await loadDrafts();
  }
  loading.value = false;
}

async function handleGenerateCopy() {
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
    await loadDrafts();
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
          {{ work.title }} · 状态：<el-tag size="small">{{ work.status }}</el-tag>
        </p>
      </div>
      <div class="flex-row">
        <el-button @click="goWorks">返回作品管理</el-button>
        <el-button @click="goMarket">返回市场匹配</el-button>
      </div>
    </div>

    <el-alert v-if="errorMessage" type="error" :closable="false" class="mb-16" :title="errorMessage" />
    <el-alert v-if="work && !canUsePublishing" type="warning" :closable="false" class="mb-16">
      <template #title>作品当前状态为“{{ work.status }}”，需先确认定价（matched）后才能生成、确认文案并发布。</template>
    </el-alert>

    <template v-if="work && canUsePublishing">
      <section class="card">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">生成多版本文案</h2>
            <p class="card-subtitle">
              默认生成电商详情、社交媒体、展览介绍三种版本；重新生成会创建新草稿，不覆盖已编辑版本。
            </p>
          </div>
          <el-button
            type="primary"
            data-testid="generate-copy-button"
            :loading="sessionActive"
            @click="handleGenerateCopy"
          >
            生成文案（≥2 版）
          </el-button>
        </div>
        <el-form label-position="top" class="mt-12">
          <el-form-item label="额外要求（选填，≤1000 字，不覆盖系统安全约束）">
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
              连接状态：{{
                sessionState.transport === "websocket" && sessionState.connected
                  ? "WebSocket 已连接"
                  : "按 session_id 轮询补偿"
              }}
            </span>
            <el-button link size="small" @click="stopGeneration">停止监听</el-button>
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
          <el-button size="small" class="mt-8" @click="loadDrafts">重试加载草稿</el-button>
        </template>
      </el-alert>

      <section v-loading="draftsLoading" class="card mt-16">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">文案版本（共 {{ drafts.length }} 版）</h2>
            <p class="card-subtitle">选择任一版本可编辑标题与正文；外部平台仅提供一键复制，不声称已自动发布。</p>
          </div>
          <el-button size="small" @click="loadDrafts">刷新草稿</el-button>
        </div>

        <div v-if="drafts.length === 0" class="placeholder-box mt-16">
          <div>
            <strong>暂无文案草稿</strong>
            <p class="small">点击“生成文案”后，各版本文案会保存为独立草稿；也可等待智能体生成完成后刷新。</p>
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
              <div class="draft-title">{{ draft.title }}</div>
              <div class="small muted mt-8">
                {{ getDraftStatusLabel(draft.status) }} · 来源 {{ draft.source === "agent" ? "智能体" : "手动" }} ·
                {{ draft.word_count }} 字
              </div>
              <div class="small muted">更新于 {{ formatDateTime(draft.updated_at) }}</div>
            </button>
          </div>

          <div v-if="selectedDraft" class="edit-panel mt-16">
            <div class="flex-between">
              <h3 class="card-title" style="margin: 0">
                编辑：{{ getContentTypeLabel(selectedDraft.content_type) }}（草稿 #{{ selectedDraft.draft_id }}，v{{
                  selectedDraft.version
                }}）
              </h3>
              <span v-if="isDirty" class="small warning-text">有未保存修改</span>
            </div>
            <el-form label-position="top" class="mt-12">
              <el-form-item label="标题（1～200 字符）" required>
                <el-input v-model="editTitle" data-testid="draft-title-input" maxlength="200" show-word-limit />
              </el-form-item>
              <el-form-item label="正文（1～20000 字符）" required>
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
          </div>
        </template>
      </section>

      <section v-if="selectedDraft" class="card mt-16">
        <h2 class="card-title">确认与发布</h2>
        <p class="card-subtitle">
          确认发布时校验草稿版本（expected_draft_version）与内容哈希；旧确认失效或草稿已修改时需重新确认。
        </p>

        <el-radio-group v-model="platform" class="mt-12">
          <el-radio v-for="item in PLATFORM_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</el-radio>
        </el-radio-group>

        <el-alert
          v-if="platform === 'external_manual'"
          type="info"
          :closable="false"
          class="mt-12"
          title="外部平台发布：本平台只生成文案并记录 approved 发布记录，不改变作品发布状态，也不声称已在外部平台发布成功。"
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
            :title="`发布记录 #${publishResult.publish_record_id} · ${publishResult.platform === 'heritage_link' ? '遗脉平台' : '外部手工'} · 状态 ${publishResult.status}`"
          />
          <template v-if="publishResult.platform === 'external_manual'">
            <p class="small muted mt-8">以下为可复制的最终文案（不自动发布到外部平台）：</p>
            <div class="copy-box">
              <div>
                <strong>{{ publishResult.title }}</strong>
              </div>
              <pre class="copy-content">{{ publishResult.copy_text || publishResult.content }}</pre>
            </div>
            <el-button type="primary" plain class="mt-8" @click="handleCopyExternally">一键复制外部平台文案</el-button>
          </template>
          <template v-else>
            <p class="small muted mt-8">
              作品已发布到遗脉平台（published），买家端可见；发布链接：
              {{ publishResult.published_url || "由买家端公开列表查看" }}
            </p>
          </template>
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
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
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
  margin-top: 8px;
  overflow: hidden;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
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
</style>
