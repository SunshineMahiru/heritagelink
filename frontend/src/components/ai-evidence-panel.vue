<script setup lang="ts">
import { computed, ref } from "vue";

import type {
  AnalysisResult,
  AnalysisSuggestion,
  AnalysisSuggestionReference,
  MarketMatch,
  PricingSuggestion,
  WorkDetail,
} from "../api/types";
import { isVlDegraded } from "../utils/analysis";
import { formatPercent, formatPrice, formatPriceRange } from "../utils/format";
import { getCraftLabel, getSubTypeLabel } from "../utils/taxonomy";

type AnalysisResultWithExtras = AnalysisResult & {
  model_versions?: Record<string, unknown> | null;
  degraded_reason?: string | null;
  degraded_reasons?: string[] | null;
};

type EvidencePricing = Partial<PricingSuggestion> & {
  formula_version?: string | null;
  input_snapshot?: Record<string, unknown> | null;
  complexity_score?: number | string | null;
};

type ReferenceWithExcerpt = AnalysisSuggestionReference & {
  excerpt?: unknown;
  snippet?: unknown;
  quote?: unknown;
  content?: unknown;
  summary?: unknown;
  text?: unknown;
};

const props = withDefaults(
  defineProps<{
    result: AnalysisResultWithExtras;
    work?: WorkDetail | null;
    originalImageUrl?: string | null;
    heatmapUrl?: string | null;
    pricing?: EvidencePricing | null;
    matches?: MarketMatch[];
    marketDeadline?: string | null;
    marketDisclaimer?: string | null;
    degradedReasons?: string[];
    vlDegraded?: boolean | null;
    anchorId?: string;
    mediaAnchorId?: string;
  }>(),
  {
    work: null,
    originalImageUrl: null,
    heatmapUrl: null,
    pricing: null,
    matches: () => [],
    marketDeadline: null,
    marketDisclaimer: null,
    degradedReasons: () => [],
    vlDegraded: null,
    anchorId: "evidence-panel-anchor",
    mediaAnchorId: "report-media-anchor",
  },
);

const rootRef = ref<HTMLElement | null>(null);

const emit = defineEmits<{
  (event: "focus-citation", key: string): void;
  (event: "focus-media"): void;
}>();

const resolvedOriginalImageUrl = computed(
  () =>
    props.originalImageUrl ?? props.work?.images?.[0]?.original_url ?? props.work?.primary_image?.original_url ?? null,
);
const resolvedHeatmapUrl = computed(() => props.heatmapUrl ?? props.result.grad_cam_urls?.[0] ?? null);

const predictedSubType = computed(() => {
  const code = props.result.sub_type_pred;
  if (!code) {
    return "";
  }
  return getSubTypeLabel(code) === "—" ? code : getSubTypeLabel(code);
});
const subConfidenceText = computed(() => {
  const value = props.result.sub_confidence;
  return typeof value === "number" && Number.isFinite(value) ? formatPercent(value, 1) : "";
});

const rawModelVersions = computed<Record<string, unknown> | null>(() => {
  const extra = props.result as AnalysisResultWithExtras;
  if (extra.model_versions && typeof extra.model_versions === "object" && !Array.isArray(extra.model_versions)) {
    return extra.model_versions;
  }
  if (props.result.model_version && typeof props.result.model_version === "object") {
    return props.result.model_version as Record<string, unknown>;
  }
  return null;
});

function extractVersionValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed.toLowerCase() === "unknown" ? "" : trimmed;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.map(extractVersionValue).filter(Boolean).join(" / ");
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const preferred = record.model ?? record.name ?? record.version ?? record.value;
    const preferredText = extractVersionValue(preferred);
    if (preferredText) {
      return preferredText;
    }
    return Object.values(record).map(extractVersionValue).filter(Boolean).join(" / ");
  }
  return "";
}

