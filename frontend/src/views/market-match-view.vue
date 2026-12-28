<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { marketApi } from "../api/market";
import { worksApi } from "../api/works";
import type { MarketMatch, MarketTrend, PricingSuggestion, WorkDetail } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { toUserMessage } from "../utils/error";
import { formatDateTime, formatPercent, formatPrice } from "../utils/format";
import { isValidDecimalMoney, isValidPriceRange } from "../utils/publish";
import { getCraftLabel, getBuyerTypeLabel, getStyleLabel, getSubTypeLabel } from "../utils/taxonomy";
import { getWorkStatusMeta } from "../utils/status";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const workId = computed(() => Number(route.params.workId));
const isAdmin = computed(() => auth.user?.role === "admin");

const work = ref<WorkDetail | null>(null);
const trend = ref<MarketTrend | null>(null);
const matches = ref<MarketMatch[]>([]);
const pricing = ref<PricingSuggestion | null>(null);
const confirmationId = ref<number | null>(null);

const loading = ref(false);
const pricingLoading = ref(false);
const confirming = ref(false);
const trendError = ref("");
const matchesError = ref("");
const pricingError = ref("");
const confirmError = ref("");

const pricingForm = reactive({
  materialCost: "",
  hoursSpent: "",
  hourlyRate: "",
  complexityScore: "",
});

const confirmForm = reactive({
  priceMin: "",
  priceMax: "",
  note: "",
});

const dataDeadline = computed(
  () => trend.value?.data_deadline || matches.value[0]?.data_deadline || pricing.value?.data_deadline || "—",
);
const canEnter = computed(() => {
  if (!work.value) {
    return false;
  }
  return ["analyzed", "matched", "published", "archived"].includes(work.value.status);
});
const trendEmpty = computed(() => {
  if (!trend.value) {
    return true;
  }
  return trend.value.sample_count === 0 || (!trend.value.price_range.min && !trend.value.price_range.max);
});
const adminReferencePrice = computed(() => {
  const currentWork = work.value;
  if (!currentWork) {
    return "—";
  }
  const min = typeof currentWork.price_min === "string" ? currentWork.price_min.trim() : "";
  const max = typeof currentWork.price_max === "string" ? currentWork.price_max.trim() : "";
  if (!min && !max) {
    return "—";
  }
  if (min && max) {
    return `${formatPrice(min)} – ${formatPrice(max)}`;
  }
  return min ? `${formatPrice(min)} 起` : `至 ${formatPrice(max)}`;
});

async function loadWork() {
  if (!Number.isFinite(workId.value) || workId.value <= 0) {
    trendError.value = "作品 ID 不合法";
    return;
  }
  try {
    work.value = await worksApi.getWork(workId.value);
  } catch (error) {
    trendError.value = toUserMessage(error);
  }
}

async function loadTrend() {
  if (!work.value) {
    return;
  }
  trendError.value = "";
  try {
    trend.value = await marketApi.getTrends({
      craft_type: work.value.craft_type,
      sub_type: work.value.sub_type ?? undefined,
      time_range: "6m",
    });
  } catch (error) {
    trend.value = null;
    trendError.value = toUserMessage(error);
  }
}

async function loadMatches() {
  matchesError.value = "";
  try {
    const result = await marketApi.getMatches(workId.value, { page: 1, page_size: 10 });
    matches.value = result.items ?? [];
  } catch (error) {
    matches.value = [];
    matchesError.value = toUserMessage(error);
  }
}

async function initialize() {
  loading.value = true;
  await loadWork();
  if (work.value && canEnter.value) {
    await Promise.all([loadTrend(), loadMatches()]);
  }
  loading.value = false;
}

