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

const filters = reactive({
  keyword: "",
  status: "",
  craftType: "",
  page: 1,
  pageSize: 10,
});

const isBuyer = computed(() => auth.user?.role === "buyer");

const STATUS_OPTIONS = [
  { value: "", label: "全部状态" },
  { value: "draft", label: "草稿" },
  { value: "analyzing", label: "分析中" },
  { value: "analyzed", label: "已分析" },
  { value: "matched", label: "已定价" },
  { value: "published", label: "已发布" },
  { value: "archived", label: "已下架" },
];

async function loadWorks() {
  if (isBuyer.value) {
    return;
  }
  loading.value = true;
  errorMessage.value = "";
  try {
    const result = await worksApi.listMyWorks({
      keyword: filters.keyword.trim() || undefined,
      status: filters.status || undefined,
      craft_type: filters.craftType || undefined,
      page: filters.page,
      page_size: filters.pageSize,
    });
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
    ElMessage.info("当前为买家账号，买家端页面将在后续任务中开放");
    return;
  }
  void loadWorks();
});
</script>

<template>
  <div class="page-container">
    <div class="page-header">
      <div>
        <h1 class="page-title">作品管理</h1>
        <p class="page-desc">P0 仅提供只读列表：查看作品状态、分析结果与进度；编辑、删除、下架为 P1。</p>
      </div>
      <el-button v-if="!isBuyer" type="primary" @click="goUpload">上传作品</el-button>
    </div>

    <el-alert
      v-if="isBuyer"
      type="info"
      :closable="false"
      title="买家端作品浏览与对接意向页面（P3-22 / P3-23）将在后续开发中提供，当前请使用传承人账号体验作品管理与分析流程。"
    />

    <template v-else>
      <section class="card">
        <div class="filter-row">
          <el-input
            v-model="filters.keyword"
            placeholder="搜索作品标题"
            clearable
            style="width: 240px"
            @keyup.enter="handleSearch"
          />
          <el-select v-model="filters.status" style="width: 140px" placeholder="作品状态">
            <el-option v-for="item in STATUS_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-select v-model="filters.craftType" style="width: 140px" placeholder="工艺类型">
            <el-option label="全部工艺" value="" />
            <el-option v-for="item in CRAFT_TYPE_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-button type="primary" :loading="loading" @click="handleSearch">查询</el-button>
        </div>
      </section>

      <el-alert v-if="errorMessage" type="error" :closable="false" class="mt-16" :title="errorMessage">
        <template #default>
          <el-button size="small" class="mt-8" @click="loadWorks">重试</el-button>
        </template>
      </el-alert>

      <section class="card mt-16">
        <el-table v-loading="loading" :data="works" empty-text="暂无作品，点击右上角“上传作品”开始" style="width: 100%">
          <el-table-column label="主图" width="96">
            <template #default="{ row }">
              <el-image
                v-if="row.primary_image"
                :src="row.primary_image.thumbnail_url || row.primary_image.original_url"
                fit="cover"
                class="work-thumb"
              >
                <template #error>
                  <div class="thumb-fallback">无图</div>
                </template>
              </el-image>
              <div v-else class="thumb-fallback">无图</div>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="作品标题" min-width="200" show-overflow-tooltip />
          <el-table-column label="工艺 / 子类" width="150">
            <template #default="{ row }">
              {{ getCraftLabel(row.craft_type) }} / {{ getSubTypeLabel(row.sub_type) }}
            </template>
          </el-table-column>
          <el-table-column label="风格标签" min-width="180">
            <template #default="{ row }">
              <div class="tag-wrap">
                <el-tag v-for="tag in row.style_tags" :key="tag" size="small" type="info">
                  {{ getStyleLabel(tag) }}
                </el-tag>
                <span v-if="!row.style_tags?.length" class="muted">—</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="getWorkStatusMeta(row.status).tagType" size="small">
                {{ getWorkStatusMeta(row.status).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="价格区间" width="170">
            <template #default="{ row }">
              {{ formatPriceRange(row.price_min, row.price_max) }}
            </template>
          </el-table-column>
          <el-table-column label="更新时间" width="150">
            <template #default="{ row }">
              {{ formatDateTime(row.updated_at) }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="210" fixed="right">
            <template #default="{ row }">
              <template v-if="row.status === 'draft'">
                <span class="muted small">草稿（只读）</span>
              </template>
              <template v-else>
                <el-button link type="primary" @click="goReport(row as WorkListItem)">
                  {{ rowActionLabel(row.status) }}
                </el-button>
                <el-button v-if="row.status === 'analyzed'" link type="primary" @click="goMarket(row as WorkListItem)">
                  市场匹配
                </el-button>
                <el-button
                  v-if="row.status === 'matched' || row.status === 'published'"
                  link
                  type="primary"
                  @click="goPublish(row as WorkListItem)"
                >
                  文案发布
                </el-button>
              </template>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-row">
          <el-pagination
            v-model:current-page="filters.page"
            :page-size="filters.pageSize"
            :total="total"
            layout="total, prev, pager, next"
            @current-change="handlePageChange"
          />
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.work-thumb {
  width: 64px;
  height: 64px;
  border-radius: 6px;
}

.thumb-fallback {
  display: flex;
  width: 64px;
  height: 64px;
  align-items: center;
  justify-content: center;
  color: var(--hl-muted);
  background: #f5f7fa;
  border-radius: 6px;
  font-size: 12px;
}

.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