const imageModelVersion = computed(() => {
  const raw = rawModelVersions.value;
  if (!raw) {
    return "";
  }
  return extractVersionValue(raw.image ?? raw.classifier);
});
const vlModelVersion = computed(() => {
  const raw = rawModelVersions.value;
  return raw ? extractVersionValue(raw.vl) : "";
});

const resolvedDegradedReasons = computed(() => {
  const reasons = [...(props.degradedReasons ?? [])].map((item) => item.trim()).filter(Boolean);
  const extra = props.result as AnalysisResultWithExtras;
  if (typeof extra.degraded_reason === "string" && extra.degraded_reason.trim()) {
    reasons.push(extra.degraded_reason.trim());
  }
  if (Array.isArray(extra.degraded_reasons)) {
    for (const item of extra.degraded_reasons) {
      if (typeof item === "string" && item.trim()) {
        reasons.push(item.trim());
      }
    }
  }
  return [...new Set(reasons)];
});

const vlIsDegraded = computed(() => {
  if (typeof props.vlDegraded === "boolean") {
    return props.vlDegraded;
  }
  return Boolean(props.result.vl_review && isVlDegraded(props.result.vl_review));
});

const evidenceMetrics = computed(() => {
  const metrics: Array<{ label: string; value: string }> = [];
  if (predictedSubType.value) {
    metrics.push({ label: "预测子类", value: predictedSubType.value });
  }
  if (subConfidenceText.value) {
    metrics.push({ label: "子类置信度", value: subConfidenceText.value });
  }
  if (imageModelVersion.value) {
    metrics.push({ label: "图像模型", value: imageModelVersion.value });
  }
  if (vlModelVersion.value) {
    metrics.push({ label: "视觉模型（VL）", value: vlModelVersion.value });
  }
  return metrics;
});

function asReferenceObject(reference: AnalysisSuggestion["reference"]): ReferenceWithExcerpt | null {
  if (reference && typeof reference === "object" && !Array.isArray(reference)) {
    return reference as ReferenceWithExcerpt;
  }
  return null;
}

function positiveInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value > 0 ? value : null;
}

function refDocId(reference: AnalysisSuggestion["reference"]): number | null {
  const object = asReferenceObject(reference);
  return object ? positiveInt(object.doc_id) : null;
}

function refChunkId(reference: AnalysisSuggestion["reference"]): number | null {
  const object = asReferenceObject(reference);
  return object ? positiveInt(object.chunk_id) : null;
}

function refTitle(reference: AnalysisSuggestion["reference"]): string {
  if (typeof reference === "string" && reference.trim()) {
    return reference.trim();
  }
  const object = asReferenceObject(reference);
  if (!object) {
    return "";
  }
  if (typeof object.title === "string" && object.title.trim()) {
    return object.title.trim();
  }
  const docId = refDocId(object);
  if (docId !== null) {
    return `知识条目 #${docId}`;
  }
  const chunkId = refChunkId(object);
  if (chunkId !== null) {
    return `知识分块 #${chunkId}`;
  }
  return "";
}

function refSource(reference: AnalysisSuggestion["reference"]): string {
  const object = asReferenceObject(reference);
  return object && typeof object.source === "string" ? object.source.trim() : "";
}

function refExcerpt(reference: AnalysisSuggestion["reference"]): string {
  const object = asReferenceObject(reference);
  if (!object) {
    return "";
  }
  for (const key of ["excerpt", "snippet", "quote", "content", "summary", "text"] as const) {
    const value = object[key];
    if (typeof value === "string" && value.trim()) {
      return value;
    }
  }
  return "";
}

function hasReferenceContent(reference: AnalysisSuggestion["reference"]): boolean {
  if (typeof reference === "string") {
    return reference.trim().length > 0;
  }
  const object = asReferenceObject(reference);
  if (!object) {
    return false;
  }
  return Boolean(
    (typeof object.title === "string" && object.title.trim()) ||
    (typeof object.source === "string" && object.source.trim()) ||
    refDocId(object) !== null ||
    refChunkId(object) !== null ||
    refExcerpt(object),
  );
}

