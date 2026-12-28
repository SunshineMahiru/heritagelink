<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { agentApi } from "../api/agent";
import { worksApi } from "../api/works";
import type { AnalysisResult, AnalysisSuggestion, AnalysisSuggestionReference, WorkDetail } from "../api/types";
import { ElMessage } from "element-plus";

import AiEvidencePanel from "../components/ai-evidence-panel.vue";
import GradCamViewer from "../components/gradcam-viewer.vue";
import KnowledgeDocDrawer from "../components/knowledge-doc-drawer.vue";
import VlRadarChart from "../components/vl-radar-chart.vue";
import { useTaskProgress } from "../composables/useTaskProgress";
import { extractVlDimensions, getSuggestionPriorityMeta, isVlDegraded } from "../utils/analysis";
import { toUserMessage } from "../utils/error";
import { formatDateTime, formatDuration, formatPercent } from "../utils/format";
import { getConfidenceMeta, getTaskPhaseLabel, getTaskStatusMeta, getWorkStatusMeta } from "../utils/status";
import {
  getCraftLabel,
  getSubTypeLabel,
  getStyleLabel,
  getSubTypeOptions,
  isSubTypeOfCraft,
  type CraftType,
} from "../utils/taxonomy";

const route = useRoute();
const router = useRouter();

const workId = computed(() => Number(route.params.workId));
const work = ref<WorkDetail | null>(null);
const result = ref<AnalysisResult | null>(null);
const workLoading = ref(false);
const resultLoading = ref(false);
const errorMessage = ref("");
const confirmedSubType = ref("");
const highlightedCitationKey = ref("");
let citationHighlightTimer: ReturnType<typeof setTimeout> | null = null;
let initializeSeq = 0;
let resultRequestSeq = 0;
let trackedTaskId: number | null = null;

function getRouteTaskId(): number | null {
  const raw = route.query.taskId;
  return typeof raw === "string" && /^\d+$/.test(raw) ? Number(raw) : null;
}

const {
  state: taskState,
  start: startTaskProgress,
  stop: stopTaskProgress,
} = useTaskProgress({
  onCompleted: () => {
    if (trackedTaskId === null || getRouteTaskId() !== trackedTaskId) {
      return;
    }
    void loadResult();
    void loadWork();
  },
  onFailed: (message) => {
    if (trackedTaskId === null || getRouteTaskId() !== trackedTaskId) {
      return;
    }
    errorMessage.value = message;
  },
});

const hasTaskQuery = computed(() => {
  const raw = route.query.taskId;
  return typeof raw === "string" && /^\d+$/.test(raw);
});

const taskActive = computed(
  () => hasTaskQuery.value && taskState.status !== "completed" && taskState.status !== "failed",
);

const worstConfidence = computed(() => {
  if (!result.value) {
    return null;
  }
  const values = [result.value.craft_confidence, result.value.sub_confidence].filter(
    (value): value is number => typeof value === "number" && !Number.isNaN(value),
  );
  return values.length > 0 ? Math.min(...values) : null;
});

const confidenceMeta = computed(() => getConfidenceMeta(worstConfidence.value));
const craftConfidenceMeta = computed(() => getConfidenceMeta(result.value?.craft_confidence ?? null));
const subConfidenceMeta = computed(() => getConfidenceMeta(result.value?.sub_confidence ?? null));

const confirmSubTypeOptions = computed(() => {
  const craft = (result.value?.craft_type_pred ?? "ceramic") as CraftType;
  return getSubTypeOptions(craft);
});

const originalImageUrl = computed(
  () => work.value?.images?.[0]?.original_url ?? work.value?.primary_image?.original_url ?? null,
);
const heatmapUrl = computed(() => result.value?.grad_cam_urls?.[0] ?? null);
const vlDegraded = computed(() => isVlDegraded(result.value?.vl_review));
const vlDimensions = computed(() => (vlDegraded.value ? null : extractVlDimensions(result.value?.vl_review)));

function craftLabel(code: string | null | undefined): string {
  return getCraftLabel(code);
}

function subTypeLabel(code: string | null | undefined): string {
  return getSubTypeLabel(code);
}

function styleLabel(code: string): string {
  return getStyleLabel(code);
}

async function loadWork() {
  if (!Number.isFinite(workId.value) || workId.value <= 0) {
    errorMessage.value = "作品编号不合法";
    return;
  }
  workLoading.value = true;
  try {
    work.value = await worksApi.getWork(workId.value);
  } catch (error) {
    errorMessage.value = toUserMessage(error);
  } finally {
    workLoading.value = false;
  }
}

