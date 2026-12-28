<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { worksApi } from "../api/works";
import type { WorkListItem } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { toUserMessage } from "../utils/error";
import { formatDateTime, formatPriceRange } from "../utils/format";
import { getWorkStatusMeta } from "../utils/status";
import { CRAFT_TYPE_OPTIONS, getCraftLabel, getStyleLabel, getSubTypeLabel } from "../utils/taxonomy";

const auth = useAuthStore();
const router = useRouter();

const works = ref<WorkListItem[]>([]);
const loading = ref(false);
const errorMessage = ref("");
const total = ref(0);
const startingAnalysisId = ref<number | null>(null);
const startAnalysisError = ref("");

const filters = reactive({
  keyword: "",
  status: "",
  craftType: "",
  page: 1,
  pageSize: 12,
});

const isBuyer = computed(() => auth.user?.role === "buyer");
const isAdmin = computed(() => auth.user?.role === "admin");
const pageDescription = computed(() =>
  isAdmin.value
    ? "平台管理员只读视角：可查看全部作品、分析报告与市场匹配数据，上传与发起识别由归属传承人执行。"
    : "集中管理非遗工艺作品档案，跟进图像分析、市场匹配与发布进度",
);

const STATUS_OPTIONS = [
  { value: "", label: "全部状态" },
  { value: "draft", label: "未分析" },
  { value: "analyzing", label: "分析中" },
  { value: "analyzed", label: "已分析" },
  { value: "matched", label: "已定价" },
  { value: "published", label: "已发布" },
  { value: "archived", label: "已下架" },
];

const QUICK_STATUS_TABS = [
  { value: "", label: "全部作品" },
  { value: "draft", label: "未分析" },
  { value: "analyzing", label: "分析中" },
  { value: "analyzed", label: "已分析" },
  { value: "matched", label: "已定价" },
];

async function loadWorks() {
  if (isBuyer.value) {
    return;
  }
  loading.value = true;
  errorMessage.value = "";
  startAnalysisError.value = "";
  try {
    const query = {
      keyword: filters.keyword.trim() || undefined,
      status: filters.status || undefined,
      craft_type: filters.craftType || undefined,
      page: filters.page,
      page_size: filters.pageSize,
    };
    const result = isAdmin.value ? await worksApi.listPublicWorks(query) : await worksApi.listMyWorks(query);
    works.value = result.items ?? [];
    total.value = result.total ?? works.value.length;
  } catch (error) {
    works.value = [];
    total.value = 0;
    errorMessage.value = toUserMessage(error);
  } finally {
    loading.value = false;
  }
}

function handleSearch() {
  filters.page = 1;
  void loadWorks();
}

function handlePageChange(page: number) {
  filters.page = page;
  void loadWorks();
}

function handleSizeChange(size: number) {
  filters.pageSize = size;
  filters.page = 1;
  void loadWorks();
}

function handleStatusTab(status: string) {
  if (filters.status === status) {
    return;
  }
  filters.status = status;
  handleSearch();
}

function workStatusLabel(status: string): string {
  return status === "draft" ? "未分析" : getWorkStatusMeta(status).label;
}

function goUpload() {
  void router.push({ name: "work-upload" });
}

function goReport(row: WorkListItem) {
  void router.push({ name: "analysis-report", params: { workId: row.id } });
}

function goMarket(row: WorkListItem) {
  void router.push({ name: "market-match", params: { workId: row.id } });
}

function goPublish(row: WorkListItem) {
  void router.push({ name: "copy-publish", params: { workId: row.id } });
}

async function handleStartWorkAnalysis(row: WorkListItem): Promise<void> {
  if (row.status !== "draft" && row.status !== "analyzed") {
    return;
  }
  if (startingAnalysisId.value !== null) {
    return;
  }
  startingAnalysisId.value = row.id;
  startAnalysisError.value = "";
  try {
    const task = await worksApi.createAnalysisTask(row.id, row.status === "analyzed" ? "analyzed" : "draft");
    ElMessage.success(
      row.status === "analyzed" ? "已重新提交工艺识别，正在跳转到分析报告" : "已提交工艺识别，正在跳转到分析报告",
    );
    await router.push({ name: "analysis-report", params: { workId: row.id }, query: { taskId: task.task_id } });
  } catch (error) {
    const message = toUserMessage(error);
    startAnalysisError.value = message;
    ElMessage.error(message);
  } finally {
    startingAnalysisId.value = null;
  }
}

