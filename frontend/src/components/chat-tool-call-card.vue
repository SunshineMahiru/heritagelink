<script setup lang="ts">
import { computed } from "vue";
import { ElButton, ElTag } from "element-plus";

import type { AgentToolCall } from "../api/types";
import { useAuthStore } from "../stores/auth";
import {
  canOpenWorkReport,
  extractWorkDetail,
  extractWorkListItems,
  extractWorkListTotal,
  getChatToolLabel,
  getWorkStatusLabel,
  isSearchDegraded,
  parseSearchKnowledgeOutput,
} from "../utils/chat";
import { formatDuration } from "../utils/format";
import { getWorkStatusMeta } from "../utils/status";
import { getCraftLabel, getSubTypeLabel } from "../utils/taxonomy";
import AppIcon, { type AppIconName } from "./app-icon.vue";

const props = defineProps<{
  toolCall: AgentToolCall;
}>();

const emit = defineEmits<{
  (e: "show-doc", chunkId: number): void;
  (e: "ask-citation", payload: { title: string; chunkId: number | null }): void;
}>();

const auth = useAuthStore();
const role = computed(() => auth.user?.role ?? null);
const toolLabel = computed(() => getChatToolLabel(props.toolCall.tool_name));
const isSuccess = computed(() => props.toolCall.status === "success");

const statusMeta = computed<{ label: string; tagType: "success" | "danger" | "warning" | "info" }>(() => {
  if (props.toolCall.status === "success") {
    return { label: "已完成", tagType: "success" };
  }
  if (props.toolCall.status === "timeout") {
    return { label: "超时", tagType: "warning" };
  }
  if (props.toolCall.status === "error") {
    return { label: "失败", tagType: "danger" };
  }
  return { label: props.toolCall.status || "未知", tagType: "info" };
});

const toolIcon = computed<AppIconName>(() => {
  if (props.toolCall.tool_name === "search_knowledge") {
    return "search";
  }
  if (props.toolCall.tool_name === "list_inheritor_works") {
    return "layers";
  }
  if (props.toolCall.tool_name === "get_work_detail") {
    return "file";
  }
  return "sliders";
});

const latency = computed(() => {
  const value = props.toolCall.latency;
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
});

const searchSummary = computed(() =>
  props.toolCall.tool_name === "search_knowledge" && isSuccess.value
    ? parseSearchKnowledgeOutput(props.toolCall)
    : null,
);
const searchDegraded = computed(() => isSearchDegraded(searchSummary.value));
const workList = computed(() =>
  props.toolCall.tool_name === "list_inheritor_works" && isSuccess.value
    ? extractWorkListItems(props.toolCall.tool_output)
    : [],
);
const workListTotal = computed(() =>
  props.toolCall.tool_name === "list_inheritor_works" && isSuccess.value
    ? extractWorkListTotal(props.toolCall.tool_output)
    : 0,
);
const workDetail = computed(() =>
  props.toolCall.tool_name === "get_work_detail" && isSuccess.value
    ? extractWorkDetail(props.toolCall.tool_output)
    : null,
);

function openDoc(chunkId: number): void {
  if (Number.isInteger(chunkId) && chunkId > 0) {
    emit("show-doc", chunkId);
  }
}

function askCitation(title: string, chunkId: number | null): void {
  emit("ask-citation", { title, chunkId });
}

function citationScoreLabel(searchMode: string | undefined): string {
  return searchMode === "keyword" ? "关键词匹配分" : "向量相似度";
}

function formatWorkPriceRange(min: number | null, max: number | null): string {
  if (min !== null && max !== null) {
    return `¥${min} – ¥${max}`;
  }
  if (min !== null) {
    return `¥${min} 起`;
  }
  return `至 ¥${max ?? "—"}`;
}
</script>

