<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { ElButton, ElDrawer, ElTag } from "element-plus";

import { knowledgeApi } from "../api/knowledge";
import type { KnowledgeDocDetail } from "../api/types";
import { isApiError, toUserMessage } from "../utils/error";
import { formatDateTime } from "../utils/format";
import { getCraftLabel, getDocTypeLabel, getSubTypeLabel } from "../utils/taxonomy";
import AppIcon from "./app-icon.vue";

const props = defineProps<{
  modelValue: boolean;
  chunkId: number | null;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
}>();

const loading = ref(false);
const error = ref("");
const doc = ref<KnowledgeDocDetail | null>(null);

let requestSeq = 0;
let controller: AbortController | null = null;
let activeChunkId: number | null = null;

function abortPending(): void {
  requestSeq += 1;
  if (controller) {
    try {
      controller.abort();
    } catch {
      // ignore abort errors
    }
    controller = null;
  }
  activeChunkId = null;
}

async function loadDoc(): Promise<void> {
  const chunkId = props.chunkId;
  if (typeof chunkId !== "number" || !Number.isInteger(chunkId) || chunkId <= 0) {
    abortPending();
    loading.value = false;
    error.value = "";
    doc.value = null;
    return;
  }
  abortPending();
  const seq = requestSeq;
  const ctrl = new AbortController();
  controller = ctrl;
  activeChunkId = chunkId;
  loading.value = true;
  error.value = "";
  try {
    const result = await knowledgeApi.getDoc(chunkId, ctrl.signal);
    if (seq !== requestSeq) {
      return;
    }
    doc.value = result;
  } catch (err) {
    if (seq !== requestSeq) {
      return;
    }
    doc.value = null;
    if (isApiError(err) && err.status === 403) {
      error.value = "暂无权限查看该知识片段原文，请确认当前账号权限。";
    } else if (isApiError(err) && err.status === 404) {
      error.value = "未找到该知识片段，可能已被移除或编号有误。";
    } else {
      error.value = toUserMessage(err) || "未能加载知识片段原文，请稍后重试。";
    }
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      controller = null;
      activeChunkId = null;
    }
  }
}

function handleOpen(): void {
  if (!props.modelValue) {
    return;
  }
  const chunkId = props.chunkId;
  if (typeof chunkId !== "number" || !Number.isInteger(chunkId) || chunkId <= 0) {
    return;
  }
  if (loading.value && activeChunkId === chunkId) {
    return;
  }
  if (!error.value && doc.value && doc.value.doc_id === chunkId) {
    return;
  }
  void loadDoc();
}

function retry(): void {
  void loadDoc();
}

function handleVisibleChange(value: boolean): void {
  emit("update:modelValue", value);
  if (!value) {
    abortPending();
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.chunkId] as const,
  ([visible, chunkId]) => {
    if (!visible) {
      abortPending();
      loading.value = false;
      return;
    }
    if (typeof chunkId === "number" && Number.isInteger(chunkId) && chunkId > 0) {
      void loadDoc();
    } else {
      abortPending();
      loading.value = false;
      error.value = "";
      doc.value = null;
    }
  },
);

onBeforeUnmount(() => {
  abortPending();
});
</script>

