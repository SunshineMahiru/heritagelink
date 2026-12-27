<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { marketApi } from "../api/market";
import { worksApi } from "../api/works";
import type { Intention, WorkDetail } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { isApiError, toUserMessage } from "../utils/error";
import { formatPriceRange } from "../utils/format";
import { buildIntentionPayload, todayDateString } from "../utils/intention";
import { INTENTION_STATUS_META } from "../utils/status";
import { getCraftLabel, getStyleLabel, getSubTypeLabel } from "../utils/taxonomy";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const workId = computed(() => Number(route.params.workId));
const work = ref<WorkDetail | null>(null);
const activeImageIndex = ref(0);
const loading = ref(false);
const errorMessage = ref("");
const submitting = ref(false);
const submitError = ref("");
const submitted = ref<Intention | null>(null);

const form = reactive({
  message: "",
  contactMethod: "phone" as "phone" | "email" | "wechat" | "other",
  contactValue: "",
  quantity: "",
  intendedPrice: "",
  expectedDeliveryAt: "",
});

const isBuyer = computed(() => auth.user?.role === "buyer");
const images = computed(() => {
  if (!work.value) {
    return [];
  }
  if (work.value.images?.length) {
    return work.value.images;
  }
  return work.value.primary_image ? [work.value.primary_image] : [];
});
const currentImage = computed(() => images.value[activeImageIndex.value] ?? images.value[0] ?? null);
const today = todayDateString();

function intentionStatusLabel(status: string | null | undefined): string {
  if (!status) {
    return "—";
  }
  return INTENTION_STATUS_META[status]?.label ?? "—";
}

const CONTACT_METHOD_OPTIONS = [
  { value: "phone", label: "手机号", placeholder: "请输入大陆手机号" },
  { value: "email", label: "邮箱", placeholder: "请输入邮箱地址" },
  { value: "wechat", label: "微信", placeholder: "请输入微信号" },
  { value: "other", label: "其他", placeholder: "请输入其他联系方式" },
] as const;

const contactPlaceholder = computed(
  () => CONTACT_METHOD_OPTIONS.find((item) => item.value === form.contactMethod)?.placeholder ?? "",
);

const summaryEntries = computed(() => {
  const summary = work.value?.analysis_summary;
  if (!summary || typeof summary !== "object") {
    return [];
  }
  const record = summary as Record<string, unknown>;
  const entries: Array<{ label: string; value: string }> = [];
  if (typeof record.craft_type_pred === "string") {
    entries.push({ label: "工艺类型", value: getCraftLabel(record.craft_type_pred) });
  }
  if (typeof record.sub_type_pred === "string") {
    entries.push({ label: "子类", value: getSubTypeLabel(record.sub_type_pred) });
  }
  if (typeof record.craft_confidence === "number") {
    entries.push({ label: "工艺置信度", value: `${(record.craft_confidence * 100).toFixed(1)}%` });
  }
  if (typeof record.sub_confidence === "number") {
    entries.push({ label: "子类置信度", value: `${(record.sub_confidence * 100).toFixed(1)}%` });
  }
  if (Array.isArray(record.style_tags)) {
    const labels = record.style_tags
      .map((item) => {
        if (typeof item === "string") {
          return getStyleLabel(item);
        }
        if (item && typeof item === "object" && typeof (item as { code?: unknown }).code === "string") {
          return getStyleLabel((item as { code: string }).code);
        }
        return "";
      })
      .filter(Boolean);
    if (labels.length) {
      entries.push({ label: "风格标签", value: labels.join("、") });
    }
  }
  return entries;
});

async function loadWork() {
  if (!Number.isFinite(workId.value) || workId.value <= 0) {
    errorMessage.value = "作品 ID 不合法";
    return;
  }
  loading.value = true;
  errorMessage.value = "";
  try {
    work.value = await worksApi.getWork(workId.value);
    activeImageIndex.value = 0;
  } catch (error) {
    work.value = null;
    errorMessage.value = toUserMessage(error);
  } finally {
    loading.value = false;
  }
}