<template>
  <article class="chat-tool-call-item" :class="{ 'is-error': !isSuccess }" :data-tool-name="toolCall.tool_name">
    <header class="tool-call-head">
      <div class="tool-call-title">
        <span class="tool-call-icon" aria-hidden="true">
          <AppIcon :name="toolIcon" :size="15" />
        </span>
        <strong class="tool-call-heading-text">{{ toolLabel }}</strong>
        <ElTag :type="statusMeta.tagType" size="small">{{ statusMeta.label }}</ElTag>
        <ElTag v-if="searchDegraded && isSuccess" type="warning" size="small">检索降级 · 关键词</ElTag>
      </div>
      <div class="tool-call-meta">
        <span v-if="searchSummary && isSuccess && !searchDegraded" class="tool-call-count">
          共检索到 {{ searchSummary.total }} 条知识片段
        </span>
        <span class="tool-call-latency">
          耗时 <span class="tabular-nums">{{ formatDuration(latency) }}</span>
        </span>
      </div>
    </header>

    <template v-if="!isSuccess">
      <p class="tool-call-error">
        <span class="tool-call-error-label">{{ toolCall.status === "timeout" ? "执行超时" : "执行未完成" }}</span>
        <span>{{ toolCall.error_message || "本次操作未能完成，暂未获取到可用结果。" }}</span>
      </p>
    </template>

    <template v-else-if="toolCall.tool_name === 'search_knowledge'">
      <p v-if="searchSummary && searchDegraded" class="tool-call-degraded-note">
        本次检索以关键词匹配方式完成，结果完整度可能有限。
      </p>
      <template v-if="searchSummary && searchSummary.items.length > 0">
        <div class="citation-grid">
          <section
            v-for="(item, index) in searchSummary.items"
            :key="`${item.chunkId ?? 'doc'}-${index}`"
            class="knowledge-citation-item ref-card"
          >
            <div class="ref-top">
              <span class="ref-no tabular-nums">{{ index + 1 }}</span>
              <strong class="ref-title">{{ item.title || "未命名知识片段" }}</strong>
            </div>
            <p class="ref-source">{{ item.source }}</p>
            <blockquote class="ref-snippet">{{ item.snippet }}</blockquote>
            <div v-if="item.similarity !== null" class="ref-score-row">
              <span class="ref-score">
                {{ citationScoreLabel(item.searchMode) }}
                <strong class="tabular-nums">{{ item.similarity.toFixed(4) }}</strong>
              </span>
            </div>
            <div class="ref-foot">
              <div class="ref-ids">
                <span v-if="item.docId !== null" class="mono-id">原文档编号：{{ item.docId }}</span>
                <span v-if="item.chunkId !== null" class="mono-id">分块编号：{{ item.chunkId }}</span>
              </div>
              <div class="ref-actions">
                <button type="button" class="cite-followup-btn" @click="askCitation(item.title, item.chunkId)">
                  就此出处追问
                </button>
                <ElButton
                  v-if="item.chunkId !== null && Number.isInteger(item.chunkId) && item.chunkId > 0"
                  size="small"
                  link
                  type="primary"
                  class="ref-doc-btn"
                  @click="openDoc(item.chunkId)"
                >
                  查看原文片段
                </ElButton>
              </div>
            </div>
          </section>
        </div>
        <p
          v-if="searchSummary.items.some((item) => item.similarity !== null)"
          class="ref-score-note ref-score-note--global"
        >
          相似度分值仅反映文本相关程度，不代表回答准确性的保证。
        </p>
      </template>
      <p v-else class="tool-call-empty">本次知识检索未命中相关条目，暂无可引用的原文出处。</p>
    </template>

    <template v-else-if="toolCall.tool_name === 'list_inheritor_works'">
      <div v-if="workList.length" class="work-result-list">
        <article v-for="work in workList" :key="work.workId" class="work-result-item">
          <div class="work-result-head">
            <strong class="work-result-title">{{ work.title || "未命名作品" }}</strong>
            <ElTag :type="getWorkStatusMeta(work.status).tagType" size="small">
              {{ getWorkStatusLabel(work.status) }}
            </ElTag>
          </div>
          <p class="work-result-meta">
            {{ getCraftLabel(work.craftType) }}
            <span v-if="work.subType"> / {{ getSubTypeLabel(work.subType) }}</span>
          </p>
          <router-link
            v-if="canOpenWorkReport(role, work.status)"
            :to="{ name: 'analysis-report', params: { workId: work.workId } }"
            class="work-report-link"
          >
            查看分析报告
            <AppIcon name="arrow-right" :size="12" />
          </router-link>
        </article>
      </div>
      <p v-else class="tool-call-empty">
        暂未查询到相关作品记录{{ workListTotal > 0 ? `（共 ${workListTotal} 条）` : "" }}。
      </p>
    </template>

    <template v-else-if="toolCall.tool_name === 'get_work_detail'">
      <div v-if="workDetail" class="work-result-item work-detail-item">
        <div class="work-result-head">
          <strong class="work-result-title">{{ workDetail.title || "未命名作品" }}</strong>
          <ElTag :type="getWorkStatusMeta(workDetail.status).tagType" size="small">
            {{ getWorkStatusLabel(workDetail.status) }}
          </ElTag>
        </div>
        <p class="work-result-meta">
          {{ getCraftLabel(workDetail.craftType) }}
          <span v-if="workDetail.subType"> / {{ getSubTypeLabel(workDetail.subType) }}</span>
        </p>
        <p v-if="workDetail.priceMin !== null || workDetail.priceMax !== null" class="work-result-price">
          价格区间：<span class="tabular-nums">{{
            formatWorkPriceRange(workDetail.priceMin, workDetail.priceMax)
          }}</span>
        </p>
        <router-link
          v-if="canOpenWorkReport(role, workDetail.status)"
          :to="{ name: 'analysis-report', params: { workId: workDetail.workId } }"
          class="work-report-link"
        >
          查看分析报告
          <AppIcon name="arrow-right" :size="12" />
        </router-link>
      </div>
      <p v-else class="tool-call-empty">暂未获取到作品详情。</p>
    </template>

    <p v-else class="tool-call-empty">本次调用已完成，暂无可供展示的内容。</p>
  </article>