<template>
  <ElDrawer
    :model-value="modelValue"
    title="知识片段原文"
    size="560px"
    class="knowledge-doc-drawer"
    @update:model-value="handleVisibleChange"
    @open="handleOpen"
  >
    <div class="drawer-body">
      <div v-if="loading" class="drawer-state">正在加载知识片段原文…</div>

      <div v-else-if="error" class="drawer-state drawer-error">
        <p class="drawer-error-text">{{ error }}</p>
        <ElButton type="primary" size="small" @click="retry">重试</ElButton>
      </div>

      <template v-else-if="doc">
        <header class="doc-head">
          <div class="doc-kicker">知识库 · 原文片段</div>
          <h3 class="doc-title">{{ doc.title || "未命名知识片段" }}</h3>
          <div class="doc-tags">
            <ElTag v-if="doc.craft_type" size="small" type="info">{{ getCraftLabel(doc.craft_type) }}</ElTag>
            <ElTag v-if="doc.sub_type" size="small" type="info">{{ getSubTypeLabel(doc.sub_type) }}</ElTag>
            <ElTag v-if="doc.doc_type" size="small" type="info">{{ getDocTypeLabel(doc.doc_type) }}</ElTag>
          </div>
        </header>

        <dl class="doc-meta">
          <div class="doc-meta-item">
            <dt>来源</dt>
            <dd>{{ doc.source || "—" }}</dd>
          </div>
          <div class="doc-meta-item">
            <dt>原文档编号</dt>
            <dd class="mono-id">{{ doc.parent_doc_id ?? "—" }}</dd>
          </div>
          <div class="doc-meta-item">
            <dt>分块编号</dt>
            <dd class="mono-id">{{ doc.doc_id }}</dd>
          </div>
          <div class="doc-meta-item">
            <dt>分块序号</dt>
            <dd class="tabular-nums">{{ doc.chunk_index ?? "—" }}</dd>
          </div>
          <div v-if="doc.collected_at" class="doc-meta-item">
            <dt>采集时间</dt>
            <dd class="tabular-nums">{{ formatDateTime(doc.collected_at) }}</dd>
          </div>
        </dl>

        <div class="doc-content inset-box">
          <p class="doc-content-text">{{ doc.content || "（该知识片段暂无正文内容）" }}</p>
        </div>

        <p class="drawer-footnote">
          <AppIcon name="shield" :size="13" class="drawer-footnote-icon" />
          <span>内容来自平台知识库收录的单个知识分块，按收录原文如实呈现，未作改写。</span>
        </p>
      </template>

      <div v-else class="drawer-state">选择任一知识片段，即可在此查看原文。</div>
    </div>
  </ElDrawer>
</template>

<style scoped>
.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  color: var(--hl-text);
}

.drawer-state {
  padding: 28px 12px;
  color: var(--hl-text-secondary);
  font-size: 13px;
  text-align: center;
}

.drawer-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.drawer-error-text {
  margin: 0;
  color: var(--hl-danger);
  font-size: 13px;
  line-height: 1.6;
}

.doc-head {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.doc-kicker {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--hl-primary);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.14em;
}

.doc-kicker::before {
  content: "";
  width: 14px;
  height: 1.5px;
  background: var(--hl-vermilion);
}

.doc-title {
  margin: 0;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 700;
  letter-spacing: 0.03em;
  line-height: 1.4;
  text-wrap: balance;
}

.doc-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.doc-meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  margin: 0;
  padding: 10px 12px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.doc-meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.doc-meta-item:first-child {
  grid-column: 1 / -1;
}

.doc-meta-item dt {
  color: var(--hl-muted-strong);
  font-size: 11px;
}

.doc-meta-item dd {
  margin: 0;
  color: var(--hl-text);
  font-size: 12.5px;
  overflow-wrap: anywhere;
}

.doc-content {
  padding: 16px 18px;
  background: var(--hl-card-bg);
  border-color: var(--hl-border);
}

.doc-content-text {
  margin: 0;
  color: var(--hl-text);
  font-size: 14px;
  line-height: 1.8;
  overflow-wrap: break-word;
  white-space: pre-wrap;
}

.drawer-footnote {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.6;
}

.drawer-footnote-icon {
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--hl-celadon);
}
</style>

<style>
.knowledge-doc-drawer .el-drawer__header {
  margin-bottom: 0;
  padding: 18px 20px 14px;
  color: var(--hl-text);
  border-bottom: 1px solid #e3ddd1;
  font-family: "SimSun", "NSimSun", "Songti SC", serif;
  font-size: 17px;
  font-weight: 700;
}

.knowledge-doc-drawer .el-drawer__body {
  padding: 18px 20px 24px;
  background: #fdfcf9;
}
</style>