async function handleSubmitIntention() {
  submitError.value = "";
  if (!isBuyer.value) {
    ElMessage.warning("仅买家账号可提交对接意向");
    return;
  }
  const { payload, error } = buildIntentionPayload(
    {
      message: form.message,
      contactMethod: form.contactMethod,
      contactValue: form.contactValue,
      quantity: form.quantity,
      intendedPrice: form.intendedPrice,
      expectedDeliveryAt: form.expectedDeliveryAt,
    },
    today,
  );
  if (error || !payload) {
    ElMessage.warning(error ?? "表单校验失败");
    return;
  }
  submitting.value = true;
  try {
    submitted.value = await marketApi.createWorkIntention(workId.value, payload);
    ElMessage.success("对接意向已提交，等待传承人处理");
  } catch (error) {
    if (isApiError(error) && error.code === 40902) {
      submitError.value = "您已对该作品提交过待处理的对接意向，请等待传承人处理。";
    } else {
      submitError.value = toUserMessage(error);
    }
  } finally {
    submitting.value = false;
  }
}

function goBrowse() {
  void router.push({ name: "buyer-browse" });
}

function goInterests() {
  void router.push({ name: "interests" });
}

onMounted(() => {
  void loadWork();
});
</script>

<template>
  <div v-loading="loading" class="page-container" data-testid="buyer-detail-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">作品详情与对接意向</h1>
        <p class="page-desc">买家仅可查看已发布作品并提交对接意向；联系方式仅意向参与者与管理员可见。</p>
      </div>
      <div class="flex-row">
        <el-button data-testid="view-interests-button" @click="goInterests">我的对接意向</el-button>
        <el-button @click="goBrowse">返回作品浏览</el-button>
      </div>
    </div>

    <el-alert v-if="errorMessage" type="error" :closable="false" class="mb-16" :title="errorMessage">
      <template #default>
        <el-button size="small" class="mt-8" @click="loadWork">重试</el-button>
      </template>
    </el-alert>

    <template v-if="work">
      <div class="detail-layout">
        <section class="card">
          <div class="gallery-main">
            <el-image
              v-if="currentImage"
              :src="currentImage.original_url || currentImage.thumbnail_url"
              fit="contain"
              class="main-image"
            >
              <template #error>
                <div class="image-fallback">图片加载失败</div>
              </template>
            </el-image>
            <div v-else class="image-fallback">暂无作品图片</div>
          </div>
          <div v-if="images.length > 1" class="thumb-list mt-12">
            <button
              v-for="(image, index) in images"
              :key="image.image_id"
              type="button"
              class="thumb-btn"
              :class="{ active: index === activeImageIndex }"
              @click="activeImageIndex = index"
            >
              <img :src="image.thumbnail_url || image.original_url" :alt="`作品图片 ${index + 1}`" />
              <span v-if="image.is_primary" class="thumb-primary">主图</span>
            </button>
          </div>
        </section>

        <section class="card">
          <div class="flex-between">
            <h2 class="card-title" style="margin: 0">{{ work.title }}</h2>
            <el-tag type="success">已发布</el-tag>
          </div>
          <p class="small muted mt-8">{{ getCraftLabel(work.craft_type) }} / {{ getSubTypeLabel(work.sub_type) }}</p>
          <div class="tag-wrap mt-8">
            <el-tag v-for="tag in work.style_tags" :key="tag" size="small" type="info">
              {{ getStyleLabel(tag) }}
            </el-tag>
          </div>

          <div class="inset-box mt-16">
            <div class="metric-label">价格区间</div>
            <div class="metric-value">{{ formatPriceRange(work.price_min, work.price_max) }}</div>
          </div>

          <div class="mt-16">
            <div class="small muted">传承人</div>
            <div class="mt-8">
              <strong>{{ work.inheritor.display_name }}</strong>
              <el-tag v-if="work.inheritor.is_certified" size="small" type="success" class="ml-8">已认证</el-tag>
            </div>
          </div>

          <div class="mt-16">
            <div class="small muted">作品描述</div>
            <p class="description">{{ work.description || "传承人暂未填写作品描述" }}</p>
          </div>

          <div v-if="summaryEntries.length" class="mt-16">
            <div class="small muted">公开分析摘要</div>
            <div class="grid-2 mt-8">
              <div v-for="entry in summaryEntries" :key="entry.label" class="inset-box">
                <div class="metric-label">{{ entry.label }}</div>
                <div>{{ entry.value }}</div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <section class="card mt-16">
        <h2 class="card-title">提交对接意向</h2>
        <el-alert
          v-if="!isBuyer"
          type="info"
          :closable="false"
          title="仅买家账号可提交对接意向；当前账号可预览作品详情与表单字段。"
        />
        <el-alert
          type="info"
          :closable="false"
          class="mt-12"
          title="联系方式仅对意向参与者与管理员可见，不在公开作品页展示。"
        />

        <div v-if="submitted" class="submitted-box mt-16">
          <el-alert
            type="success"
            :closable="false"
            :title="`对接意向已提交（意向 #${submitted.intention_id}），当前状态：${intentionStatusLabel(submitted.status)}，请等待传承人处理。`"
          />
          <div class="flex-row small mt-12">
            <el-tag type="warning">待处理</el-tag>
            <span>→</span>
            <el-tag type="success">已接受</el-tag>
            <span>/</span>
            <el-tag type="danger">已拒绝</el-tag>
            <span>→</span>
            <el-tag type="info">已关闭</el-tag>
          </div>
          <div class="flex-row mt-12">
            <el-button size="small" @click="submitted = null">继续提交新的意向</el-button>
            <el-button size="small" type="primary" plain data-testid="view-sent-interests" @click="goInterests">
              查看我的对接意向
            </el-button>
          </div>
        </div>

        <el-form v-else label-position="top" class="mt-12">
          <el-form-item label="意向说明（1～1000 字）" required>
            <el-input
              v-model="form.message"
              data-testid="intention-message"
              type="textarea"
              :rows="4"
              maxlength="1000"
              show-word-limit
              placeholder="请说明采购用途、数量、交付期望等"
              :disabled="!isBuyer"
            />
          </el-form-item>

          <div class="grid-2">
            <el-form-item label="联系方式类型" required>
              <el-select v-model="form.contactMethod" style="width: 100%" :disabled="!isBuyer">
                <el-option
                  v-for="item in CONTACT_METHOD_OPTIONS"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="联系方式（1～100 字符）" required>
              <el-input
                v-model="form.contactValue"
                data-testid="intention-contact-value"
                :placeholder="contactPlaceholder"
                maxlength="100"
                :disabled="!isBuyer"
              />
            </el-form-item>
          </div>

          <div class="grid-3">
            <el-form-item label="采购数量（选填，1～100000）">
              <el-input v-model="form.quantity" placeholder="如：1" :disabled="!isBuyer" />
            </el-form-item>
            <el-form-item label="期望单价（元，选填）">
              <el-input v-model="form.intendedPrice" placeholder="如：2600.00" :disabled="!isBuyer" />
            </el-form-item>
            <el-form-item label="期望交付日期（选填）">
              <el-input v-model="form.expectedDeliveryAt" type="date" :min="today" :disabled="!isBuyer" />
            </el-form-item>
          </div>

          <el-alert v-if="submitError" type="error" :closable="false" class="mb-12" :title="submitError" />
          <div class="flex-row">
            <el-button
              type="primary"
              data-testid="submit-intention"
              :loading="submitting"
              :disabled="!isBuyer || work.status !== 'published'"
              @click="handleSubmitIntention"
            >
              提交意向
            </el-button>
            <span v-if="work.status !== 'published'" class="small muted">作品当前不可提交意向</span>
          </div>
        </el-form>
      </section>
    </template>
  </div>