async function loadResult() {
  const requestedWorkId = workId.value;
  if (!Number.isFinite(requestedWorkId) || requestedWorkId <= 0) {
    return;
  }
  const seq = ++resultRequestSeq;
  resultLoading.value = true;
  errorMessage.value = "";
  try {
    const loaded = await worksApi.getAnalysisResult(requestedWorkId);
    if (seq !== resultRequestSeq || requestedWorkId !== workId.value) {
      return;
    }
    if (!loaded || loaded.work_id !== requestedWorkId) {
      result.value = null;
      return;
    }
    result.value = loaded;
    confirmedSubType.value = loaded.sub_type_pred ?? "";
  } catch (error) {
    if (seq !== resultRequestSeq || requestedWorkId !== workId.value) {
      return;
    }
    result.value = null;
    errorMessage.value = toUserMessage(error);
  } finally {
    if (seq === resultRequestSeq) {
      resultLoading.value = false;
    }
  }
}

async function initialize() {
  const seq = ++initializeSeq;
  resultRequestSeq += 1;
  resultLoading.value = false;
  errorMessage.value = "";
  result.value = null;
  trackedTaskId = null;
  stopTaskProgress();
  await loadWork();
  if (seq !== initializeSeq) {
    return;
  }
  const taskId = getRouteTaskId();
  if (taskId !== null) {
    trackedTaskId = taskId;
    await startTaskProgress(taskId);
    return;
  }
  if (work.value && ["analyzed", "matched", "published", "archived"].includes(work.value.status)) {
    await loadResult();
  }
}

function handleConfirmCraft() {
  const craft = result.value?.craft_type_pred ?? "";
  if (!confirmedSubType.value || !isSubTypeOfCraft(craft, confirmedSubType.value)) {
    return;
  }
  // 人工确认提交功能尚未开放，此处仅记录页面选择，不伪造提交成功。
  ElMessage.info(`已记录所选子类：${subTypeLabel(confirmedSubType.value)}；人工确认提交功能尚未开放。`);
}

function goWorks() {
  void router.push({ name: "works" });
}

function goMarket() {
  void router.push({ name: "market-match", params: { workId: workId.value } });
}

function retryTask() {
  const taskId = getRouteTaskId();
  if (taskId !== null) {
    result.value = null;
    errorMessage.value = "";
    trackedTaskId = taskId;
    void loadWork();
    void startTaskProgress(taskId);
    return;
  }
  void initialize();
}

function scrollToEvidencePanel(): void {
  if (typeof document === "undefined") {
    return;
  }
  const target = document.getElementById("evidence-panel-anchor");
  if (target && typeof target.scrollIntoView === "function") {
    target.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function handleEvidenceCitationFocus(key: string): void {
  highlightedCitationKey.value = key;
  if (citationHighlightTimer !== null) {
    clearTimeout(citationHighlightTimer);
  }
  citationHighlightTimer = setTimeout(() => {
    highlightedCitationKey.value = "";
    citationHighlightTimer = null;
  }, 2200);
}

interface ModelVersionEntry {
  key: string;
  label: string;
  value: string;
}

const MODEL_VERSION_LABELS: Record<string, string> = {
  image: "图像分类模型",
  vl: "视觉评价模型（VL）",
  text: "文本生成模型",
};

const MODEL_VERSION_CANONICAL_KEYS = new Set(["image", "classifier", "vl", "text"]);

function formatModelVersionScalar(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

function formatModelVersionItem(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => formatModelVersionScalar(item))
      .filter((item) => item !== "")
      .join("、");
  }
  if (typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .map(([key, item]) => {
        const formatted = formatModelVersionScalar(item);
        return formatted ? `${key}：${formatted}` : "";
      })
      .filter((item) => item !== "")
      .join("；");
  }
  return "";
}

function formatModelVersionValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "—";
  }
  if (typeof value === "string") {
    return value.trim() ? value : "—";
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    const parts = value.map((item) => formatModelVersionItem(item)).filter((item) => item !== "");
    return parts.length > 0 ? parts.join("、") : "—";
  }
  if (typeof value === "object") {
    const parts = Object.entries(value as Record<string, unknown>)
      .map(([key, item]) => {
        const formatted = formatModelVersionItem(item);
        return formatted ? `${key}：${formatted}` : "";
      })
      .filter((item) => item !== "");
    return parts.length > 0 ? parts.join("；") : "—";
  }
  return "—";
}

function normalizeStandardModelVersionDisplay(value: string): string {
  const trimmed = value.trim();
  if (!trimmed || trimmed === "—" || trimmed === "未记录" || trimmed.toLowerCase() === "unknown") {
    return "未记录版本信息";
  }
  return trimmed;
}

function formatInferenceTime(value: number | null | undefined): string {
  return formatDuration(value);
}