function citationKey(reference: AnalysisSuggestion["reference"]): string {
  const chunkId = refChunkId(reference);
  if (chunkId !== null) {
    return `chunk-${chunkId}`;
  }
  const docId = refDocId(reference);
  if (docId !== null) {
    return `doc-${docId}`;
  }
  const title = refTitle(reference);
  return title ? `title-${title}` : "";
}

function clipExcerpt(text: string, maxLength = 96): string {
  const normalized = text.replace(/\s+/g, " ").trim();
  if (normalized.length <= maxLength) {
    return normalized;
  }
  return `${normalized.slice(0, maxLength).trimEnd()}…`;
}

interface EvidenceCitation {
  key: string;
  title: string;
  source: string;
  docId: number | null;
  chunkId: number | null;
  excerpt: string;
}

const citations = computed<EvidenceCitation[]>(() => {
  const byKey = new Map<string, EvidenceCitation>();
  for (const suggestion of props.result.suggestions ?? []) {
    const reference = suggestion.reference;
    if (!hasReferenceContent(reference)) {
      continue;
    }
    const key = citationKey(reference);
    if (!key) {
      continue;
    }
    const excerpt = clipExcerpt(refExcerpt(reference));
    const existing = byKey.get(key);
    if (existing) {
      if (!existing.excerpt && excerpt) {
        existing.excerpt = excerpt;
      }
      continue;
    }
    byKey.set(key, {
      key,
      title: refTitle(reference),
      source: refSource(reference),
      docId: refDocId(reference),
      chunkId: refChunkId(reference),
      excerpt,
    });
  }
  return [...byKey.values()];
});

function hasDisplayValue(value: unknown): value is string | number {
  if (typeof value === "number") {
    return Number.isFinite(value);
  }
  return typeof value === "string" && value.trim().length > 0;
}

const workPriceRangeText = computed(() => {
  const min = props.work?.price_min;
  const max = props.work?.price_max;
  if (!hasDisplayValue(min) && !hasDisplayValue(max)) {
    return "";
  }
  return formatPriceRange(min, max);
});

const formulaVersionText = computed(() => {
  const pricing = props.pricing;
  const topLevel = typeof pricing?.formula_version === "string" ? pricing.formula_version.trim() : "";
  if (topLevel) {
    return topLevel;
  }
  const snapshot = pricing?.input_snapshot;
  const fromSnapshot = snapshot && typeof snapshot.formula_version === "string" ? snapshot.formula_version.trim() : "";
  return fromSnapshot;
});

const pricingMetrics = computed(() => {
  const pricing = props.pricing;
  const metrics: Array<{ label: string; value: string }> = [];
  if (!pricing) {
    if (workPriceRangeText.value) {
      metrics.push({ label: "作品已记录价格区间", value: workPriceRangeText.value });
    }
    return metrics;
  }
  if (hasDisplayValue(pricing.suggested_price)) {
    metrics.push({ label: "建议价", value: formatPrice(pricing.suggested_price) });
  }
  if (hasDisplayValue(pricing.suggested_min) || hasDisplayValue(pricing.suggested_max)) {
    const minText = hasDisplayValue(pricing.suggested_min) ? formatPrice(pricing.suggested_min) : "未提供";
    const maxText = hasDisplayValue(pricing.suggested_max) ? formatPrice(pricing.suggested_max) : "未提供";
    metrics.push({ label: "建议区间", value: `${minText} – ${maxText}` });
  }
  if (metrics.length === 0 && workPriceRangeText.value) {
    metrics.push({ label: "作品已记录价格区间", value: workPriceRangeText.value });
  }
  if (formulaVersionText.value) {
    metrics.push({ label: "公式版本", value: formulaVersionText.value });
  }
  return metrics;
});

