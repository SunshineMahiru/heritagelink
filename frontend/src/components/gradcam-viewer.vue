<script setup lang="ts">
import { computed, ref } from "vue";

type GradCamMode = "heat" | "origin" | "compare";

const props = withDefaults(
  defineProps<{
    originalUrl?: string | null;
    heatmapUrl?: string | null;
    imageAlt?: string;
  }>(),
  {
    originalUrl: null,
    heatmapUrl: null,
    imageAlt: "作品主图",
  },
);

const mode = ref<GradCamMode>("heat");

const hasHeatmap = computed(() => Boolean(props.heatmapUrl));
const hasOriginal = computed(() => Boolean(props.originalUrl));

const tabs: { value: GradCamMode; label: string }[] = [
  { value: "heat", label: "热力图叠加" },
  { value: "origin", label: "原图" },
  { value: "compare", label: "并排对比" },
];
</script>

<template>
  <div class="gradcam-viewer" data-testid="gradcam-viewer">
    <div v-if="hasHeatmap" class="gradcam-tabs" role="tablist" aria-label="Grad-CAM 视图切换">
      <button
        v-for="tab in tabs"
        :key="tab.value"
        type="button"
        role="tab"
        class="gradcam-tab"
        :class="{ active: mode === tab.value }"
        :aria-selected="mode === tab.value"
        @click="mode = tab.value"
      >
        {{ tab.label }}
      </button>
    </div>

    <div v-if="!hasHeatmap" class="placeholder-box" data-testid="gradcam-degraded">
      <div>
        <strong>热力图不可用（降级）</strong>
        <p class="small">模型未返回 Grad-CAM 热力图，本区域不展示虚构热力图或数值。</p>
      </div>
    </div>

    <template v-else>
      <div v-if="mode === 'heat'" class="gradcam-stage" data-testid="gradcam-stage-heat">
        <div v-if="hasOriginal" class="overlay-wrapper">
          <img :src="originalUrl ?? ''" :alt="`${imageAlt}原图`" class="stage-image" />
          <img :src="heatmapUrl ?? ''" alt="Grad-CAM 热力图叠加" class="stage-image overlay-heatmap" />
        </div>
        <img v-else :src="heatmapUrl ?? ''" alt="Grad-CAM 热力图叠加" class="stage-image" />
      </div>

      <div v-else-if="mode === 'origin'" class="gradcam-stage" data-testid="gradcam-stage-origin">
        <img v-if="hasOriginal" :src="originalUrl ?? ''" :alt="imageAlt" class="stage-image" />
        <div v-else class="placeholder-box">暂无主图原图</div>
      </div>

      <div v-else class="gradcam-compare" data-testid="gradcam-stage-compare">
        <div class="compare-panel">
          <img v-if="hasOriginal" :src="originalUrl ?? ''" :alt="`${imageAlt}原图`" class="stage-image" />
          <div v-else class="placeholder-box">暂无主图原图</div>
          <span class="compare-caption">原图</span>
        </div>
        <div class="compare-panel">
          <img :src="heatmapUrl ?? ''" alt="Grad-CAM 热力图" class="stage-image" />
          <span class="compare-caption">热力图</span>
        </div>
      </div>

      <p class="small muted gradcam-note">
        热力图仅针对主图生成；红色区域表示模型关注度较高的区域，不用于判定真伪、年代或作者。
      </p>
    </template>
  </div>
</template>

<style scoped>
.gradcam-tabs {
  display: inline-flex;
  padding: 3px;
  margin-bottom: 12px;
  background: #f0f2f5;
  border-radius: 8px;
}

.gradcam-tab {
  padding: 5px 14px;
  color: var(--hl-text-secondary);
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}

.gradcam-tab.active {
  color: var(--hl-primary);
  background: #fff;
  box-shadow: 0 1px 3px rgb(0 0 0 / 8%);
  font-weight: 600;
}

.gradcam-stage {
  display: flex;
  height: 340px;
  min-height: 340px;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: #1f2937;
  border-radius: 8px;
}

.overlay-wrapper {
  position: relative;
  display: flex;
  max-width: 100%;
  max-height: 100%;
  align-items: center;
  justify-content: center;
}

.stage-image {
  display: block;
  max-width: 100%;
  max-height: 340px;
  object-fit: contain;
}

.overlay-heatmap {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  mix-blend-mode: screen;
  opacity: 0.75;
}

.gradcam-compare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  height: 340px;
}

.compare-panel {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 8px;
  overflow: hidden;
  background: #1f2937;
  border-radius: 8px;
}

.compare-panel .stage-image {
  max-height: calc(100% - 28px);
}

.compare-caption {
  color: #fff;
  font-size: 12px;
}

.gradcam-note {
  margin: 10px 0 0;
}
</style>