const modelVersionEntries = computed<ModelVersionEntry[]>(() => {
  const raw = result.value?.model_version;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return [];
  }
  const entries: ModelVersionEntry[] = [];
  const imageKey = raw.image != null ? "image" : raw.classifier != null ? "classifier" : null;
  if (imageKey) {
    entries.push({
      key: imageKey,
      label: MODEL_VERSION_LABELS.image,
      value: normalizeStandardModelVersionDisplay(formatModelVersionValue(raw[imageKey])),
    });
  }
  if (raw.vl != null) {
    entries.push({
      key: "vl",
      label: MODEL_VERSION_LABELS.vl,
      value: normalizeStandardModelVersionDisplay(formatModelVersionValue(raw.vl)),
    });
  }
  if (raw.text != null) {
    entries.push({
      key: "text",
      label: MODEL_VERSION_LABELS.text,
      value: normalizeStandardModelVersionDisplay(formatModelVersionValue(raw.text)),
    });
  }
  for (const [key, value] of Object.entries(raw)) {
    if (MODEL_VERSION_CANONICAL_KEYS.has(key)) {
      continue;
    }
    entries.push({ key, label: key, value: formatModelVersionValue(value) });
  }
  return entries;
});

interface SessionTokenMetrics {
  totalTokens: number;
  totalLatency: number;
}

const tokenMetrics = ref<SessionTokenMetrics | null>(null);
const tokenMetricsLoading = ref(false);
let tokenMetricsSeq = 0;

async function loadSessionTokenMetrics(taskId: number | null): Promise<void> {
  const seq = ++tokenMetricsSeq;
  tokenMetrics.value = null;
  if (typeof taskId !== "number" || !Number.isInteger(taskId) || taskId <= 0) {
    tokenMetricsLoading.value = false;
    return;
  }
  tokenMetricsLoading.value = true;
  try {
    const task = await worksApi.getAnalysisTask(taskId);
    if (seq !== tokenMetricsSeq) {
      return;
    }
    const sessionId = task.session_id;
    if (typeof sessionId !== "number" || !Number.isInteger(sessionId) || sessionId <= 0) {
      tokenMetrics.value = null;
      return;
    }
    const session = await agentApi.getSession(sessionId);
    if (seq !== tokenMetricsSeq) {
      return;
    }
    const tokens = session.total_tokens;
    const latency = session.total_latency;
    if (
      typeof tokens !== "number" ||
      !Number.isFinite(tokens) ||
      typeof latency !== "number" ||
      !Number.isFinite(latency)
    ) {
      tokenMetrics.value = null;
      return;
    }
    tokenMetrics.value = { totalTokens: tokens, totalLatency: latency };
  } catch {
    if (seq === tokenMetricsSeq) {
      tokenMetrics.value = null;
    }
  } finally {
    if (seq === tokenMetricsSeq) {
      tokenMetricsLoading.value = false;
    }
  }
}

watch(
  () => result.value?.task_id ?? null,
  (taskId) => {
    void loadSessionTokenMetrics(taskId);
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  tokenMetricsSeq += 1;
  if (citationHighlightTimer !== null) {
    clearTimeout(citationHighlightTimer);
    citationHighlightTimer = null;
  }
});

function asReferenceObject(reference: AnalysisSuggestion["reference"]): AnalysisSuggestionReference | null {
  if (reference && typeof reference === "object" && !Array.isArray(reference)) {
    return reference;
  }
  return null;
}

function isStringReference(reference: AnalysisSuggestion["reference"]): boolean {
  return typeof reference === "string";
}

function referencePositiveInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value > 0 ? value : null;
}

function referenceDocId(reference: AnalysisSuggestion["reference"]): number | null {
  const object = asReferenceObject(reference);
  return object ? referencePositiveInt(object.doc_id) : null;
}

function referenceChunkId(reference: AnalysisSuggestion["reference"]): number | null {
  const object = asReferenceObject(reference);
  return object ? referencePositiveInt(object.chunk_id) : null;
}

function referenceOpenChunkId(reference: AnalysisSuggestion["reference"]): number | null {
  return referenceChunkId(reference) ?? referenceDocId(reference);
}

function referenceTitle(reference: AnalysisSuggestion["reference"]): string {
  if (typeof reference === "string" && reference.trim()) {
    return reference.trim();
  }
  const object = asReferenceObject(reference);
  if (!object) {
    return "";
  }
  if (typeof object.title === "string" && object.title.trim()) {
    return object.title.trim();
  }
  const docId = referenceDocId(object);
  if (docId !== null) {
    return `知识条目 #${docId}`;
  }
  const chunkId = referenceChunkId(object);
  if (chunkId !== null) {
    return `知识分块 #${chunkId}`;
  }
  return "";
}

function referenceSource(reference: AnalysisSuggestion["reference"]): string {
  const object = asReferenceObject(reference);
  return object && typeof object.source === "string" ? object.source.trim() : "";
}

function hasReferenceContent(reference: AnalysisSuggestion["reference"]): boolean {
  if (typeof reference === "string") {
    return reference.trim().length > 0;
  }
  const object = asReferenceObject(reference);
  if (!object) {
    return false;
  }
  return Boolean(
    (typeof object.title === "string" && object.title.trim()) ||
    (typeof object.source === "string" && object.source.trim()) ||
    referenceDocId(object) !== null ||
    referenceChunkId(object) !== null,
  );
}

