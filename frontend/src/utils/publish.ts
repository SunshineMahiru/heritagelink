export const CONTENT_TYPE_LABELS: Record<string, string> = {
  ecommerce: "电商详情",
  social: "社交媒体",
  exhibition: "展览介绍",
};

export const PLATFORM_OPTIONS = [
  { value: "heritage_link", label: "遗脉平台（站内发布，P0 免审）" },
  { value: "external_manual", label: "外部平台（生成文案 + 一键复制，人工发布）" },
] as const;

export const DRAFT_STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  pending: "待审核",
  approved: "已通过",
  rejected: "已拒绝",
  published: "已发布",
};

export function getContentTypeLabel(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  return CONTENT_TYPE_LABELS[value] ?? value;
}

export function getDraftStatusLabel(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  return DRAFT_STATUS_LABELS[value] ?? value;
}

export function isValidDecimalMoney(value: string): boolean {
  return /^\d{1,8}(\.\d{1,2})?$/.test(value.trim());
}

export function isValidPriceRange(priceMin: string, priceMax: string): boolean {
  if (!isValidDecimalMoney(priceMin) || !isValidDecimalMoney(priceMax)) {
    return false;
  }
  return Number(priceMin) <= Number(priceMax);
}

export async function copyTextToClipboard(
  text: string,
  clipboard?: { writeText?: (value: string) => Promise<void> },
): Promise<boolean> {
  const target = clipboard ?? (typeof navigator !== "undefined" ? navigator.clipboard : undefined);
  if (!target || typeof target.writeText !== "function") {
    return false;
  }
  try {
    await target.writeText(text);
    return true;
  } catch {
    return false;
  }
}
