<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";

import { worksApi } from "../api/works";
import type { WorkListItem } from "../api/types";
import { toUserMessage } from "../utils/error";
import { formatPriceRange } from "../utils/format";
import { getCraftLabel, getStyleLabel, getSubTypeLabel, getSubTypeOptions, getStyleOptions } from "../utils/taxonomy";
import type { CraftType } from "../utils/taxonomy";

const router = useRouter();

const works = ref<WorkListItem[]>([]);
const loading = ref(false);
const errorMessage = ref("");
const total = ref(0);

const filters = reactive({
  keyword: "",
  craftType: "" as CraftType | "",
  subType: "",
  styleTags: [] as string[],
  priceMin: "",
  priceMax: "",
  sort: "created_at_desc",
  page: 1,
  pageSize: 12,
});

const SORT_OPTIONS = [
  { value: "created_at_desc", label: "最新发布" },
  { value: "price_asc", label: "价格从低到高" },
  { value: "price_desc", label: "价格从高到低" },
  { value: "view_count_desc", label: "浏览量优先" },
  { value: "like_count_desc", label: "点赞数优先" },
];

const subTypeOptions = computed(() => getSubTypeOptions(filters.craftType));
const styleOptions = computed(() => getStyleOptions(filters.craftType));

watch(
  () => filters.craftType,
  () => {
    filters.subType = "";
    filters.styleTags = [];
  },
);

function validatePrice(value: string): boolean {
  return value.trim() === "" || /^\d{1,8}(\.\d{1,2})?$/.test(value.trim());
}