function citationAnchorKey(reference: AnalysisSuggestion["reference"]): string {
  const chunkId = referenceChunkId(reference);
  if (chunkId !== null) {
    return `chunk-${chunkId}`;
  }
  const docId = referenceDocId(reference);
  if (docId !== null) {
    return `doc-${docId}`;
  }
  const title = referenceTitle(reference);
  return title ? `title-${title}` : "";
}

const referenceOverview = computed(() => {
  const items = result.value?.suggestions ?? [];
  const valid = items.filter((item) => hasReferenceContent(item.reference));
  const titleSet = new Set<string>();
  const sourceSet = new Set<string>();
  for (const item of valid) {
    const title = referenceTitle(item.reference);
    const source = referenceSource(item.reference);
    if (title) {
      titleSet.add(title);
    }
    if (source) {
      sourceSet.add(source);
    }
  }
  return { count: valid.length, titles: [...titleSet], sources: [...sourceSet] };
});

const docDrawerVisible = ref(false);
const drawerChunkId = ref<number | null>(null);

function openDoc(chunkId: number): void {
  if (!Number.isInteger(chunkId) || chunkId <= 0) {
    return;
  }
  drawerChunkId.value = chunkId;
  docDrawerVisible.value = true;
}

function openReferenceDoc(reference: AnalysisSuggestion["reference"]): void {
  const chunkId = referenceOpenChunkId(reference);
  if (chunkId !== null) {
    openDoc(chunkId);
  }
}

watch(
  () => [route.params.workId, route.query.taskId] as const,
  () => {
    if (route.name === "analysis-report") {
      void initialize();
    }
  },
);

onMounted(() => {
  void initialize();
});
</script>