async function handleCreatePricing() {
  if (isAdmin.value) {
    return;
  }
  const materialCost = pricingForm.materialCost.trim();
  if (!isValidDecimalMoney(materialCost)) {
    ElMessage.warning("请填写有效的材料成本（非负金额，最多两位小数）");
    return;
  }
  const hours = Number(pricingForm.hoursSpent);
  if (pricingForm.hoursSpent.trim() === "" || !Number.isFinite(hours) || hours < 0 || hours > 100000) {
    ElMessage.warning("请填写有效的已投入工时（0～100000 小时）");
    return;
  }
  const hourlyRate = pricingForm.hourlyRate.trim();
  if (hourlyRate !== "" && !isValidDecimalMoney(hourlyRate)) {
    ElMessage.warning("小时工资需为非负金额，最多两位小数");
    return;
  }
  let complexityScore: number | null = null;
  if (pricingForm.complexityScore.trim() !== "") {
    const parsed = Number(pricingForm.complexityScore);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > 100) {
      ElMessage.warning("复杂度评分需在 0～100 之间");
      return;
    }
    complexityScore = parsed;
  }

  pricingLoading.value = true;
  pricingError.value = "";
  try {
    const payload: Parameters<typeof marketApi.createPricing>[0] = {
      work_id: workId.value,
      material_cost: materialCost,
      hours_spent: hours,
    };
    if (hourlyRate !== "") {
      payload.hourly_rate = hourlyRate;
    }
    if (complexityScore !== null) {
      payload.complexity_score = complexityScore;
    }
    pricing.value = await marketApi.createPricing(payload);
    confirmForm.priceMin = pricing.value.suggested_min;
    confirmForm.priceMax = pricing.value.suggested_max;
    confirmForm.note = "";
    ElMessage.success("已生成定价建议，请核对后确认定价区间");
  } catch (error) {
    pricing.value = null;
    pricingError.value = toUserMessage(error);
  } finally {
    pricingLoading.value = false;
  }
}

async function handleConfirmPricing() {
  if (isAdmin.value || !pricing.value) {
    return;
  }
  const priceMin = confirmForm.priceMin.trim();
  const priceMax = confirmForm.priceMax.trim();
  if (!isValidPriceRange(priceMin, priceMax)) {
    ElMessage.warning("确认价格区间不合法：最低价不得高于最高价，金额最多两位小数");
    return;
  }
  if (confirmForm.note.length > 1000) {
    ElMessage.warning("备注不能超过 1000 字符");
    return;
  }
  confirming.value = true;
  confirmError.value = "";
  try {
    const result = await marketApi.confirmPricing(pricing.value.pricing_id, {
      price_min: priceMin,
      price_max: priceMax,
      note: confirmForm.note.trim() || null,
      expected_work_status: "analyzed",
    });
    confirmationId.value = result.pricing_confirmation_id;
    work.value = result.work;
    ElMessage.success("定价已确认，作品状态更新为已定价（matched）");
  } catch (error) {
    confirmError.value = toUserMessage(error);
  } finally {
    confirming.value = false;
  }
}

function goReport() {
  void router.push({ name: "analysis-report", params: { workId: workId.value } });
}

function goPublish() {
  void router.push({ name: "copy-publish", params: { workId: workId.value } });
}

onMounted(() => {
  void initialize();
});
</script>

