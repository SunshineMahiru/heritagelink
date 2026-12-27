<script setup lang="ts">
import { computed } from "vue";

import { extractVlDimensions, type VlReviewLike } from "../utils/analysis";

const props = withDefaults(
  defineProps<{
    review?: VlReviewLike | null;
    isDegraded?: boolean;
    size?: number;
  }>(),
  {
    review: null,
    isDegraded: false,
    size: 260,
  },
);

const RADAR_MIN = 1;
const RADAR_MAX = 5;
const CENTER = 130;
const RADIUS = 92;

const dimensions = computed(() => {
  if (props.isDegraded) {
    return null;
  }
  return extractVlDimensions(props.review);
});

const degraded = computed(() => dimensions.value === null);

const axes = computed(() => {
  if (!dimensions.value) {
    return [];
  }
  return dimensions.value.map((dim, index) => {
    const angle = ((-90 + index * 72) * Math.PI) / 180;
    return {
      ...dim,
      angle,
      labelX: CENTER + Math.cos(angle) * (RADIUS + 24),
      labelY: CENTER + Math.sin(angle) * (RADIUS + 24),
      x: CENTER + Math.cos(angle) * RADIUS,
      y: CENTER + Math.sin(angle) * RADIUS,
    };
  });
});

const valuePoints = computed(() => {
  if (!dimensions.value) {
    return "";
  }
  return dimensions.value
    .map((dim, index) => {
      const angle = ((-90 + index * 72) * Math.PI) / 180;
      const ratio = (Math.min(Math.max(dim.score, RADAR_MIN), RADAR_MAX) - RADAR_MIN) / (RADAR_MAX - RADAR_MIN);
      const radius = Math.max(ratio, 0.05) * RADIUS;
      return `${(CENTER + Math.cos(angle) * radius).toFixed(1)},${(CENTER + Math.sin(angle) * radius).toFixed(1)}`;
    })
    .join(" ");
});

const gridRings = [0.33, 0.66, 1].map((ratio) => ({
  ratio,
  points: Array.from({ length: 5 })
    .map((_, index) => {
      const angle = ((-90 + index * 72) * Math.PI) / 180;
      return `${(CENTER + Math.cos(angle) * RADIUS * ratio).toFixed(1)},${(
        CENTER +
        Math.sin(angle) * RADIUS * ratio
      ).toFixed(1)}`;
    })
    .join(" "),
}));
</script>

<template>
  <div class="vl-radar" data-testid="vl-radar">
    <div v-if="degraded" class="placeholder-box" data-testid="vl-radar-degraded">
      <div>
        <strong>VL 评价已降级 / 暂无数据</strong>
        <p class="small">未取得完整五维工艺评价，本区域不展示虚构评分。</p>
      </div>
    </div>

    <template v-else>
      <svg :viewBox="`0 0 260 260`" :width="size" :height="size" role="img" aria-label="VL 五维工艺评价雷达图">
        <polygon
          v-for="ring in gridRings"
          :key="ring.ratio"
          :points="ring.points"
          class="radar-grid"
          fill="none"
          stroke-width="1"
        />
        <line
          v-for="axis in axes"
          :key="axis.key"
          :x1="CENTER"
          :y1="CENTER"
          :x2="axis.x"
          :y2="axis.y"
          class="radar-grid"
          stroke-width="1"
        />
        <polygon :points="valuePoints" class="radar-value" stroke-width="2" />
        <circle v-for="axis in axes" :key="`${axis.key}-point`" :cx="axis.x" :cy="axis.y" r="2" class="radar-point" />
        <text
          v-for="axis in axes"
          :key="`${axis.key}-label`"
          :x="axis.labelX"
          :y="axis.labelY"
          text-anchor="middle"
          dominant-baseline="middle"
          font-size="11"
          class="radar-label"
        >
          {{ axis.label }}
        </text>
      </svg>

      <ul class="dimension-list">
        <li v-for="dim in dimensions ?? []" :key="dim.key" class="dimension-item">
          <div class="flex-between">
            <strong>{{ dim.label }}</strong>
            <span class="score">{{ dim.score }} / 5</span>
          </div>
          <p class="small muted">{{ dim.reason || "未提供评分依据" }}</p>
        </li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.vl-radar {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.vl-radar svg {
  max-width: 100%;
}

.radar-grid {
  stroke: var(--hl-border);
}

.radar-value {
  fill: rgba(31, 61, 92, 0.16);
  stroke: var(--hl-primary);
}

.radar-point {
  fill: var(--hl-primary);
}

.radar-label {
  fill: var(--hl-text-secondary);
}

.dimension-list {
  width: 100%;
  margin: 0;
  padding: 0;
  list-style: none;
}

.dimension-item {
  padding: 8px 0;
  border-top: 1px solid var(--hl-border);
}

.dimension-item p {
  margin: 4px 0 0;
}

.score {
  color: var(--hl-primary);
  font-weight: 600;
}
</style>