<template>
  <div class="page-container" data-testid="analysis-report-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">分析报告</h1>
        <p v-if="work" class="page-desc">
          {{ work.title }} · 当前状态：
          <el-tag :type="getWorkStatusMeta(work.status).tagType" size="small">
            {{ getWorkStatusMeta(work.status).label }}
          </el-tag>
        </p>
      </div>
      <div class="flex-row">
        <a
          v-if="result"
          href="#evidence-panel-anchor"
          class="evidence-jump-link"
          data-testid="evidence-jump-link"
          @click.prevent="scrollToEvidencePanel"
        >
          三证依据
        </a>
        <el-button
          v-if="result && work && ['analyzed', 'matched', 'published', 'archived'].includes(work.status)"
          type="primary"
          @click="goMarket"
        >
          市场匹配与定价
        </el-button>
        <el-button @click="goWorks">返回作品管理</el-button>
      </div>
    </div>

    <el-alert v-if="errorMessage" type="error" :closable="false" class="mb-16" :title="errorMessage">
      <template #default>
        <el-button size="small" class="mt-8" @click="retryTask">
          {{ hasTaskQuery ? "重试跟踪进度" : "重新加载报告" }}
        </el-button>
      </template>
    </el-alert>

    <section v-if="taskActive" class="card">
      <div class="flex-between mb-12">
        <h2 class="card-title" style="margin: 0">分析任务进度</h2>
        <div class="flex-row">
          <el-tag :type="getTaskStatusMeta(taskState.status || 'queued').tagType" size="small">
            {{ getTaskStatusMeta(taskState.status || "queued").label }}
          </el-tag>
          <span class="small muted">{{ getTaskPhaseLabel(taskState.phase) }}</span>
        </div>
      </div>

      <div class="progress-bar-track">
        <div class="progress-bar-fill" :style="{ width: `${Math.round((taskState.progress || 0) * 100)}%` }" />
      </div>
      <div class="flex-between mt-8 small muted">
        <span>{{ taskState.currentStep || "任务已提交，等待处理" }}</span>
        <span>{{ formatPercent(taskState.progress, 0) }}</span>
      </div>

      <el-alert
        v-if="taskState.degradedReason"
        type="warning"
        :closable="false"
        class="mt-16"
        :title="taskState.degradedReason"
      />
      <p class="small muted mt-8">
        进度更新方式：
        {{ taskState.transport === "websocket" && taskState.connected ? "实时通知" : "定时同步" }}
      </p>

      <div class="stream-box mt-16">
        <span class="small muted">分析过程记录：</span>
        <p class="stream-text">{{ taskState.streamText || "等待分析结果…" }}</p>
      </div>
    </section>

    <template v-if="result">
      <AiEvidencePanel
        :result="result"
        :work="work"
        :original-image-url="originalImageUrl"
        :heatmap-url="heatmapUrl"
        :degraded-reasons="taskState.degradedReason ? [taskState.degradedReason] : []"
        :vl-degraded="vlDegraded"
        @focus-citation="handleEvidenceCitationFocus"
      />

      <section class="card">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">图像分类模型识别</h2>
            <p class="card-subtitle">
              来源：视觉分类模型预测结果 · 分析完成时间：{{ formatDateTime(result.created_at) }}
            </p>
          </div>
          <el-tag :type="confidenceMeta.tagType">{{ confidenceMeta.label }}</el-tag>
        </div>

        <el-alert
          type="warning"
          :closable="false"
          class="mt-12"
          :title="`${confidenceMeta.label}：${confidenceMeta.message}`"
        >
          <template v-if="confidenceMeta.tier === 'confirm'" #default>
            <div class="flex-row mt-8">
              <el-select v-model="confirmedSubType" style="width: 180px" placeholder="选择确认的子类" disabled>
                <el-option
                  v-for="item in confirmSubTypeOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
              <el-button size="small" disabled type="primary" plain @click="handleConfirmCraft">
                人工确认暂未开放
              </el-button>
              <span class="small muted">当前识别置信度偏低，人工确认提交功能将在后续版本开放。</span>
            </div>
          </template>
        </el-alert>

        <div class="grid-2 mt-16">
          <div class="inset-box">
            <div class="metric-label">工艺大类</div>
            <div class="metric-value">{{ craftLabel(result.craft_type_pred) }}</div>
            <div class="small muted">
              置信度 {{ formatPercent(result.craft_confidence, 1) }} ·
              {{ craftConfidenceMeta.label }}
            </div>
          </div>
          <div class="inset-box">
            <div class="metric-label">子类</div>
            <div class="metric-value">{{ subTypeLabel(result.sub_type_pred) }}</div>
            <div class="small muted">
              置信度 {{ formatPercent(result.sub_confidence, 1) }} ·
              {{ subConfidenceMeta.label }}
            </div>
          </div>
        </div>

        <div class="grid-2 mt-16">
          <div>
            <div class="metric-label">风格标签</div>
            <p class="small muted source-note">来源：风格分类模型概率输出（仅列模型识别显著风格）</p>
            <div class="bar-list mt-8">
              <div v-for="tag in result.style_tags" :key="tag.code" class="bar-item">
                <span>{{ styleLabel(tag.code) }}</span>
                <span class="bar-track">
                  <span class="bar-fill" :style="{ width: `${Math.round(tag.confidence * 100)}%` }" />
                </span>
                <span class="muted tabular-nums">{{ tag.confidence.toFixed(2) }}</span>
              </div>
              <span v-if="!result.style_tags?.length" class="muted small">本次模型未识别出显著风格标签</span>
            </div>
          </div>
          <div>
            <h3 class="analysis-subheading">模型算法评分</h3>
            <div class="flex-row score-row">
              <div class="inset-box score-box">
                <div class="metric-label">工艺复杂度评分（0–100）</div>
                <div class="metric-value tabular-nums">{{ result.complexity_score ?? "—" }}</div>
                <p class="small muted source-note">来源：视觉分类模型的复杂度预测输出</p>
              </div>
              <div class="inset-box score-box">
                <div class="metric-label">综合质量评分（0–100）</div>
                <div class="metric-value tabular-nums">{{ result.quality_score ?? "—" }}</div>
                <p class="small muted source-note">
                  来源：视觉语言模型（VL）评审成功时采用其质量评分，未调用或降级时采用分类模型的质量输出。
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="card ai-trust-panel mt-16" data-testid="ai-trust-panel">
        <h2 class="card-title">AI 模型与可信信息</h2>
        <h3 class="trust-subheading">模型版本</h3>
        <div v-if="modelVersionEntries.length" class="trust-model-grid">
          <div
            v-for="entry in modelVersionEntries.filter((item) =>
              ['image', 'classifier', 'vl', 'text'].includes(item.key),
            )"
            :key="entry.key"
            class="inset-box"
          >
            <div class="metric-label">{{ entry.label }}</div>
            <div class="trust-value">{{ entry.value }}</div>
          </div>
        </div>
        <div
          v-if="modelVersionEntries.some((entry) => !['image', 'classifier', 'vl', 'text'].includes(entry.key))"
          class="trust-extra"
        >
          <div class="metric-label trust-extra-title">扩展版本信息</div>
          <dl class="trust-extra-list">
            <div
              v-for="entry in modelVersionEntries.filter(
                (item) => !['image', 'classifier', 'vl', 'text'].includes(item.key),
              )"
              :key="`extra-${entry.key}`"
              class="trust-extra-item"
            >
              <dt class="mono-id">{{ entry.label }}</dt>
              <dd class="trust-value">{{ entry.value }}</dd>
            </div>
          </dl>
        </div>
        <p v-if="!modelVersionEntries.length" class="small trust-note">暂未获取到模型版本信息</p>

        <h3 class="trust-subheading">推理与评价状态</h3>
        <div class="grid-3">
          <div class="inset-box">
            <div class="metric-label">推理耗时</div>
            <div class="metric-value">
              <span class="tabular-nums">{{ formatInferenceTime(result.inference_time) }}</span>
            </div>
          </div>
          <div class="inset-box">
            <div class="metric-label">报告完成时间</div>
            <div class="trust-value">
              <span class="tabular-nums">{{ formatDateTime(result.created_at) }}</span>
            </div>
          </div>
          <div class="inset-box">
            <div class="metric-label">VL 视觉评价状态</div>
            <div class="trust-value">
              <el-tag :type="vlDegraded ? 'warning' : 'success'" size="small">
                {{ vlDegraded ? "VL 评价已降级" : "VL 评价正常" }}
              </el-tag>
            </div>
          </div>
        </div>
        <p class="trust-note mt-12">
          {{
            vlDegraded
              ? "视觉评价（VL）当前为降级结果，页面仅呈现实际返回的信息，不推断具体降级原因。"
              : "视觉评价（VL）未降级，五维评价均来自当前模型实际返回结果。"
          }}
        </p>

        <h3 class="trust-subheading">知识引用概览</h3>
        <div v-if="referenceOverview.count > 0" class="trust-ref-overview">
          <p class="trust-note">
            本次改进建议共附带 <strong class="tabular-nums">{{ referenceOverview.count }}</strong> 条可核对引用。
          </p>
          <ul v-if="referenceOverview.titles.length || referenceOverview.sources.length" class="trust-ref-list">
            <li
              v-for="(item, index) in result.suggestions.filter((entry) => hasReferenceContent(entry.reference))"
              :key="`trust-ref-${index}`"
              class="trust-ref-row"
            >
              <span class="trust-ref-title">{{ referenceTitle(item.reference) }}</span>
              <span v-if="referenceSource(item.reference)" class="trust-ref-source">{{
                referenceSource(item.reference)
              }}</span>
            </li>
          </ul>
        </div>
        <p v-else class="trust-note">本次建议未附带可核对的引用来源</p>

        <h3 class="trust-subheading">会话统计</h3>
        <div data-testid="session-token-metrics">
          <div v-if="tokenMetricsLoading" class="trust-note">正在获取会话统计…</div>
          <div v-else-if="tokenMetrics" class="trust-token-grid">
            <div class="inset-box">
              <div class="metric-label">累计 Tokens</div>
              <div class="trust-value">
                <span class="tabular-nums">{{ tokenMetrics.totalTokens }}</span>
              </div>
            </div>
            <div class="inset-box">
              <div class="metric-label">累计耗时</div>
              <div class="trust-value">
                <span class="tabular-nums">{{ formatDuration(tokenMetrics.totalLatency) }}</span>
              </div>
            </div>
          </div>
          <p v-else class="trust-note">未获取到会话统计</p>
        </div>
      </section>

      <div id="report-media-anchor" class="grid-2 mt-16 analysis-media-grid">
        <section class="card media-panel-card">
          <h2 class="card-title">主图与 Grad-CAM</h2>
          <p class="card-subtitle gradcam-source-note">
            来源：分类模型最后一层卷积特征的类激活热力图（Grad-CAM），用于展示模型关注的图像区域
          </p>
          <GradCamViewer
            :original-url="originalImageUrl"
            :heatmap-url="heatmapUrl"
            :image-alt="work?.title ?? '作品主图'"
          />
        </section>
        <section class="card media-panel-card">
          <div class="flex-between">
            <div>
              <h2 class="card-title" style="margin: 0">视觉语言模型（VL）五维工艺评审</h2>
              <p class="card-subtitle vl-card-subtitle">来源：视觉语言模型（VL）五维评审（1–5 分）</p>
            </div>
            <el-tag v-if="vlDegraded" type="warning" size="small">VL 评价已降级</el-tag>
          </div>
          <div class="vl-review-layout" :class="{ 'is-degraded': vlDegraded }">
            <div class="vl-radar-wrap">
              <VlRadarChart :review="result.vl_review" :is-degraded="vlDegraded" />
            </div>
            <div
              v-if="!vlDegraded && vlDimensions && vlDimensions.length === 5"
              class="vl-dimension-detail"
              data-testid="vl-dimension-details"
            >
              <h3 class="analysis-subheading vl-detail-title">五维得分与评语</h3>
              <ul class="vl-detail-list">
                <li v-for="dim in vlDimensions" :key="dim.key" class="vl-detail-item">
                  <div class="vl-detail-head">
                    <strong>{{ dim.label }}</strong>
                    <span class="vl-detail-score tabular-nums">{{ dim.score }} / 5</span>
                  </div>
                  <p class="vl-detail-reason">{{ dim.reason.trim() ? dim.reason : "本次未返回该维文字评语" }}</p>
                </li>
              </ul>
            </div>
          </div>
        </section>
      </div>

      <section class="card mt-16">
        <h2 class="card-title">LLM 文本生成与文献参考建议</h2>
        <p class="card-subtitle suggestion-source-note">来源：大语言模型（LLM）结合知识库文献检索生成的改进建议</p>
        <div v-if="result.suggestions?.length" class="suggestion-list">
          <article
            v-for="(item, index) in result.suggestions"
            :key="index"
            class="suggestion-item"
            :class="{
              'is-evidence-highlighted':
                highlightedCitationKey && highlightedCitationKey === citationAnchorKey(item.reference),
            }"
            :data-citation-key="citationAnchorKey(item.reference) || undefined"
          >
            <div class="flex-between">
              <strong>{{ item.title || "改进建议" }}</strong>
              <el-tag :type="getSuggestionPriorityMeta(item.priority).tagType" size="small">
                {{ getSuggestionPriorityMeta(item.priority).label }}
              </el-tag>
            </div>
            <p class="mt-8">{{ item.detail || "—" }}</p>
            <div class="suggestion-reference">
              <template v-if="isStringReference(item.reference)">
                <p class="reference-line">
                  <span class="reference-label">参考来源</span>
                  <span>{{ item.reference }}</span>
                </p>
              </template>
              <template v-else-if="asReferenceObject(item.reference)">
                <div class="reference-card">
                  <div class="reference-head">
                    <div class="reference-heading-row">
                      <span class="reference-label">参考来源</span>
                      <strong class="reference-title">{{ referenceTitle(item.reference) }}</strong>
                    </div>
                    <span v-if="referenceSource(item.reference)" class="reference-source">
                      {{ referenceSource(item.reference) }}
                    </span>
                  </div>
                  <div class="reference-ids">
                    <span v-if="referenceDocId(item.reference) !== null" class="mono-id">
                      知识条目编号：{{ referenceDocId(item.reference) }}
                    </span>
                    <span v-if="referenceChunkId(item.reference) !== null" class="mono-id">
                      分块编号：{{ referenceChunkId(item.reference) }}
                    </span>
                  </div>
                  <el-button
                    v-if="referenceOpenChunkId(item.reference) !== null"
                    link
                    type="primary"
                    size="small"
                    class="reference-open-btn"
                    @click="openReferenceDoc(item.reference)"
                  >
                    查看原文片段
                  </el-button>
                </div>
              </template>
              <p v-else class="reference-empty">未附带引用来源</p>
            </div>
          </article>
        </div>
        <div v-else class="placeholder-box">
          <span>本轮暂未生成改进建议。</span>
        </div>
      </section>
    </template>

    <section v-else-if="!taskActive && !resultLoading && !errorMessage && work" class="card mt-16">
      <div class="placeholder-box">
        <div>
          <strong>{{ work.status === "analyzing" ? "分析任务进行中" : "暂无分析结果" }}</strong>
          <p class="small">
            {{
              work.status === "analyzing"
                ? "当前作品正在分析中，本页尚未关联具体任务编号；可刷新状态查看是否已完成，或返回作品管理从作品卡片重新发起识别。"
                : `作品当前状态为“${getWorkStatusMeta(work.status).label}”，完成工艺分析后可在此查看报告。`
            }}
          </p>
          <div v-if="work.status === 'analyzing'" class="flex-row empty-state-actions">
            <el-button size="small" type="primary" @click="retryTask">刷新状态</el-button>
            <router-link :to="{ name: 'works' }" class="empty-state-link">返回作品管理</router-link>
          </div>
        </div>
      </div>
    </section>

    <KnowledgeDocDrawer
      :model-value="docDrawerVisible"
      :chunk-id="drawerChunkId"
      @update:model-value="docDrawerVisible = $event"
    />
  </div>