<template>
  <div v-loading="loading" class="page-container" data-testid="market-match-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">市场匹配与定价确认</h1>
        <p v-if="work" class="page-desc">
          {{ work.title }} · 状态：<el-tag :type="getWorkStatusMeta(work.status).tagType" size="small">{{
            getWorkStatusMeta(work.status).label
          }}</el-tag>
        </p>
      </div>
      <div class="flex-row">
        <el-button @click="goReport">返回分析报告</el-button>
        <el-button v-if="work && ['matched', 'published'].includes(work.status)" type="primary" @click="goPublish">
          {{ isAdmin ? "查看文案" : "去确认文案与发布" }}
        </el-button>
      </div>
    </div>

    <el-alert
      type="warning"
      :closable="false"
      class="mb-16"
      :title="`样本统计，非实时行情 · 数据截止 ${dataDeadline} · 仅供定价参考，不构成交易承诺`"
    />

    <el-alert v-if="work && !canEnter" type="info" :closable="false" class="mb-16">
      <template #title
        >作品当前状态为“{{
          getWorkStatusMeta(work.status).label
        }}”，需先完成工艺分析后方可进行市场匹配与定价。</template
      >
    </el-alert>

    <template v-if="work && canEnter">
      <el-alert v-if="trendError" type="error" :closable="false" class="mb-16" :title="trendError">
        <template #default>
          <el-button size="small" class="mt-8" @click="loadTrend">重新加载市场趋势</el-button>
        </template>
      </el-alert>

      <div class="grid-2">
        <section class="card market-panel">
          <div class="flex-between market-card-head">
            <div class="market-card-head-text">
              <h2 class="card-title">市场趋势与参考定价</h2>
              <p class="card-subtitle">
                {{ getCraftLabel(work.craft_type) }} / {{ getSubTypeLabel(work.sub_type) }} · 样本数
                {{ trend?.sample_count ?? 0 }} · 数据截止 {{ trend?.data_deadline ?? "—" }}
              </p>
            </div>
            <el-tag type="info" class="market-card-chip">非实时行情</el-tag>
          </div>

          <div v-if="trendEmpty" class="placeholder-box mt-12">
            <div>
              <strong>样本不足，暂无市场统计</strong>
              <p class="small">当前子类可用样本不足，暂不提供参考价格区间与增长率。</p>
            </div>
          </div>

          <template v-else-if="trend">
            <div class="market-price-kpi">
              <div class="small muted">参考定价区间（同子类样本统计）</div>
              <div class="metric-row mt-8">
                <span class="metric-value tabular-nums">{{ formatPrice(trend.price_range.min) }}</span>
                <span class="muted">–</span>
                <span class="metric-value tabular-nums">{{ formatPrice(trend.price_range.max) }}</span>
              </div>
              <div class="small muted mt-8">
                中位数 <span class="tabular-nums">{{ formatPrice(trend.price_range.median) }}</span> · 四分位
                <span class="tabular-nums">{{ formatPrice(trend.price_range.q1) }}</span> –
                <span class="tabular-nums">{{ formatPrice(trend.price_range.q3) }}</span>
              </div>
            </div>

            <p class="mt-12">{{ trend.trend_summary || "暂无趋势摘要" }}</p>

            <div class="mt-12">
              <div class="small muted mb-12">热门风格（按样本数）</div>
              <div class="bar-list">
                <div v-for="item in trend.hot_styles" :key="item.code" class="bar-item">
                  <span>{{ getStyleLabel(item.code) }}</span>
                  <span class="bar-track">
                    <span
                      class="bar-fill"
                      :style="{
                        width: `${Math.min(100, Math.round((item.sample_count / Math.max(1, trend.sample_count)) * 100))}%`,
                      }"
                    />
                  </span>
                  <span class="muted">{{ item.sample_count }}</span>
                </div>
                <span v-if="!trend.hot_styles?.length" class="small muted">暂无热门风格统计</span>
              </div>
            </div>

            <div v-if="trend.sources?.length" class="mt-16">
              <div class="small muted mb-12">数据来源（前 {{ Math.min(5, trend.sources.length) }} 条）</div>
              <ul class="source-list small">
                <li v-for="(source, index) in trend.sources.slice(0, 5)" :key="index">
                  <a :href="source.source_url" target="_blank" rel="noopener noreferrer">{{ source.source_url }}</a>
                  <span class="muted"> · 采集日期 {{ source.collected_at }}</span>
                </li>
              </ul>
            </div>
          </template>
          <div v-else-if="!trendError" class="placeholder-box mt-12">正在加载市场趋势…</div>
        </section>

        <section class="card market-panel">
          <div class="flex-between market-card-head">
            <div class="market-card-head-text">
              <h2 class="card-title">匹配买家与渠道</h2>
              <p class="card-subtitle">
                按匹配度由高到低排列；每条记录均有固定匹配编号，仅展示公开买家资料，不包含联系方式。
              </p>
            </div>
            <el-tag type="info" class="market-card-chip">{{ matches.length }} 条</el-tag>
          </div>

          <el-alert v-if="matchesError" type="error" :closable="false" class="mt-12" :title="matchesError">
            <template #default>
              <el-button size="small" class="mt-8" @click="loadMatches">重新加载匹配买家</el-button>
            </template>
          </el-alert>

          <div v-else-if="matches.length === 0" class="placeholder-box mt-12">
            <div>
              <strong>暂未生成买家匹配记录</strong>
              <p class="small">
                当前作品尚未生成已计算的买家匹配结果；左侧参考价格区间来自同工艺历史行情样本统计，不受影响。
                <template v-if="!isAdmin">您仍可继续使用下方定价建议与确认功能。</template>
              </p>
            </div>
          </div>

          <div v-else class="match-list mt-12">
            <article v-for="item in matches" :key="item.match_id" class="match-item">
              <div class="flex-between">
                <div>
                  <strong>{{ item.buyer.display_name }}</strong>
                  <span v-if="item.buyer.company_name" class="muted"> · {{ item.buyer.company_name }}</span>
                </div>
                <el-tag type="primary">匹配度 {{ formatPercent(item.match_score, 0) }}</el-tag>
              </div>
              <p class="small muted mt-8">
                买家类型：{{ getBuyerTypeLabel(item.buyer.buyer_type) }} · 关注工艺：{{
                  (item.buyer.interested_crafts ?? []).map(getCraftLabel).join("、") || "—"
                }}
              </p>
              <p class="mt-8">{{ item.match_reason }}</p>
              <p class="small muted mt-8">
                匹配编号：{{ item.match_id }} · 数据截止 {{ item.data_deadline }} · 更新于
                {{ formatDateTime(item.updated_at) }}
              </p>
            </article>
          </div>
        </section>
      </div>

      <section v-if="isAdmin" class="card mt-16 admin-market-readonly-card" data-testid="market-admin-readonly-card">
        <h2 class="card-title">管理员只读视图</h2>
        <p class="admin-market-price">
          作品参考价区间：<strong class="tabular-nums">{{ adminReferencePrice }}</strong>
        </p>
        <p class="admin-market-note">行情趋势与买家匹配仅供监管参考，定价计算与价格确认由作品归属传承人操作。</p>
      </section>

      <template v-else>
        <section class="card mt-16 market-form-section">
          <h2 class="card-title">成本与工时输入</h2>
          <el-form class="grid-3 market-form-grid" label-position="top">
            <el-form-item label="材料成本（元，必填）" required>
              <el-input v-model="pricingForm.materialCost" data-testid="material-cost-input" placeholder="如：320.00" />
            </el-form-item>
            <el-form-item label="已投入工时（小时，必填）" required>
              <el-input v-model="pricingForm.hoursSpent" data-testid="hours-spent-input" placeholder="如：36" />
            </el-form-item>
            <el-form-item label="小时工资（元/小时，选填）">
              <el-input v-model="pricingForm.hourlyRate" placeholder="未填写时按平台默认费率计算" />
            </el-form-item>
            <el-form-item label="复杂度评分（0–100，选填，默认使用最近分析结果）">
              <el-input v-model="pricingForm.complexityScore" placeholder="如：72" />
            </el-form-item>
          </el-form>
          <div class="flex-row market-actions-row">
            <el-button
              type="primary"
              data-testid="create-pricing-button"
              :loading="pricingLoading"
              @click="handleCreatePricing"
            >
              生成定价建议
            </el-button>
            <span class="small muted">若缺少材料成本或工时，页面将提示补充输入；本步骤不会生成文案内容。</span>
          </div>

          <el-alert v-if="pricingError" type="error" :closable="false" class="mt-16" :title="pricingError" />

          <template v-if="pricing">
            <el-alert
              v-if="pricing.limitations?.length"
              type="warning"
              :closable="false"
              class="mt-16"
              :title="`计算限制：${pricing.limitations.join('；')}`"
            />
            <div class="pricing-result mt-16">
              <div class="inset-box">
                <div class="metric-label">建议定价</div>
                <div class="metric-value tabular-nums">{{ formatPrice(pricing.suggested_price) }}</div>
                <div class="small muted tabular-nums">
                  建议区间 {{ formatPrice(pricing.suggested_min) }} – {{ formatPrice(pricing.suggested_max) }}
                </div>
              </div>
              <div class="inset-box">
                <div class="metric-label">定价依据</div>
                <p class="small">{{ pricing.pricing_logic || "—" }}</p>
                <p class="small muted">
                  数据截止 {{ pricing.data_deadline }} · {{ pricing.disclaimer || "基于人工整理样本，非实时行情" }}
                </p>
              </div>
            </div>
            <el-table v-if="pricing.factors?.length" :data="pricing.factors" size="small" class="mt-12 factors-table">
              <el-table-column prop="factor" label="因素" />
              <el-table-column prop="weight" label="权重" width="120" align="right" />
              <el-table-column prop="impact" label="影响说明" />
            </el-table>
          </template>
        </section>

        <section v-if="pricing" class="card mt-16 market-form-section">
          <h2 class="card-title">确认定价区间</h2>
          <p class="card-subtitle">确认后作品将进入已定价状态，确认人按当前登录身份自动记录。</p>
          <el-form class="grid-3 market-form-grid mt-16" label-position="top">
            <el-form-item label="最低价（元）" required>
              <el-input v-model="confirmForm.priceMin" data-testid="confirm-price-min" />
            </el-form-item>
            <el-form-item label="最高价（元）" required>
              <el-input v-model="confirmForm.priceMax" data-testid="confirm-price-max" />
            </el-form-item>
            <el-form-item label="备注（选填，≤1000 字）">
              <el-input v-model="confirmForm.note" maxlength="1000" />
            </el-form-item>
          </el-form>
          <el-alert v-if="confirmError" type="error" :closable="false" class="mb-12" :title="confirmError" />
          <div class="flex-row market-actions-row">
            <el-button
              type="primary"
              data-testid="confirm-pricing-button"
              :loading="confirming"
              :disabled="work?.status !== 'analyzed'"
              @click="handleConfirmPricing"
            >
              确认定价区间
            </el-button>
            <span v-if="confirmationId" class="small success-text">
              定价已确认（记录编号 #{{ confirmationId }}），可继续确认文案与发布。
            </span>
          </div>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.market-panel {
  min-width: 0;
}