</template>

<style scoped>
.chat-tool-call-item {
  margin-top: 14px;
  padding: 14px 0 0;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--hl-border);
  border-radius: 0;
}

.chat-tool-call-item.is-error {
  border-top-color: #e6c8c2;
}

.tool-call-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}

.tool-call-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.tool-call-icon {
  display: inline-flex;
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  color: var(--hl-primary);
  background: var(--hl-primary-soft);
  border-radius: 6px;
}

.tool-call-heading-text {
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  text-wrap: balance;
}

.tool-call-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
}

.tool-call-count {
  color: var(--hl-text-secondary);
}

.tool-call-latency {
  white-space: nowrap;
}

.tool-call-error {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 10px 0 0;
  color: var(--hl-danger);
  font-size: 12.5px;
  line-height: 1.6;
}

.tool-call-error-label {
  font-weight: 600;
}

.tool-call-degraded-note {
  margin: 8px 0 0;
  color: var(--hl-warning);
  font-size: 12px;
  line-height: 1.6;
}

.tool-call-empty {
  margin: 10px 0 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
  line-height: 1.6;
}

.citation-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
  margin-top: 10px;
}

.ref-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
}

.ref-top {
  display: flex;
  align-items: flex-start;
  gap: 7px;
}

.ref-no {
  flex: 0 0 auto;
  padding: 1px 5px;
  color: var(--hl-vermilion);
  background: var(--hl-vermilion-soft);
  border-radius: 4px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
  font-weight: 700;
  line-height: 1.5;
}

.ref-title {
  color: var(--hl-text);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.45;
}

.ref-source {
  margin: 0;
  color: var(--hl-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.ref-snippet {
  margin: 0;
  padding-left: 8px;
  color: var(--hl-text-secondary);
  border-left: 2px solid var(--hl-line-strong);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: break-word;
  white-space: pre-wrap;
}

.ref-score-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
}

.ref-score {
  color: var(--hl-text-secondary);
  font-size: 12px;
}

.ref-score strong {
  color: var(--hl-primary);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-weight: 700;
}

.ref-score-note {
  margin: 8px 0 0;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.5;
}

.ref-score-note--global {
  display: block;
}

.ref-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 8px;
  margin-top: auto;
  padding-top: 6px;
  border-top: 1px dashed var(--hl-border);
}

.ref-ids {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
}

.ref-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}

.cite-followup-btn {
  padding: 0;
  color: var(--hl-vermilion);
  background: transparent;
  border: 0;
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
}

.cite-followup-btn:hover {
  text-decoration: underline;
}

.cite-followup-btn:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
  border-radius: 3px;
}

.ref-doc-btn {
  height: auto;
  padding: 0;
  font-size: 12px;
  font-weight: 600;
}

.work-result-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin-top: 10px;
}

.work-result-item {
  padding: 10px 0;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--hl-border);
  border-radius: 0;
}

.work-result-item:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.work-result-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
}

.work-result-title {
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
}

.work-result-meta {
  margin: 4px 0 0;
  color: var(--hl-muted);
  font-size: 12px;
}

.work-result-price {
  margin: 4px 0 0;
  color: var(--hl-text-secondary);
  font-size: 12px;
}

.work-result-price .tabular-nums {
  color: var(--hl-primary);
  font-weight: 600;
}

.work-report-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  color: var(--hl-primary);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
}

.work-report-link:hover {
  color: var(--hl-primary-hover);
}

.work-report-link:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
  border-radius: 3px;
}
</style>