</template>

<style scoped>
.stream-box {
  min-height: 80px;
  padding: 12px 14px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.stream-text {
  margin: 6px 0 0;
  white-space: pre-wrap;
}

.source-note {
  margin: 4px 0 0;
  line-height: 1.55;
}

.analysis-subheading {
  margin: 0 0 8px;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
}

.score-row {
  align-items: stretch;
}

.score-box {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
}

.gradcam-source-note {
  margin: -4px 0 12px;
  line-height: 1.6;
}

.vl-card-subtitle {
  margin-top: 4px;
}

.analysis-media-grid {
  align-items: stretch;
}

.analysis-media-grid > .media-panel-card {
  display: flex;
  height: 100%;
  flex-direction: column;
}

.analysis-media-grid > .media-panel-card + .media-panel-card {
  margin-top: 0 !important;
}

.vl-review-layout {
  display: grid;
  flex: 1;
  grid-template-columns: minmax(210px, 250px) minmax(0, 1fr);
  align-items: center;
  gap: 18px;
  min-height: 0;
  margin-top: 12px;
}

.vl-review-layout.is-degraded {
  grid-template-columns: 1fr;
  align-items: start;
}

.vl-radar-wrap {
  min-width: 0;
}

.vl-radar-wrap :deep(.vl-radar .dimension-list) {
  display: none;
}

.vl-dimension-detail {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  justify-content: center;
}

.vl-detail-title {
  margin-bottom: 4px;
}

.vl-detail-list {
  max-height: 320px;
  margin: 0;
  padding: 0 4px 0 0;
  overflow-y: auto;
  list-style: none;
}

.vl-detail-item {
  padding: 8px 0;
  border-top: 1px solid var(--hl-border);
}

.vl-detail-item:first-child {
  padding-top: 2px;
  border-top: 0;
}

.vl-detail-item:last-child {
  padding-bottom: 0;
}

.vl-detail-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.vl-detail-head strong {
  color: var(--hl-text);
  font-size: 13px;
  font-weight: 600;
}

.vl-detail-score {
  color: var(--hl-primary);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
}

.vl-detail-reason {
  margin: 3px 0 0;
  color: var(--hl-text-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.suggestion-source-note {
  margin: -4px 0 12px;
}

.empty-state-actions {
  justify-content: center;
  margin-top: 12px;
}

.empty-state-link {
  color: var(--hl-primary);
  font-size: 12.5px;
  font-weight: 600;
}

.suggestion-list {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.suggestion-item {
  padding: 14px 0;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--hl-border);
  border-radius: 0;
  scroll-margin-top: 96px;
  transition:
    background-color 220ms ease,
    box-shadow 220ms ease;
}

.suggestion-item.is-evidence-highlighted {
  background: var(--hl-primary-soft);
  box-shadow: inset 3px 0 0 var(--hl-vermilion);
  border-radius: 6px;
}

.analysis-media-grid {
  scroll-margin-top: 96px;
}

.suggestion-item:first-child {
  padding-top: 0;
  border-top: 0;
}

.suggestion-item:last-child {
  padding-bottom: 0;
}

.suggestion-item p {
  margin: 0;
}

.ai-trust-panel {
  background: var(--hl-card-bg);
  border-color: var(--hl-border);
  box-shadow: 0 2px 8px rgba(32, 38, 34, 0.03);
}

.ai-trust-panel .card-title {
  color: var(--hl-text);
  font-family: var(--font-serif);
  letter-spacing: 0.04em;
}

.ai-trust-panel .metric-label {
  color: var(--hl-muted-strong);
}

.ai-trust-panel .trust-subheading {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 16px 0 8px;
  color: var(--hl-primary);
  font-family: var(--font-serif);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  text-wrap: balance;
}

.ai-trust-panel .trust-subheading::before {
  content: "";
  width: 14px;
  height: 1.5px;
  flex: 0 0 auto;
  background: var(--hl-vermilion);
}

.ai-trust-panel .trust-subheading:first-of-type {
  margin-top: 4px;
}

.ai-trust-panel .trust-model-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.ai-trust-panel .trust-extra {
  margin-top: 12px;
}

.ai-trust-panel .trust-extra-title {
  margin-bottom: 6px;
}

.ai-trust-panel .trust-extra-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  margin: 0;
}

.ai-trust-panel .trust-extra-item {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-left: 2px solid var(--hl-border);
}

.ai-trust-panel .trust-extra-item dd {
  margin: 0;
}

.ai-trust-panel .trust-value {
  color: var(--hl-text);
  font-size: 14px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.ai-trust-panel .trust-note {
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
  line-height: 1.6;
}

.ai-trust-panel .inset-box {
  background: var(--hl-paper-soft);
  border-color: var(--hl-border);
}

.ai-trust-panel .trust-ref-overview {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ai-trust-panel .trust-ref-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.ai-trust-panel .trust-ref-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 0 7px 10px;
  border-left: 2px solid var(--hl-border);
}

.ai-trust-panel .trust-ref-row + .trust-ref-row {
  margin-top: 4px;
}

.ai-trust-panel .trust-ref-title {
  color: var(--hl-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.ai-trust-panel .trust-ref-source {
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.5;
}

.ai-trust-panel .trust-token-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.suggestion-reference {
  margin-top: 10px;
}

.reference-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  margin: 0;
  color: var(--hl-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
}

.reference-label {
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.reference-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px 0 4px 12px;
  background: transparent;
  border: 0;
  border-left: 2px solid var(--hl-line-strong);
  border-radius: 0;
}

.reference-head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.reference-heading-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 8px;
}

.reference-title {
  color: var(--hl-text);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
}

.reference-source {
  color: var(--hl-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.reference-ids {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.reference-open-btn {
  align-self: flex-start;
  height: auto;
  padding: 0;
  font-size: 12px;
  font-weight: 600;
}

.reference-empty {
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
}

.evidence-jump-link {
  display: inline-flex;
  height: 32px;
  align-items: center;
  padding: 0 12px;
  color: var(--hl-primary);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-size: 12.5px;
  font-weight: 600;
  text-decoration: none;
  transition:
    background-color 160ms ease,
    border-color 160ms ease;
}

.evidence-jump-link:hover,
.evidence-jump-link:focus-visible {
  background: var(--hl-primary-soft);
  border-color: var(--hl-primary);
  outline: none;
}
</style>