</template>

<style scoped>
.detail-layout {
  display: grid;
  grid-template-columns: 1.1fr 1fr;
  gap: 16px;
}

.detail-layout .card + .card {
  margin-top: 0;
}

.gallery-main {
  display: flex;
  min-height: 380px;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: #f5f7fa;
  border-radius: 8px;
}

.main-image {
  width: 100%;
  height: 380px;
}

.image-fallback {
  display: flex;
  width: 100%;
  height: 100%;
  min-height: 220px;
  align-items: center;
  justify-content: center;
  color: var(--hl-muted);
}

.thumb-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.thumb-btn {
  position: relative;
  width: 68px;
  height: 68px;
  padding: 0;
  overflow: hidden;
  background: #f5f7fa;
  border: 2px solid transparent;
  border-radius: 6px;
  cursor: pointer;
}

.thumb-btn.active {
  border-color: var(--hl-primary);
}

.thumb-btn img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.thumb-primary {
  position: absolute;
  right: 2px;
  bottom: 2px;
  padding: 0 4px;
  color: #fff;
  background: rgb(0 0 0 / 55%);
  border-radius: 3px;
  font-size: 10px;
}

.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.description {
  margin: 6px 0 0;
  white-space: pre-wrap;
}

.ml-8 {
  margin-left: 8px;
}

.submitted-box {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}
</style>
