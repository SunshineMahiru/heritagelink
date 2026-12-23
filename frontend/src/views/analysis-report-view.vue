<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { worksApi } from "../api/works";
import type { AnalysisResult, WorkDetail } from "../api/types";
import { ElMessage } from "element-plus";

import GradCamViewer from "../components/gradcam-viewer.vue";
import VlRadarChart from "../components/vl-radar-chart.vue";
import { useTaskProgress } from "../composables/useTaskProgress";
import { getSuggestionPriorityMeta, isVlDegraded } from "../utils/analysis";
import { toUserMessage } from "../utils/error";
import { formatDateTime, formatPercent } from "../utils/format";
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

const {
  state: taskState,
  start: startTaskProgress,
  pollOnce,
} = useTaskProgress({
  onCompleted: () => {
    void loadResult();
    void loadWork();
  },
  onFailed: (message) => {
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
    errorMessage.value = "作品 ID 不合法";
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
  if (!Number.isFinite(workId.value) || workId.value <= 0) {
    return;
  }
  resultLoading.value = true;
  errorMessage.value = "";
  try {
    result.value = await worksApi.getAnalysisResult(workId.value);
    if (result.value?.sub_type_pred) {
      confirmedSubType.value = result.value.sub_type_pred;
    }
  } catch (error) {
    result.value = null;
    errorMessage.value = toUserMessage(error);
  } finally {
    resultLoading.value = false;
  }
}

async function initialize() {
  errorMessage.value = "";
  await loadWork();
  const rawTaskId = route.query.taskId;
  if (typeof rawTaskId === "string" && /^\d+$/.test(rawTaskId)) {
    await startTaskProgress(Number(rawTaskId));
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
  // 人工确认接口（接口规范 4.8）将在 P3-28/P3-29 联调阶段接入，此处仅记录页面选择，不伪造提交成功。
  ElMessage.info(`已选择子类：${subTypeLabel(confirmedSubType.value)}；确认提交将在联调阶段接入`);
}

function goWorks() {
  void router.push({ name: "works" });
}

function goMarket() {
  void router.push({ name: "market-match", params: { workId: workId.value } });
}

function retryTask() {
  void pollOnce();
}

watch(
  () => route.query.taskId,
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
        <el-button v-if="hasTaskQuery" size="small" class="mt-8" @click="retryTask">重新查询任务进度</el-button>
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
        <span>{{ taskState.currentStep || "任务已提交，等待执行" }}</span>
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
        连接状态：
        {{ taskState.transport === "websocket" && taskState.connected ? "WebSocket 已连接" : "按 task_id 轮询补偿" }}
      </p>

      <div class="stream-box mt-16">
        <span class="small muted">流式输出片段：</span>
        <p class="stream-text">{{ taskState.streamText || "等待模型输出…" }}</p>
      </div>
    </section>

    <template v-if="result">
      <section class="card">
        <div class="flex-between">
          <div>
            <h2 class="card-title" style="margin: 0">分类与风格预测</h2>
            <p class="card-subtitle">
              分析完成时间：{{ formatDateTime(result.created_at) }} · 推理耗时 {{ result.inference_time }}s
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
              <el-select v-model="confirmedSubType" style="width: 180px" placeholder="选择确认的子类">
                <el-option
                  v-for="item in confirmSubTypeOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
              <el-button type="primary" size="small" @click="handleConfirmCraft">确认子类</el-button>
              <span class="small muted">人工确认接口将在联调阶段接入，本页不伪造提交结果。</span>
            </div>
          </template>
        </el-alert>

        <div class="grid-2 mt-16">
          <div class="inset-box">
            <div class="metric-label">工艺类型（craft_confidence）</div>
            <div class="metric-value">{{ craftLabel(result.craft_type_pred) }}</div>
            <div class="small muted">
              置信度 {{ formatPercent(result.craft_confidence, 1) }} ·
              {{ craftConfidenceMeta.label }}
            </div>
          </div>
          <div class="inset-box">
            <div class="metric-label">子类（sub_confidence）</div>
            <div class="metric-value">{{ subTypeLabel(result.sub_type_pred) }}</div>
            <div class="small muted">
              置信度 {{ formatPercent(result.sub_confidence, 1) }} ·
              {{ subConfidenceMeta.label }}
            </div>
          </div>
        </div>

        <div class="grid-2 mt-16">
          <div>
            <div class="small muted mb-12">风格标签（多标签预测）</div>
            <div class="bar-list">
              <div v-for="tag in result.style_tags" :key="tag.code" class="bar-item">
                <span>{{ styleLabel(tag.code) }}</span>
                <span class="bar-track">
                  <span class="bar-fill" :style="{ width: `${Math.round(tag.confidence * 100)}%` }" />
                </span>
                <span class="muted">{{ tag.confidence.toFixed(2) }}</span>
              </div>
              <span v-if="!result.style_tags?.length" class="muted small">暂无风格标签预测</span>
            </div>
          </div>
          <div class="flex-row">
            <div class="inset-box" style="flex: 1">
              <div class="metric-label">复杂度评分（0–100）</div>
              <div class="metric-value">{{ result.complexity_score ?? "—" }}</div>
            </div>
            <div class="inset-box" style="flex: 1">
              <div class="metric-label">质量评分（0–100）</div>
              <div class="metric-value">{{ result.quality_score ?? "—" }}</div>
            </div>
          </div>
        </div>
      </section>

      <div class="grid-2 mt-16">
        <section class="card">
          <h2 class="card-title">主图与 Grad-CAM</h2>
          <GradCamViewer
            :original-url="originalImageUrl"
            :heatmap-url="heatmapUrl"
            :image-alt="work?.title ?? '作品主图'"
          />
        </section>
        <section class="card">
          <div class="flex-between">
            <h2 class="card-title" style="margin: 0">VL 五维工艺评价</h2>
            <el-tag v-if="vlDegraded" type="warning" size="small">VL 评价已降级</el-tag>
          </div>
          <VlRadarChart :review="result.vl_review" :is-degraded="vlDegraded" />
        </section>
      </div>

      <section class="card mt-16">
        <h2 class="card-title">改进建议</h2>
        <div v-if="result.suggestions?.length" class="suggestion-list">
          <article v-for="(item, index) in result.suggestions" :key="index" class="suggestion-item">
            <div class="flex-between">
              <strong>{{ item.title || "改进建议" }}</strong>
              <el-tag :type="getSuggestionPriorityMeta(item.priority).tagType" size="small">
                {{ getSuggestionPriorityMeta(item.priority).label }}
              </el-tag>
            </div>
            <p class="mt-8">{{ item.detail || "—" }}</p>
            <p v-if="item.reference" class="small muted">参考来源：{{ item.reference }}</p>
          </article>
        </div>
        <div v-else class="placeholder-box">
          <span>暂无改进建议（知识检索无结果时不生成带虚假引用的建议）</span>
        </div>
      </section>

      <section class="card mt-16">
        <h2 class="card-title">模型与版本信息</h2>
        <div class="grid-3 small">
          <div class="inset-box">
            <div class="metric-label">模型版本</div>
            <div>{{ JSON.stringify(result.model_version) }}</div>
          </div>
          <div class="inset-box">
            <div class="metric-label">推理耗时（秒）</div>
            <div>{{ result.inference_time }}</div>
          </div>
          <div class="inset-box">
            <div class="metric-label">知识检索</div>
            <div>引用见各条改进建议的参考来源；检索降级时界面将标注来源类型。</div>
          </div>
        </div>
      </section>
    </template>

    <section v-else-if="!taskActive && !resultLoading && !errorMessage && work" class="card mt-16">
      <div class="placeholder-box">
        <div>
          <strong>暂无分析结果</strong>
          <p class="small">作品当前状态为“{{ getWorkStatusMeta(work.status).label }}”，提交分析后可在此查看报告。</p>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.stream-box {
  min-height: 80px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.stream-text {
  margin: 6px 0 0;
  white-space: pre-wrap;
}

.suggestion-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.suggestion-item {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.suggestion-item p {
  margin: 0;
}
</style>
