export interface VlDimension {
  key: string;
  label: string;
  score: number;
  reason: string;
}

export interface VlReviewLike {
  is_degraded?: boolean;
  dimensions?: unknown;
  [key: string]: unknown;
}

const DIMENSION_DEFS: { key: string; label: string; aliases: string[] }[] = [
  {
    key: "craftsmanship",
    label: "工艺水准",
    aliases: ["craftsmanship", "craft_completeness", "completion", "craft_completion", "工艺完成度", "工艺水准"],
  },
  {
    key: "design",
    label: "设计表现",
    aliases: [
      "design",
      "pattern_standard",
      "pattern_normative",
      "pattern_normativity",
      "pattern",
      "纹样规范性",
      "针法规范性",
      "纹样/针法规范性",
      "设计表现",
    ],
  },
  {
    key: "material",
    label: "材质呈现",
    aliases: ["material", "color_harmony", "color", "colour", "coloring", "配色", "材质呈现"],
  },
  {
    key: "technique",
    label: "技法运用",
    aliases: [
      "technique",
      "form_composition",
      "composition",
      "form",
      "shape_composition",
      "器型构图",
      "构图",
      "器型/构图",
      "技法运用",
    ],
  },
  {
    key: "innovation",
    label: "创新表现",
    aliases: ["innovation", "innovativeness", "creativity", "创新性", "创新表现"],
  },
];

const LEGACY_DIMENSION_LABELS: Record<string, string> = {
  craft_completeness: "工艺完成度",
  pattern_standard: "纹样/针法规范性",
  color_harmony: "配色",
  form_composition: "器型/构图",
};

function resolveDimensionLabel(
  def: { key: string; label: string },
  record: Record<string, unknown>,
  matchedKey: string,
): string {
  if (!(def.key in record) && matchedKey in LEGACY_DIMENSION_LABELS) {
    return LEGACY_DIMENSION_LABELS[matchedKey];
  }
  return def.label;
}

interface RawDimension {
  score: unknown;
  reason: unknown;
  label?: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function normalizeDimension(raw: RawDimension, key: string, label: string): VlDimension | null {
  const score = Number(raw.score);
  if (!Number.isFinite(score) || score < 1 || score > 5) {
    return null;
  }
  return {
    key,
    label,
    score,
    reason: typeof raw.reason === "string" ? raw.reason : "",
  };
}

function collectFromRecord(record: Record<string, unknown>): VlDimension[] {
  const result: VlDimension[] = [];
  for (const def of DIMENSION_DEFS) {
    for (const alias of def.aliases) {
      const value = record[alias];
      if (isRecord(value)) {
        const item = normalizeDimension(
          value as unknown as RawDimension,
          def.key,
          resolveDimensionLabel(def, record, alias),
        );
        if (item) {
          result.push(item);
        }
        break;
      }
      const numeric = Number(value);
      if (typeof value === "number" || (typeof value === "string" && value.trim() !== "")) {
        if (Number.isFinite(numeric) && numeric >= 1 && numeric <= 5) {
          result.push({
            key: def.key,
            label: resolveDimensionLabel(def, record, alias),
            score: numeric,
            reason: "",
          });
          break;
        }
      }
    }
  }
  return result;
}

function collectFromList(list: unknown[]): VlDimension[] {
  const result: VlDimension[] = [];
  const used = new Set<string>();
  for (const entry of list) {
    if (!isRecord(entry)) {
      continue;
    }
    const keyRaw = typeof entry.key === "string" ? entry.key : typeof entry.name === "string" ? entry.name : "";
    const def = DIMENSION_DEFS.find((item) => item.key === keyRaw || item.aliases.includes(keyRaw));
    if (!def || used.has(def.key)) {
      continue;
    }
    const item = normalizeDimension(
      entry as unknown as RawDimension,
      def.key,
      LEGACY_DIMENSION_LABELS[keyRaw] ?? def.label,
    );
    if (item) {
      used.add(def.key);
      result.push(item);
    }
  }
  return result;
}

/**
 * 将后端 vl_review 统一为五个维度的结构化评分；无法得到完整五维或已降级时返回 null，
 * 由展示层显示降级占位，不虚构任何数值。
 */
export function extractVlDimensions(review: VlReviewLike | null | undefined): VlDimension[] | null {
  if (!review || review.is_degraded === true) {
    return null;
  }
  let collected: VlDimension[] = [];
  if (Array.isArray(review.dimensions)) {
    collected = collectFromList(review.dimensions);
  } else if (isRecord(review.dimensions)) {
    collected = collectFromRecord(review.dimensions);
  }
  if (collected.length === 0) {
    collected = collectFromRecord(review);
  }
  if (collected.length !== DIMENSION_DEFS.length) {
    return null;
  }
  const order = DIMENSION_DEFS.map((def) => def.key);
  return collected.sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
}

export function isVlDegraded(review: VlReviewLike | null | undefined): boolean {
  if (!review) {
    return true;
  }
  if (review.is_degraded === true) {
    return true;
  }
  return extractVlDimensions(review) === null;
}

export interface SuggestionLike {
  category?: string;
  priority?: string;
  title?: string;
  detail?: string;
  reference?: string;
  [key: string]: unknown;
}

export function getSuggestionPriorityMeta(priority: string | null | undefined): {
  label: string;
  tagType: "danger" | "warning" | "info";
} {
  const normalized = (priority ?? "").toLowerCase();
  if (normalized === "high" || normalized === "p0" || normalized === "1") {
    return { label: "高优先级", tagType: "danger" };
  }
  if (normalized === "medium" || normalized === "p1" || normalized === "2") {
    return { label: "中优先级", tagType: "warning" };
  }
  return { label: "一般", tagType: "info" };
}