async function loadWorks() {
  if (!validatePrice(filters.priceMin) || !validatePrice(filters.priceMax)) {
    errorMessage.value = "价格区间需为非负金额，最多两位小数";
    return;
  }
  if (filters.priceMin.trim() && filters.priceMax.trim() && Number(filters.priceMin) > Number(filters.priceMax)) {
    errorMessage.value = "最低价不得高于最高价";
    return;
  }
  loading.value = true;
  errorMessage.value = "";
  try {
    const result = await worksApi.listPublicWorks({
      keyword: filters.keyword.trim() || undefined,
      craft_type: filters.craftType || undefined,
      sub_type: filters.subType || undefined,
      style: filters.styleTags.length ? filters.styleTags : undefined,
      price_min: filters.priceMin.trim() || undefined,
      price_max: filters.priceMax.trim() || undefined,
      sort: filters.sort,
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

function goDetail(item: WorkListItem) {
  void router.push({ name: "buyer-detail", params: { workId: item.id } });
}

onMounted(() => {
  void loadWorks();
});
</script>

<template>
  <div class="page-container buyer-browse-page" data-testid="buyer-browse-root">
    <div class="page-header page-head">
      <div>
        <h1 class="page-title">作品浏览与搜索</h1>
        <p class="page-desc">浏览平台已发布的非遗工艺作品，可按工艺、风格与价格区间筛选排序</p>
      </div>
    </div>

    <section class="card filter-card">
      <div class="filter-row">
        <el-input
          v-model="filters.keyword"
          data-testid="buyer-keyword-input"
          placeholder="搜索作品名称、描述或传承人"
          clearable
          style="width: 260px"
          @keyup.enter="handleSearch"
        />
        <el-select v-model="filters.craftType" placeholder="工艺类型" clearable style="width: 140px">
          <el-option label="陶瓷" value="ceramic" />
          <el-option label="刺绣" value="embroidery" />
        </el-select>
        <el-select
          v-model="filters.subType"
          placeholder="子类"
          clearable
          style="width: 140px"
          :disabled="!filters.craftType"
        >
          <el-option v-for="item in subTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-select v-model="filters.sort" style="width: 160px">
          <el-option v-for="item in SORT_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <div class="price-row">
          <el-input v-model="filters.priceMin" placeholder="最低价" style="width: 100px" />
          <span class="muted">–</span>
          <el-input v-model="filters.priceMax" placeholder="最高价" style="width: 100px" />
        </div>
        <el-button type="primary" :loading="loading" @click="handleSearch">搜索</el-button>
      </div>

      <div v-if="filters.craftType" class="style-row mt-12">
        <span class="small muted">风格标签（最多选择 5 项，符合任一项即可）</span>
        <el-checkbox-group v-model="filters.styleTags" :max="5" @change="handleSearch">
          <el-checkbox v-for="item in styleOptions" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-checkbox>
        </el-checkbox-group>
      </div>
    </section>

    <el-alert v-if="errorMessage" type="error" :closable="false" class="mt-16" :title="errorMessage">
      <template #default>
        <el-button size="small" class="mt-8" @click="loadWorks">重试</el-button>
      </template>
    </el-alert>

    <section v-loading="loading" class="mt-16">
      <div v-if="!loading && !errorMessage && works.length === 0" class="card">
        <div class="placeholder-box">
          <div>
            <strong>暂无可浏览的作品</strong>
            <p class="small">可尝试调整筛选条件，或待传承人完成定价与发布后再来查看。</p>
          </div>
        </div>
      </div>

      <div v-else class="work-grid">
        <article v-for="item in works" :key="item.id" class="work-card" @click="goDetail(item)">
          <div class="cover" :class="item.craft_type === 'embroidery' ? 'cover--embroidery' : 'cover--ceramic'">
            <span class="art-tag">{{ getCraftLabel(item.craft_type) }}</span>
            <el-image
              v-if="item.primary_image"
              :src="item.primary_image.thumbnail_url || item.primary_image.original_url"
              fit="cover"
              class="cover-img"
            >
              <template #error>
                <div class="cover-fallback">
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
            <div v-else class="cover-fallback">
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
            <h3 class="work-title" :title="item.title">{{ item.title }}</h3>
            <p class="small work-meta">{{ getCraftLabel(item.craft_type) }} / {{ getSubTypeLabel(item.sub_type) }}</p>
            <div class="tag-wrap mt-8">
              <el-tag v-for="tag in item.style_tags" :key="tag" size="small" type="info">
                {{ getStyleLabel(tag) }}
              </el-tag>
              <span v-if="!item.style_tags?.length" class="muted small">—</span>
            </div>
            <div class="flex-between mt-12">
              <strong class="price tabular-nums">{{ formatPriceRange(item.price_min, item.price_max) }}</strong>
              <el-tag size="small" type="success">已发布</el-tag>
            </div>
            <div class="flex-between meta-row mt-8 small">
              <span class="inheritor-line">
                {{ item.inheritor.display_name }}
                <el-tag v-if="item.inheritor.is_certified" size="small" type="success">已认证</el-tag>
              </span>
              <span class="stats tabular-nums">浏览 {{ item.view_count }} · 点赞 {{ item.like_count }}</span>
            </div>
          </div>
        </article>
      </div>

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
  </div>
</template>

<style scoped>
.buyer-browse-page {
  max-width: 1380px;
  padding: 24px 36px 28px;
}

.page-head {
  align-items: flex-end;
  margin-bottom: 18px;
}

.filter-card {
  padding: 12px 16px;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.price-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.style-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.work-grid {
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
  transition:
    box-shadow 0.2s ease,
    border-color 0.2s ease;
}

.work-card:hover {
  border-color: var(--hl-line-strong);
  box-shadow: 0 10px 24px rgba(32, 38, 34, 0.08);
}

.cover {
  position: relative;
  display: flex;
  height: 170px;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: radial-gradient(circle at 50% 35%, #f8f7f2, #e8e1d5);
}

.cover--ceramic {
  background: radial-gradient(circle at 50% 35%, #f8f9f7, #dce6ec);
}

.cover--embroidery {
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

.cover-img {
  display: block;
  width: 100%;
  height: 100%;
}

.cover-img :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.cover-fallback {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--hl-muted);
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
  padding: 14px 16px 12px;
}

.work-title {
  display: -webkit-box;
  min-height: calc(1.4em * 2);
  margin: 0;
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

.work-meta {
  margin: 6px 0 0;
  color: var(--hl-muted);
}

.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 22px;
}

.price {
  color: var(--hl-primary);
  font-size: 15px;
  font-weight: 700;
}

.meta-row {
  align-items: center;
  padding-top: 10px;
  border-top: 1px solid var(--hl-border);
}

.inheritor-line {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--hl-text-secondary);
}

.stats {
  color: var(--hl-muted);
  font-size: 11.5px;
  white-space: nowrap;
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
</style>