function rowActionLabel(status: string): string {
  if (status === "analyzing") {
    return "查看进度";
  }
  if (["analyzed", "matched", "published", "archived"].includes(status)) {
    return "查看报告";
  }
  return "草稿";
}

onMounted(() => {
  if (isBuyer.value) {
    ElMessage.info("当前为买家账号，可前往「作品浏览」选购已发布作品");
    return;
  }
  void loadWorks();
});
</script>

<template>
  <div class="page-container works-page">
    <div class="page-header page-head">
      <div>
        <h1 class="page-title">作品管理</h1>
        <p class="page-desc">{{ pageDescription }}</p>
      </div>
      <div class="page-head-actions">
        <router-link :to="{ name: 'ai-assistant' }" class="btn-ghost">
          <svg
            class="btn-ic"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path
              d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"
            />
            <path d="M5 3v4" />
            <path d="M19 17v4" />
            <path d="M3 5h4" />
            <path d="M17 19h4" />
          </svg>
          <span>向 AI 助手问艺</span>
        </router-link>
        <el-button v-if="!isBuyer && !isAdmin" type="primary" class="upload-btn" @click="goUpload">
          <svg
            class="btn-ic"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="M5 12h14" />
            <path d="M12 5v14" />
          </svg>
          <span>上传作品</span>
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="isBuyer"
      type="info"
      :closable="false"
      title="买家端已开放作品浏览与对接意向，可前往「作品浏览」选购已发布作品。"
    >
      <template #default>
        <router-link :to="{ name: 'buyer-browse' }" class="buyer-guide-link">前往作品浏览</router-link>
      </template>
    </el-alert>

    <template v-else>
      <section class="card filter-card">
        <div v-if="!isAdmin" class="status-tabs" role="tablist" aria-label="作品状态快捷筛选">
          <button
            v-for="tab in QUICK_STATUS_TABS"
            :key="tab.value"
            type="button"
            class="status-tab"
            :class="{ 'is-active': filters.status === tab.value }"
            :aria-selected="filters.status === tab.value"
            role="tab"
            @click="handleStatusTab(tab.value)"
          >
            {{ tab.label }}
          </button>
        </div>
        <div class="filter-row">
          <el-input
            v-model="filters.keyword"
            placeholder="搜索作品名称"
            clearable
            style="width: 240px"
            @keyup.enter="handleSearch"
          />
          <el-select v-model="filters.status" style="width: 140px" placeholder="作品状态" @change="handleSearch">
            <el-option v-for="item in STATUS_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-select v-model="filters.craftType" style="width: 140px" placeholder="工艺类型" @change="handleSearch">
            <el-option label="全部工艺" value="" />
            <el-option v-for="item in CRAFT_TYPE_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-button type="primary" class="query-btn" :loading="loading" @click="handleSearch">查询</el-button>
        </div>
      </section>

      <el-alert
        v-if="startAnalysisError"
        type="error"
        class="start-analysis-alert mt-16"
        :title="startAnalysisError"
        show-icon
        :closable="true"
        @close="startAnalysisError = ''"
      >
        <template #default>识别任务未成功启动，可稍后重试。</template>
      </el-alert>

      <el-alert v-if="errorMessage" type="error" :closable="false" class="mt-16" :title="errorMessage">
        <template #default>
          <el-button size="small" class="mt-8" @click="loadWorks">重试</el-button>
        </template>
      </el-alert>

      <div v-loading="loading" class="works-wrap mt-16">
        <div v-if="!loading && works.length" class="works-grid">
          <article v-for="row in works" :key="row.id" class="work-card" @click="goReport(row)">
            <div
              class="work-art"
              :class="row.craft_type === 'embroidery' ? 'work-art--embroidery' : 'work-art--ceramic'"
            >
              <span class="art-tag">{{ getCraftLabel(row.craft_type) }}</span>
              <el-image
                v-if="row.primary_image"
                :src="row.primary_image.thumbnail_url || row.primary_image.original_url"
                fit="cover"
                class="work-thumb"
              >
                <template #error>
                  <div class="thumb-fallback">
                    <svg
                      class="fallback-icon"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.6"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <rect x="3" y="3" width="18" height="18" rx="2" />
                      <circle cx="8.5" cy="8.5" r="1.5" />
                      <path d="m21 15-5-5L5 21" />
                    </svg>
                    <span>暂未上传作品图片</span>
                  </div>
                </template>
              </el-image>
              <div v-else class="thumb-fallback">
                <svg
                  class="fallback-icon"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <rect x="3" y="3" width="18" height="18" rx="2" />
                  <circle cx="8.5" cy="8.5" r="1.5" />
                  <path d="m21 15-5-5L5 21" />
                </svg>
                <span>暂未上传作品图片</span>
              </div>
            </div>

            <div class="work-body">
              <h3 class="work-title" :title="row.title">{{ row.title }}</h3>
              <div class="work-meta-row">
                <span class="work-meta">{{ getCraftLabel(row.craft_type) }} / {{ getSubTypeLabel(row.sub_type) }}</span>
                <span class="work-price">
                  <span class="price-label">价格区间</span>
                  <strong class="price tabular-nums">{{ formatPriceRange(row.price_min, row.price_max) }}</strong>
                </span>
              </div>
              <div class="tag-wrap work-tags">
                <el-tag v-for="tag in row.style_tags" :key="tag" size="small" type="info">
                  {{ getStyleLabel(tag) }}
                </el-tag>
                <span v-if="!row.style_tags?.length" class="muted small">—</span>
              </div>
              <div class="work-foot">
                <div class="work-foot-left">
                  <el-tag :type="getWorkStatusMeta(row.status).tagType" size="small">
                    {{ workStatusLabel(row.status) }}
                  </el-tag>
                  <span class="work-updated tabular-nums">{{ formatDateTime(row.updated_at) }}</span>
                </div>
                <div class="work-actions">
                  <template v-if="row.status === 'draft'">
                    <el-button
                      v-if="!isAdmin"
                      size="small"
                      type="primary"
                      plain
                      class="start-analysis-btn"
                      :loading="startingAnalysisId === row.id"
                      :disabled="startingAnalysisId !== null && startingAnalysisId !== row.id"
                      title="基于已上传作品图运行模型识别与工艺分析（约 15～25 秒）"
                      @click.stop="handleStartWorkAnalysis(row)"
                    >
                      发起工艺识别
                    </el-button>
                  </template>
                  <template v-else>
                    <el-button link type="primary" @click.stop="goReport(row)">
                      {{ rowActionLabel(row.status) }}
                    </el-button>
                    <el-button v-if="row.status === 'analyzed'" link type="primary" @click.stop="goMarket(row)">
                      市场匹配
                    </el-button>
                    <el-button
                      v-if="row.status === 'analyzed' && !isAdmin"
                      size="small"
                      link
                      type="primary"
                      class="start-analysis-btn"
                      :loading="startingAnalysisId === row.id"
                      :disabled="startingAnalysisId !== null && startingAnalysisId !== row.id"
                      @click.stop="handleStartWorkAnalysis(row)"
                    >
                      重新识别
                    </el-button>
                    <el-button
                      v-if="row.status === 'matched' || row.status === 'published'"
                      link
                      type="primary"
                      @click.stop="goPublish(row)"
                    >
                      文案发布
                    </el-button>
                  </template>
                </div>
              </div>
            </div>
          </article>
        </div>

        <div v-if="!loading && !works.length && !errorMessage" class="card empty-card">
          <div class="placeholder-box">
            <span>{{
              isAdmin ? "当前平台暂无作品记录" : "尚无作品记录，可通过右上角「上传作品」建立首份工艺档案。"
            }}</span>
          </div>
        </div>

        <div v-if="total > 0" class="pagination-row">
          <el-pagination
            v-model:current-page="filters.page"
            :page-size="filters.pageSize"
            :page-sizes="[12, 24, 36]"
            :total="total"
            background
            layout="total, sizes, prev, pager, next, jumper"
            @size-change="handleSizeChange"
            @current-change="handlePageChange"
          />
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.works-page {
  max-width: 1380px;
  padding: 26px 36px 32px;
}

