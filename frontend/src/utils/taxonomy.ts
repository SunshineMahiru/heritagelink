export type CraftType = "ceramic" | "embroidery";

export interface OptionItem {
  value: string;
  label: string;
}

export const CRAFT_TYPE_OPTIONS: OptionItem[] = [
  { value: "ceramic", label: "陶瓷" },
  { value: "embroidery", label: "刺绣" },
];

/** P0 仅开放需求规定的 4 个子类，字典扩展不改变已有编码。 */
export const SUB_TYPE_OPTIONS: Record<CraftType, OptionItem[]> = {
  ceramic: [
    { value: "blue_and_white", label: "青花瓷" },
    { value: "famille_rose", label: "粉彩瓷" },
  ],
  embroidery: [
    { value: "su_xiu", label: "苏绣" },
    { value: "xiang_xiu", label: "湘绣" },
  ],
};

export const STYLE_TAG_OPTIONS: Record<CraftType, OptionItem[]> = {
  ceramic: [
    { value: "traditional_pattern", label: "传统纹样" },
    { value: "modern_minimalist", label: "现代简约" },
    { value: "antique_replica", label: "仿古复原" },
    { value: "artistic_innovation", label: "艺术创新" },
    { value: "functional_ware", label: "实用器皿" },
  ],
  embroidery: [
    { value: "realistic_delicate", label: "写实细腻" },
    { value: "freehand_abstract", label: "写意抽象" },
    { value: "traditional_theme", label: "传统题材" },
    { value: "modern_theme", label: "现代题材" },
    { value: "double_sided", label: "双面绣" },
  ],
};

const CRAFT_LABELS: Record<string, string> = {
  ceramic: "陶瓷",
  embroidery: "刺绣",
};

const SUB_TYPE_LABELS: Record<string, string> = {
  blue_and_white: "青花瓷",
  famille_rose: "粉彩瓷",
  underglaze_red: "釉里红",
  ru_ware: "汝窑瓷",
  ge_ware: "哥窑瓷",
  ding_ware: "定窑瓷",
  su_xiu: "苏绣",
  xiang_xiu: "湘绣",
  shu_xiu: "蜀绣",
  yue_xiu: "粤绣",
};

const STYLE_LABELS: Record<string, string> = {
  traditional_pattern: "传统纹样",
  modern_minimalist: "现代简约",
  antique_replica: "仿古复原",
  artistic_innovation: "艺术创新",
  functional_ware: "实用器皿",
  realistic_delicate: "写实细腻",
  freehand_abstract: "写意抽象",
  traditional_theme: "传统题材",
  modern_theme: "现代题材",
  double_sided: "双面绣",
};

const BUYER_TYPE_LABELS: Record<string, string> = {
  brand: "品牌方",
  platform: "平台 / 渠道",
  collector: "收藏者",
  designer: "设计师",
  other: "其他",
};

const DOC_TYPE_LABELS: Record<string, string> = {
  technique: "工艺技法",
  history: "历史脉络",
  market: "市场行情",
  policy: "政策法规",
  case: "案例资料",
};

export function getCraftLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  return CRAFT_LABELS[code] ?? code;
}

export function getSubTypeLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  return SUB_TYPE_LABELS[code] ?? code;
}

export function getStyleLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  return STYLE_LABELS[code] ?? code;
}

export function getBuyerTypeLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  return BUYER_TYPE_LABELS[code] ?? "其他渠道";
}

export function getDocTypeLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  return DOC_TYPE_LABELS[code] ?? "其他资料";
}

export function getSubTypeOptions(craftType: CraftType | "" | null | undefined): OptionItem[] {
  if (!craftType) {
    return [];
  }
  return SUB_TYPE_OPTIONS[craftType] ?? [];
}

export function getStyleOptions(craftType: CraftType | "" | null | undefined): OptionItem[] {
  if (!craftType) {
    return [];
  }
  return STYLE_TAG_OPTIONS[craftType] ?? [];
}

export function isSubTypeOfCraft(craftType: string, subType: string): boolean {
  if (craftType !== "ceramic" && craftType !== "embroidery") {
    return false;
  }
  return SUB_TYPE_OPTIONS[craftType].some((item) => item.value === subType);
}