const SNAPSHOT_LABELS: Record<string, string> = {
  work_id: "作品编号",
  craft_type: "工艺大类",
  sub_type: "工艺子类",
  material_cost: "材料成本",
  hours_spent: "投入工时",
  hourly_rate: "小时费率",
  hourly_rate_source: "费率来源",
  complexity_score: "复杂度评分",
  margin_rate: "利润率",
  market_sample_count: "行情样本数",
  market_median: "行情中位价",
  data_deadline: "数据截止",
  formula_version: "公式版本",
  pricing_version: "定价版本",
  amount_unit: "金额单位",
  hours_unit: "工时单位",
};

function formatScalar(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "string") {
    return value.trim();
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? String(value) : "";
  }
  if (typeof value === "boolean") {
    return value ? "是" : "否";
  }
  if (Array.isArray(value)) {
    return value.map(formatScalar).filter(Boolean).join("、");
  }
  return "";
}

function formatSnapshotValue(key: string, value: unknown): string {
  const text = formatScalar(value);
  if (!text) {
    return "";
  }
  if (key === "craft_type") {
    return getCraftLabel(text);
  }
  if (key === "sub_type") {
    return getSubTypeLabel(text);
  }
  if (key === "hourly_rate_source") {
    if (text === "platform_default") {
      return "平台默认费率";
    }
    if (text === "user_provided" || text === "request") {
      return "用户提供费率";
    }
  }
  return text;
}

const snapshotEntries = computed(() => {
  const pricing = props.pricing;
  if (!pricing) {
    return [];
  }
  const entries: Array<{ key: string; label: string; value: string }> = [];
  const seen = new Set<string>();
  const pushEntry = (key: string, value: unknown): void => {
    if (seen.has(key) || key === "formula_version") {
      return;
    }
    const text = formatSnapshotValue(key, value);
    if (!text) {
      return;
    }
    seen.add(key);
    entries.push({ key, label: SNAPSHOT_LABELS[key] ?? key, value: text });
  };
  const snapshot = pricing.input_snapshot;
  if (snapshot && typeof snapshot === "object" && !Array.isArray(snapshot)) {
    for (const [key, value] of Object.entries(snapshot)) {
      pushEntry(key, value);
    }
  }
  for (const key of ["material_cost", "hours_spent", "hourly_rate", "complexity_score"] as const) {
    const value = pricing[key];
    if (value !== undefined && value !== null) {
      pushEntry(key, value);
    }
  }
  return entries;
});

const pricingLogicText = computed(() => {
  const logic = props.pricing?.pricing_logic;
  return typeof logic === "string" ? logic.trim() : "";
});

const pricingLimitations = computed(() => {
  const list = props.pricing?.limitations;
  if (!Array.isArray(list)) {
    return [];
  }
  return list.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
});

const factorItems = computed(() => {
  const factors = props.pricing?.factors;
  if (!Array.isArray(factors)) {
    return [];
  }
  return factors
    .map((item) => {
      if (!item || typeof item !== "object") {
        return "";
      }
      const factor = typeof item.factor === "string" ? item.factor.trim() : "";
      const impact = typeof item.impact === "string" ? item.impact.trim() : "";
      const weight = typeof item.weight === "number" && Number.isFinite(item.weight) ? `权重 ${item.weight}` : "";
      if (!factor && !impact && !weight) {
        return "";
      }
      const head = [factor, weight].filter(Boolean).join(" · ");
      return [head, impact].filter(Boolean).join("：");
    })
    .filter(Boolean);
});

const resolvedDeadline = computed(() => {
  if (typeof props.marketDeadline === "string" && props.marketDeadline.trim()) {
    return props.marketDeadline.trim();
  }
  const pricingDeadline = props.pricing?.data_deadline;
  if (typeof pricingDeadline === "string" && pricingDeadline.trim()) {
    return pricingDeadline.trim();
  }
  const matchDeadline = props.matches?.[0]?.data_deadline;
  return typeof matchDeadline === "string" ? matchDeadline.trim() : "";
});