.page-head {
  align-items: flex-end;
  justify-content: space-between;
  margin-bottom: 22px;
}

.page-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.btn-ic {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.btn-ghost {
  display: inline-flex;
  height: 38px;
  align-items: center;
  gap: 7px;
  padding: 0 14px;
  color: var(--hl-text);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-line-strong);
  border-radius: 8px;
  font-size: 13px;
  text-decoration: none;
  transition:
    background-color 160ms ease,
    border-color 160ms ease,
    color 160ms ease;
}

.btn-ghost:hover {
  color: var(--hl-primary);
  border-color: var(--hl-primary);
}

.btn-ghost:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
}

.upload-btn {
  height: 38px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 600;
}

.upload-btn :deep(span) {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.filter-card {
  padding: 14px 16px;
}

.status-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--hl-border);
}

.status-tab {
  height: 30px;
  padding: 0 14px;
  color: var(--hl-muted);
  background: transparent;
  border: 1px solid var(--hl-border);
  border-radius: 999px;
  font-size: 12.5px;
  cursor: pointer;
  transition:
    color 160ms ease,
    background-color 160ms ease,
    border-color 160ms ease;
}

.status-tab:hover {
  color: var(--hl-primary);
  border-color: var(--hl-primary);
}

.status-tab.is-active {
  color: #fff;
  background: var(--hl-primary);
  border-color: var(--hl-primary);
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.query-btn {
  height: 34px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 13px;
}

.works-wrap {
  min-height: 240px;
}

.works-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

.work-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 12px;
  box-shadow: 0 2px 8px rgba(32, 38, 34, 0.03);
  cursor: pointer;
  transition: box-shadow 0.2s ease;
}

