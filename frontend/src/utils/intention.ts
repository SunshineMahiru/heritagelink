import type { IntentionCreateRequest } from "../api/types";

const PHONE_PATTERN = /^1[3-9]\d{9}$/;
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface IntentionFormDraft {
  message: string;
  contactMethod: "phone" | "email" | "wechat" | "other";
  contactValue: string;
  quantity: string;
  intendedPrice: string;
  expectedDeliveryAt: string;
}

export function validateContactValue(method: IntentionCreateRequest["contact_method"], value: string): string | null {
  const trimmed = value.trim();
  if (trimmed.length < 1 || trimmed.length > 100) {
    return "联系方式长度需为 1～100 字符";
  }
  if (method === "phone" && !PHONE_PATTERN.test(trimmed)) {
    return "请输入正确的大陆手机号";
  }
  if (method === "email" && !EMAIL_PATTERN.test(trimmed)) {
    return "请输入正确的邮箱地址";
  }
  return null;
}

export function todayDateString(now = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function buildIntentionPayload(
  form: IntentionFormDraft,
  today = todayDateString(),
): { payload: IntentionCreateRequest | null; error: string | null } {
  const message = form.message.trim();
  if (message.length < 1 || message.length > 1000) {
    return { payload: null, error: "意向说明需为 1～1000 字符" };
  }
  const contactError = validateContactValue(form.contactMethod, form.contactValue);
  if (contactError) {
    return { payload: null, error: contactError };
  }

  let quantity: number | null = null;
  if (form.quantity.trim() !== "") {
    const parsed = Number(form.quantity);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 100000) {
      return { payload: null, error: "采购数量需为 1～100000 的整数" };
    }
    quantity = parsed;
  }

  let intendedPrice: string | null = null;
  if (form.intendedPrice.trim() !== "") {
    const price = form.intendedPrice.trim();
    if (!/^\d{1,8}(\.\d{1,2})?$/.test(price)) {
      return { payload: null, error: "期望单价需为非负金额，最多两位小数" };
    }
    intendedPrice = price;
  }

  let expectedDeliveryAt: string | null = null;
  if (form.expectedDeliveryAt.trim() !== "") {
    const date = form.expectedDeliveryAt.trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
      return { payload: null, error: "期望交付日期格式应为 YYYY-MM-DD" };
    }
    if (date < today) {
      return { payload: null, error: "期望交付日期不得早于当天" };
    }
    expectedDeliveryAt = date;
  }

  return {
    payload: {
      message,
      contact_method: form.contactMethod,
      contact_value: form.contactValue.trim(),
      quantity,
      intended_price: intendedPrice,
      expected_delivery_at: expectedDeliveryAt,
    },
    error: null,
  };
}
