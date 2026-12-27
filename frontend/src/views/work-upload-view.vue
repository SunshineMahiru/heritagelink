<script setup lang="ts">
import { computed, onUnmounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { worksApi } from "../api/works";
import { toUserMessage } from "../utils/error";
import { formatFileSize } from "../utils/format";
import { compressImageToLimit, MAX_IMAGES, MAX_ORIGINAL_BYTES, validateImageFile } from "../utils/image";
import {
  CRAFT_TYPE_OPTIONS,
  getStyleOptions,
  getSubTypeOptions,
  isSubTypeOfCraft,
  type CraftType,
} from "../utils/taxonomy";

interface UploadItem {
  uid: string;
  name: string;
  previewUrl: string;
  originalSize: number;
  compressedSize: number;
  imageId: number | null;
  status: "compressing" | "uploading" | "uploaded" | "error";
  errorMessage: string;
}

const router = useRouter();
const fileInput = ref<HTMLInputElement | null>(null);
const images = ref<UploadItem[]>([]);
const submitting = ref(false);

const form = reactive({
  title: "",
  description: "",
  craftType: "ceramic" as CraftType,
  subType: "",
  styleTags: [] as string[],
});

const subTypeOptions = computed(() => getSubTypeOptions(form.craftType));
const styleOptions = computed(() => getStyleOptions(form.craftType));

const uploadingCount = computed(
  () => images.value.filter((item) => item.status === "compressing" || item.status === "uploading").length,
);
const uploadedImages = computed(() =>
  images.value.filter((item) => item.status === "uploaded" && item.imageId != null),
);
const canAddMore = computed(() => images.value.length < MAX_IMAGES);
const canSubmit = computed(() => uploadedImages.value.length >= 1 && uploadingCount.value === 0 && !submitting.value);

watch(
  () => form.craftType,
  (craft) => {
    if (form.subType && !isSubTypeOfCraft(craft, form.subType)) {
      form.subType = "";
    }
    const allowed = new Set(getStyleOptions(craft).map((item) => item.value));
    form.styleTags = form.styleTags.filter((tag) => allowed.has(tag));
  },
);

onUnmounted(() => {
  for (const item of images.value) {
    URL.revokeObjectURL(item.previewUrl);
  }
});

function openFilePicker() {
  fileInput.value?.click();
}

function createUid(): string {
  return `img-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function processFile(item: UploadItem, file: File) {
  try {
    item.status = "compressing";
    const compressed = await compressImageToLimit(file);
    item.compressedSize = compressed.size;
    item.status = "uploading";
    const uploaded = await worksApi.uploadImage(compressed, "work");
    item.imageId = uploaded.image_id;
    item.compressedSize = uploaded.file_size || compressed.size;
    item.status = "uploaded";
  } catch (error) {
    item.status = "error";
    item.errorMessage = toUserMessage(error);
  }
}

function handleFilesSelected(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  if (files.length === 0) {
    return;
  }
  const remaining = MAX_IMAGES - images.value.length;
  if (remaining <= 0) {
    ElMessage.warning(`最多上传 ${MAX_IMAGES} 张图片`);
    return;
  }
  const accepted: File[] = [];
  for (const file of files.slice(0, remaining)) {
    const validation = validateImageFile(file);
    if (!validation.ok) {
      ElMessage.warning(validation.error);
      continue;
    }
    accepted.push(file);
  }
  if (files.length > remaining) {
    ElMessage.warning(`最多上传 ${MAX_IMAGES} 张图片，已忽略超出部分`);
  }
  for (const file of accepted) {
    const item: UploadItem = reactive({
      uid: createUid(),
      name: file.name,
      previewUrl: URL.createObjectURL(file),
      originalSize: file.size,
      compressedSize: 0,
      imageId: null,
      status: "compressing",
      errorMessage: "",
    });
    images.value.push(item);
    void processFile(item, file);
  }
}

function removeImage(index: number) {
  const [removed] = images.value.splice(index, 1);
  if (removed) {
    URL.revokeObjectURL(removed.previewUrl);
  }
}

function setPrimary(index: number) {
  if (index <= 0) {
    return;
  }
  const [item] = images.value.splice(index, 1);
  if (item) {
    images.value.unshift(item);
  }
}

function moveImage(index: number, offset: number) {
  const target = index + offset;
  if (target < 0 || target >= images.value.length) {
    return;
  }
  const list = [...images.value];
  const [item] = list.splice(index, 1);
  if (item) {
    list.splice(target, 0, item);
    images.value = list;
  }
}

function validateForm(): string | null {
  const title = form.title.trim();
  if (title.length < 1 || title.length > 200) {
    return "请填写 1～200 字符的作品标题";
  }
  if (form.description.length > 5000) {
    return "作品描述不能超过 5000 字符";
  }
  if (!form.subType || !isSubTypeOfCraft(form.craftType, form.subType)) {
    return "请选择有效的子类";
  }
  if (form.styleTags.length > 5) {
    return "风格标签最多选择 5 项";
  }
  if (uploadedImages.value.length < 1) {
    return "请至少上传 1 张已完成的图片";
  }
  if (uploadedImages.value.length > MAX_IMAGES) {
    return `最多上传 ${MAX_IMAGES} 张图片`;
  }
  if (images.value.some((item) => item.status === "error")) {
    return "存在上传失败的图片，请移除或重新选择";
  }
  return null;
}

async function submitWork(startAnalysis: boolean) {
  const validationError = validateForm();
  if (validationError) {
    ElMessage.warning(validationError);
    return;
  }
  if (uploadingCount.value > 0) {
    ElMessage.warning("图片仍在上传中，请稍候");
    return;
  }
  submitting.value = true;
  try {
    const work = await worksApi.createWork({
      title: form.title.trim(),
      description: form.description.trim() ? form.description.trim() : null,
      craft_type: form.craftType,
      sub_type: form.subType,
      style_tags: [...form.styleTags],
      image_ids: uploadedImages.value.map((item) => item.imageId as number),
    });
    if (!startAnalysis) {
      ElMessage.success("草稿已保存");
      await router.push({ name: "works" });
      return;
    }
    const task = await worksApi.createAnalysisTask(work.id, "draft");
    ElMessage.success("已提交分析，正在跳转到分析报告");
    await router.push({ name: "analysis-report", params: { workId: work.id }, query: { taskId: task.task_id } });
  } catch (error) {
    ElMessage.error(toUserMessage(error));
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="page-container" data-testid="work-upload-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">上传作品</h1>
        <p class="page-desc">请上传 1～9 张作品照片并补充基础信息；首张将作为主图用于工艺分析与热力图生成。</p>
      </div>
      <el-button @click="router.push({ name: 'works' })">返回作品管理</el-button>
    </div>

    <section class="card">
      <div class="flex-between mb-16">
        <div>
          <h2 class="card-title">作品照片</h2>
          <p class="card-subtitle">可通过下方按钮调整顺序与主图，首张即为主图。</p>
        </div>
        <span class="muted small">已添加 {{ images.length }} / {{ MAX_IMAGES }} 张</span>
      </div>

      <input
        ref="fileInput"
        type="file"
        data-testid="work-images-input"
        accept="image/jpeg,image/png,image/webp"
        multiple
        class="file-input"
        @change="handleFilesSelected"
      />

      <div class="upload-grid">
        <div v-for="(item, index) in images" :key="item.uid" class="upload-item" :class="{ primary: index === 0 }">
          <div class="thumb-wrap">
            <img :src="item.previewUrl" :alt="item.name" class="thumb" />
            <el-tag v-if="index === 0" type="primary" size="small" class="primary-badge">主图</el-tag>
            <button type="button" class="remove-btn" title="移除" @click="removeImage(index)">×</button>
          </div>
          <div class="thumb-meta">
            <span class="thumb-name" :title="item.name">{{ item.name }}</span>
            <span v-if="item.status === 'uploaded'" class="small muted">
              已压缩至 {{ formatFileSize(item.compressedSize) }}（原始 {{ formatFileSize(item.originalSize) }}）
            </span>
            <span v-else-if="item.status === 'compressing'" class="small muted">压缩中…</span>
            <span v-else-if="item.status === 'uploading'" class="small muted">上传中…</span>
            <span v-else class="small error-text">{{ item.errorMessage || "上传失败" }}</span>
          </div>
          <div class="thumb-actions">
            <el-button link size="small" :disabled="index === 0" @click="setPrimary(index)">设为主图</el-button>
            <el-button link size="small" :disabled="index === 0" @click="moveImage(index, -1)">前移</el-button>
            <el-button link size="small" :disabled="index === images.length - 1" @click="moveImage(index, 1)">
              后移
            </el-button>
          </div>
        </div>

        <button v-if="canAddMore" type="button" class="upload-add" @click="openFilePicker">
          <span class="plus">+</span>
          <span>添加图片</span>
          <span class="small muted">最多 {{ MAX_IMAGES }} 张</span>
        </button>
      </div>
      <div class="form-help">
        图片格式支持 JPG、PNG、WebP；单张原图不超过
        {{ formatFileSize(MAX_ORIGINAL_BYTES) }}，超出时将无法上传；上传前会自动压缩至 1MB 以内。
      </div>
    </section>

    <section class="card">
      <h2 class="card-title">作品信息</h2>
      <div class="grid-2">
        <div>
          <el-form label-position="top">
            <el-form-item label="作品标题" required>
              <el-input
                v-model="form.title"
                data-testid="work-title-input"
                maxlength="200"
                show-word-limit
                placeholder="请输入作品标题（1～200 个字符）"
              />
            </el-form-item>
            <el-form-item label="工艺类型" required>
              <el-radio-group v-model="form.craftType">
                <el-radio-button v-for="item in CRAFT_TYPE_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="子类" required>
              <el-select
                v-model="form.subType"
                data-testid="work-subtype-select"
                placeholder="请选择子类"
                class="full-width"
              >
                <el-option v-for="item in subTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
              <div class="form-help">
                当前开放青花瓷、粉彩瓷、苏绣、湘绣四类工艺；置信度较低时结果仅供参考（人工确认暂未开放）。
              </div>
            </el-form-item>
            <el-form-item label="风格标签（选填，最多 5 项）">
              <el-checkbox-group v-model="form.styleTags" :max="5">
                <el-checkbox v-for="item in styleOptions" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>
          </el-form>
        </div>
        <div>
          <el-form label-position="top">
            <el-form-item label="作品描述（选填，最多 5000 字）">
              <el-input
                v-model="form.description"
                type="textarea"
                :rows="10"
                maxlength="5000"
                show-word-limit
                placeholder="请介绍作品的题材、工艺特点与创作背景等"
              />
            </el-form-item>
            <el-alert
              class="upload-tip"
              type="info"
              :closable="false"
              title="仅主图用于工艺识别与热力图；保存草稿不启动分析，「保存并提交分析」后开始处理。"
            />
          </el-form>
        </div>
      </div>

      <div class="flex-row mt-20 action-row">
        <el-button :loading="submitting" :disabled="!canSubmit" @click="submitWork(false)">保存草稿</el-button>
        <el-button
          type="primary"
          data-testid="upload-submit-analysis"
          :loading="submitting"
          :disabled="!canSubmit"
          @click="submitWork(true)"
        >
          保存并提交分析
        </el-button>
        <span v-if="uploadingCount > 0" class="small muted">仍有 {{ uploadingCount }} 张图片正在处理…</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.file-input {
  display: none;
}

.upload-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 14px;
}

.upload-item {
  padding: 10px;
  background: #fff;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.upload-item.primary {
  border-color: var(--hl-primary);
  box-shadow: 0 0 0 1px var(--hl-primary) inset;
}

.thumb-wrap {
  position: relative;
  height: 120px;
  overflow: hidden;
  background: #f5f7fa;
  border-radius: 6px;
}

.thumb {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.primary-badge {
  position: absolute;
  top: 6px;
  left: 6px;
}

.remove-btn {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 22px;
  height: 22px;
  color: #fff;
  background: rgb(0 0 0 / 55%);
  border: none;
  border-radius: 50%;
  cursor: pointer;
  line-height: 1;
}

.thumb-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 8px;
}

.thumb-name {
  overflow: hidden;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.thumb-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  margin-top: 6px;
}

.error-text {
  color: var(--hl-danger);
}

.upload-add {
  display: flex;
  min-height: 220px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  color: var(--hl-text-secondary);
  background: #fafcff;
  border: 1px dashed #c0c4cc;
  border-radius: 8px;
  cursor: pointer;
}

.upload-add:hover {
  border-color: var(--hl-primary);
}

.plus {
  font-size: 28px;
  line-height: 1;
}

.full-width {
  width: 100%;
}

.action-row {
  justify-content: flex-end;
}

.form-help {
  max-width: 84ch;
}

.upload-tip :deep(.el-alert__title) {
  line-height: 1.6;
  text-wrap: pretty;
}
</style>