.buyer-guide-link {
  display: inline-block;
  margin-top: 8px;
  color: var(--hl-primary);
  font-size: 13px;
  font-weight: 600;
}

.start-analysis-alert :deep(.el-alert__description) {
  margin-top: 4px;
}

.work-card:hover {
  box-shadow: 0 10px 24px rgba(32, 38, 34, 0.08);
}

.work-art {
  position: relative;
  display: flex;
  height: 190px;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: radial-gradient(circle at 50% 35%, #f8f7f2, #e8e1d5);
}

.work-art--ceramic {
  background: radial-gradient(circle at 50% 35%, #f8f9f7, #dce6ec);
}

.work-art--embroidery {
  background: radial-gradient(circle at 50% 35%, #edf2ee, #d2e0d8);
}

.art-tag {
  position: absolute;
  z-index: 1;
  top: 12px;
  left: 12px;
  padding: 3px 8px;
  color: var(--hl-primary);
  background: rgba(253, 252, 249, 0.9);
  border: 1px solid rgba(31, 61, 92, 0.12);
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
}

.work-thumb {
  display: block;
  width: 100%;
  height: 100%;
}

.work-thumb :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.thumb-fallback {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--hl-muted);
  background: transparent;
  font-size: 12px;
}

.fallback-icon {
  width: 34px;
  height: 34px;
  color: var(--hl-line-strong);
}

.work-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  padding: 15px 17px 13px;
}

.work-title {
  display: -webkit-box;
  min-height: calc(1.4em * 2);
  margin: 0 0 6px;
  overflow: hidden;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.03em;
  line-height: 1.4;
  text-overflow: clip;
  white-space: normal;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.work-meta-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 8px;
}

.work-meta {
  color: var(--hl-muted);
  font-size: 12px;
}

.work-price {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  white-space: nowrap;
}

.price-label {
  color: var(--hl-muted);
  font-size: 11.5px;
}

.price {
  color: var(--hl-primary);
  font-size: 14px;
  font-weight: 700;
}

.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.work-tags {
  min-height: 24px;
  margin-bottom: 10px;
}

.work-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 10px;
  margin-top: auto;
  padding-top: 11px;
  border-top: 1px solid var(--hl-border);
}

.work-foot-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.work-updated {
  color: var(--hl-muted);
  font-size: 11.5px;
}

.work-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.work-actions :deep(.el-button) {
  height: auto;
  padding: 0;
  font-size: 12px;
  font-weight: 600;
}

.work-actions :deep(.el-button.start-analysis-btn:not(.is-link)) {
  height: 28px;
  padding: 0 10px;
  border-radius: 7px;
}

.empty-card {
  padding: 20px;
}

.pagination-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  margin-top: 20px;
  padding: 12px 0 4px;
}
</style>