.grid-2 .market-panel + .market-panel {
  margin-top: 0;
}

.market-card-head {
  align-items: flex-start;
}

.market-card-head-text {
  min-width: 0;
  flex: 1 1 auto;
}

.market-card-head-text .card-title {
  margin: 0;
}

.market-card-head-text .card-subtitle {
  min-height: 40px;
  margin: 4px 0 0;
  line-height: 1.5;
}

.market-card-head :deep(.market-card-chip.el-tag) {
  display: inline-flex;
  height: 22px;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  padding: 0 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1;
}

.market-price-kpi {
  padding: 14px 0 6px;
  margin-top: 12px;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--hl-border);
  border-radius: 0;
}

.market-price-kpi .metric-value {
  font-size: 21px;
  font-weight: 700;
  line-height: 1.35;
}

.market-form-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  align-items: start;
}

.market-form-grid :deep(.el-form-item) {
  width: 100%;
  min-width: 0;
  margin-bottom: 16px;
}

.market-form-grid :deep(.el-form-item__label) {
  display: flex;
  height: auto;
  align-items: center;
  margin-bottom: 6px;
  line-height: 1.4;
}

.market-form-grid :deep(.el-input) {
  width: 100%;
}

.market-actions-row {
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}

.metric-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.match-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.match-item {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
}

.match-item p {
  margin: 0;
}

.source-list {
  margin: 0;
  padding-left: 18px;
  word-break: normal;
}

.source-list a {
  overflow-wrap: anywhere;
  word-break: break-all;
}

.source-list .muted {
  white-space: nowrap;
  word-break: keep-all;
}

.factors-table :deep(.el-table__body td) {
  font-variant-numeric: tabular-nums;
}

.pricing-result {
  display: grid;
  grid-template-columns: 1fr 2fr;
  gap: 12px;
}

.pricing-result p {
  margin: 4px 0 0;
}

.success-text {
  color: var(--hl-success);
}

.admin-market-readonly-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.admin-market-price {
  margin: 0;
  color: var(--hl-text);
  font-size: 14px;
  line-height: 1.6;
}

.admin-market-price strong {
  color: var(--hl-primary);
}

.admin-market-note {
  margin: 0;
  color: var(--hl-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}
</style>