const resolvedDisclaimer = computed(() => {
  if (typeof props.marketDisclaimer === "string" && props.marketDisclaimer.trim()) {
    return props.marketDisclaimer.trim();
  }
  const pricingDisclaimer = props.pricing?.disclaimer;
  return typeof pricingDisclaimer === "string" ? pricingDisclaimer.trim() : "";
});

const visibleMatches = computed(() => (Array.isArray(props.matches) ? props.matches.slice(0, 3) : []));

function formatMatchScore(score: number): string {
  return typeof score === "number" && Number.isFinite(score) ? formatPercent(score, 0) : "";
}

function smoothScrollTo(target: Element | null): void {
  if (!target) {
    return;
  }
  const element = target as HTMLElement;
  if (typeof element.scrollIntoView === "function") {
    element.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function escapeSelectorValue(value: string): string {
  return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

function scrollSearchRoot(): Element | Document | null {
  if (typeof document === "undefined") {
    return null;
  }
  return rootRef.value?.closest('[data-testid="analysis-report-root"]') ?? document;
}

function handleMediaJump(): void {
  emit("focus-media");
  const scope = scrollSearchRoot();
  if (!scope) {
    return;
  }
  const target = scope.querySelector(`[id="${escapeSelectorValue(props.mediaAnchorId)}"]`);
  smoothScrollTo(target);
}

function handleCitationJump(key: string): void {
  emit("focus-citation", key);
  const scope = scrollSearchRoot();
  if (!scope) {
    return;
  }
  smoothScrollTo(scope.querySelector(`[data-citation-key="${escapeSelectorValue(key)}"]`));
}
</script>

<template>
  <section :id="anchorId" ref="rootRef" class="card ai-evidence-panel" data-testid="ai-evidence-panel">
    <header class="evidence-head">
      <div>
        <p class="evidence-eyebrow">三证合一 · 报告依据索引</p>
        <h2 class="card-title evidence-title">三证依据</h2>
        <p class="card-subtitle evidence-subtitle">
          图 · 文 · 公式/市场：三类可核对依据集中呈现，点击条目可定位到对应证据。
        </p>
      </div>
      <span class="evidence-kicker">证据聚合面板</span>
    </header>

    <div class="evidence-grid">
      <article class="evidence-block evidence-block--image" data-testid="evidence-image-algorithm">
        <div class="evidence-block-head">
          <span class="evidence-index">01</span>
          <div>
            <h3 class="evidence-block-title">图像与算法依据</h3>
            <p class="evidence-block-desc">模型看到的图像、分类与版本来源</p>
          </div>
        </div>

        <div v-if="resolvedOriginalImageUrl || resolvedHeatmapUrl" class="evidence-media-row">
          <button
            v-if="resolvedOriginalImageUrl"
            type="button"
            class="evidence-media-thumb"
            data-testid="evidence-media-original"
            @click="handleMediaJump"
          >
            <img :src="resolvedOriginalImageUrl" alt="作品主图" />
            <span>主图</span>
          </button>
          <button
            v-if="resolvedHeatmapUrl"
            type="button"
            class="evidence-media-thumb"
            data-testid="evidence-media-heatmap"
            @click="handleMediaJump"
          >
            <img :src="resolvedHeatmapUrl" alt="Grad-CAM 热力图" />
            <span>Grad-CAM 热力图</span>
          </button>
        </div>

        <dl v-if="evidenceMetrics.length" class="evidence-metrics">
          <div v-for="metric in evidenceMetrics" :key="metric.label" class="evidence-metric">
            <dt>{{ metric.label }}</dt>
            <dd>{{ metric.value }}</dd>
          </div>
        </dl>
        <p v-else-if="!resolvedOriginalImageUrl && !resolvedHeatmapUrl" class="evidence-empty">
          当前报告未返回可展示的图像与算法字段
        </p>

        <div v-if="vlIsDegraded || resolvedDegradedReasons.length" class="evidence-degraded">
          <div class="evidence-badges">
            <span v-if="vlIsDegraded" class="evidence-badge" data-testid="evidence-degraded-badge">
              VL 评价已降级
            </span>
            <span v-if="resolvedDegradedReasons.length" class="evidence-badge">存在降级标记</span>
          </div>
          <ul v-if="resolvedDegradedReasons.length" class="evidence-reason-list">
            <li v-for="(reason, index) in resolvedDegradedReasons" :key="index">{{ reason }}</li>
          </ul>
        </div>
      </article>

      <article class="evidence-block evidence-block--knowledge" data-testid="evidence-knowledge">
        <div class="evidence-block-head">
          <span class="evidence-index">02</span>
          <div>
            <h3 class="evidence-block-title">知识与文献依据</h3>
            <p class="evidence-block-desc">报告建议引用的知识条目与原文摘录</p>
          </div>
        </div>

        <div v-if="citations.length" class="evidence-citation-list">
          <div v-for="citation in citations" :key="citation.key" class="evidence-citation-item">
            <div class="evidence-citation-head">
              <strong class="evidence-citation-title">{{ citation.title || "未命名引用" }}</strong>
              <span v-if="citation.source" class="evidence-citation-source">{{ citation.source }}</span>
            </div>
            <p v-if="citation.excerpt" class="evidence-excerpt">{{ citation.excerpt }}</p>
            <p v-else class="evidence-excerpt evidence-excerpt--empty">引用未返回摘录片段，可查看原引用卡核对</p>
            <div class="evidence-citation-foot">
              <div class="evidence-ids">
                <span v-if="citation.docId !== null" class="mono-id">知识条目编号：{{ citation.docId }}</span>
                <span v-if="citation.chunkId !== null" class="mono-id">分块编号：{{ citation.chunkId }}</span>
              </div>
              <button
                type="button"
                class="evidence-citation-jump"
                data-testid="evidence-citation-jump"
                @click="handleCitationJump(citation.key)"
              >
                查看原引用卡
              </button>
            </div>
          </div>
        </div>
        <p v-else class="evidence-empty">本次报告未附带知识库引用</p>
      </article>

      <article class="evidence-block evidence-block--pricing" data-testid="evidence-pricing-market">
        <div class="evidence-block-head">
          <span class="evidence-index">03</span>
          <div>
            <h3 class="evidence-block-title">定价公式与市场依据</h3>
            <p class="evidence-block-desc">真实价格、计算输入与买家匹配</p>
          </div>
        </div>

        <dl v-if="pricingMetrics.length" class="evidence-metrics">
          <div v-for="metric in pricingMetrics" :key="metric.label" class="evidence-metric">
            <dt>{{ metric.label }}</dt>
            <dd>{{ metric.value }}</dd>
          </div>
        </dl>

        <div v-if="snapshotEntries.length" class="evidence-snapshot">
          <h4 class="evidence-subhead">输入快照</h4>
          <dl class="evidence-snapshot-grid">
            <div v-for="entry in snapshotEntries" :key="entry.key" class="evidence-snapshot-item">
              <dt>{{ entry.label }}</dt>
              <dd>{{ entry.value }}</dd>
            </div>
          </dl>
        </div>

        <div v-if="pricingLogicText || factorItems.length || pricingLimitations.length" class="evidence-logic">
          <h4 class="evidence-subhead">定价逻辑与因素</h4>
          <p v-if="pricingLogicText" class="evidence-logic-text">{{ pricingLogicText }}</p>
          <ul v-if="factorItems.length" class="evidence-factor-list">
            <li v-for="(factor, index) in factorItems" :key="index">{{ factor }}</li>
          </ul>
          <p v-if="pricingLimitations.length" class="evidence-limitations">
            计算限制：{{ pricingLimitations.join("；") }}
          </p>
        </div>

        <div v-if="resolvedDeadline || resolvedDisclaimer" class="evidence-market-meta">
          <p v-if="resolvedDeadline">数据截止：{{ resolvedDeadline }}</p>
          <p v-if="resolvedDisclaimer">非实时行情声明：{{ resolvedDisclaimer }}</p>
        </div>

        <p v-if="!pricing" class="evidence-note">
          当前报告页未加载定价建议公式与行情参数，成本、工时、费率与行情声明请在“市场匹配与定价”页查看。
        </p>

        <div class="evidence-matches">
          <h4 class="evidence-subhead">买家匹配依据</h4>
          <ul v-if="visibleMatches.length" class="evidence-match-list">
            <li v-for="match in visibleMatches" :key="match.match_id" class="evidence-match-item">
              <div class="evidence-match-head">
                <strong>{{ match.buyer.display_name }}</strong>
                <span v-if="match.buyer.company_name" class="evidence-match-company">{{
                  match.buyer.company_name
                }}</span>
                <span v-if="formatMatchScore(match.match_score)" class="evidence-match-score">
                  匹配度 {{ formatMatchScore(match.match_score) }}
                </span>
              </div>
              <p v-if="match.match_reason" class="evidence-match-reason">{{ match.match_reason }}</p>
            </li>
          </ul>
          <p v-else class="evidence-empty">当前暂无生成买家匹配记录，定价依据见上方成本与行情参数</p>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.ai-evidence-panel {
  scroll-margin-top: 96px;
  padding: 20px 24px 22px;
  background: linear-gradient(135deg, rgba(232, 239, 244, 0.42), transparent 46%), var(--hl-card-bg);
  border-color: var(--hl-border);
}

.evidence-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 18px;
  margin-bottom: 16px;
}

.evidence-eyebrow {
  margin: 0 0 4px;
  color: var(--hl-primary);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.12em;
}

.evidence-title {
  margin: 0;
  font-family: var(--font-serif);
  letter-spacing: 0.04em;
}

.evidence-subtitle {
  margin-top: 4px;
  line-height: 1.55;
}

.evidence-kicker {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  color: var(--hl-primary);
  background: var(--hl-primary-soft);
  border: 1px solid var(--hl-border);
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}

.evidence-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.evidence-block {
  min-width: 0;
  padding: 14px 15px 15px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
  overflow-wrap: anywhere;
}

.evidence-block--image {
  border-top: 2px solid var(--hl-primary);
}

.evidence-block--knowledge {
  border-top: 2px solid var(--hl-vermilion);
}

.evidence-block--pricing {
  border-top: 2px solid var(--hl-celadon);
}

.evidence-block-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 12px;
}

.evidence-index {
  display: inline-flex;
  width: 26px;
  height: 26px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  color: #fff;
  background: var(--hl-primary);
  border-radius: 7px;
  font-family: Georgia, serif;
  font-size: 12px;
  font-weight: 700;
}

.evidence-block--knowledge .evidence-index {
  background: var(--hl-vermilion);
}

.evidence-block--pricing .evidence-index {
  background: var(--hl-celadon);
}

.evidence-block-title {
  margin: 0;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.4;
}

.evidence-block-desc {
  margin: 2px 0 0;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.5;
}

.evidence-media-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.evidence-media-thumb {
  display: inline-flex;
  min-width: 0;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 4px;
  color: var(--hl-text-secondary);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-family: inherit;
  font-size: 11px;
  line-height: 1.4;
  cursor: pointer;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.evidence-media-thumb:hover,
.evidence-media-thumb:focus-visible {
  border-color: var(--hl-primary);
  box-shadow: 0 2px 8px rgba(31, 61, 92, 0.12);
  outline: none;
}

.evidence-media-thumb img {
  display: block;
  width: 78px;
  height: 58px;
  object-fit: cover;
  border-radius: 5px;
}

.evidence-metrics {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin: 0;
}

.evidence-metric,
.evidence-snapshot-item {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 10px;
}

.evidence-metric dt,
.evidence-snapshot-item dt {
  flex: 0 0 auto;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
}

.evidence-metric dd,
.evidence-snapshot-item dd {
  min-width: 0;
  margin: 0;
  color: var(--hl-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
  text-align: right;
  overflow-wrap: anywhere;
}

.evidence-degraded {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--hl-border);
}

.evidence-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.evidence-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  color: var(--hl-warning);
  background: #fbf3e5;
  border: 1px solid #ecd7b4;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.evidence-reason-list,
.evidence-factor-list {
  margin: 7px 0 0;
  padding-left: 1.2em;
  color: var(--hl-text-secondary);
  font-size: 11.5px;
  line-height: 1.55;
}

.evidence-reason-list li + li,
.evidence-factor-list li + li {
  margin-top: 3px;
}

.evidence-citation-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.evidence-citation-item {
  padding: 10px 11px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.evidence-citation-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.evidence-citation-title {
  color: var(--hl-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.evidence-citation-source {
  color: var(--hl-muted-strong);
  font-size: 11px;
  line-height: 1.45;
}

.evidence-excerpt {
  margin: 6px 0 0;
  color: var(--hl-text-secondary);
  font-size: 11.5px;
  line-height: 1.6;
}

.evidence-excerpt--empty {
  color: var(--hl-muted);
  font-style: italic;
}

.evidence-citation-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
  margin-top: 8px;
}

.evidence-ids {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 9px;
  font-size: 11px;
}

.evidence-citation-jump {
  flex: 0 0 auto;
  padding: 3px 9px;
  color: var(--hl-primary);
  background: var(--hl-primary-soft);
  border: 1px solid var(--hl-border);
  border-radius: 6px;
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease;
}

.evidence-citation-jump:hover,
.evidence-citation-jump:focus-visible {
  background: var(--hl-card-bg);
  border-color: var(--hl-primary);
  outline: none;
}

.evidence-subhead {
  margin: 12px 0 6px;
  color: var(--hl-text-secondary);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.evidence-snapshot-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
  margin: 0;
}

.evidence-snapshot-item {
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  padding: 6px 8px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 6px;
}

.evidence-snapshot-item dd {
  text-align: left;
}

.evidence-logic {
  margin-top: 10px;
}

.evidence-logic-text {
  margin: 0;
  color: var(--hl-text-secondary);
  font-size: 11.5px;
  line-height: 1.6;
}

.evidence-limitations {
  margin: 6px 0 0;
  color: var(--hl-muted-strong);
  font-size: 11px;
  line-height: 1.5;
}

.evidence-market-meta {
  margin-top: 10px;
  padding: 8px 10px;
  color: var(--hl-text-secondary);
  background: var(--hl-card-bg);
  border-left: 2px solid var(--hl-celadon);
  border-radius: 0 6px 6px 0;
  font-size: 11.5px;
  line-height: 1.55;
}

.evidence-market-meta p,
.evidence-note {
  margin: 0;
}

.evidence-market-meta p + p {
  margin-top: 3px;
}

.evidence-note {
  margin-top: 10px;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.55;
}

.evidence-matches {
  margin-top: 10px;
  padding-top: 2px;
  border-top: 1px dashed var(--hl-border);
}

.evidence-match-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.evidence-match-item {
  padding: 8px 10px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 7px;
}

.evidence-match-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
}

.evidence-match-head strong {
  color: var(--hl-text);
  font-size: 12.5px;
}

.evidence-match-company {
  color: var(--hl-muted-strong);
  font-size: 11px;
}

.evidence-match-score {
  margin-left: auto;
  color: var(--hl-celadon);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.evidence-match-reason {
  margin: 4px 0 0;
  color: var(--hl-text-secondary);
  font-size: 11.5px;
  line-height: 1.55;
}

.evidence-empty {
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
  line-height: 1.6;
}

@media (max-width: 960px) {
  .evidence-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
