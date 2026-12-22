export type TagType = "success" | "info" | "warning" | "danger" | "primary";

export interface StatusMeta {
  label: string;
  tagType: TagType;
}

export const WORK_STATUS_META: Record<string, StatusMeta> = {
  draft: { label: "草稿", tagType: "info" },
  analyzing: { label: "分析中", tagType: "warning" },
  analyzed: { label: "已分析", tagType: "primary" },
  matched: { label: "已定价", tagType: "success" },
  published: { label: "已发布", tagType: "success" },
  archived: { label: "已下架", tagType: "danger" },
};

export const PUBLISH_STATUS_META: Record<string, StatusMeta> = {
  draft: { label: "草稿", tagType: "info" },
  pending: { label: "待审核", tagType: "warning" },
  approved: { label: "已通过", tagType: "primary" },
  published: { label: "已发布", tagType: "success" },
  failed: { label: "发布失败", tagType: "danger" },
  rejected: { label: "已拒绝", tagType: "danger" },
};

export const INTENTION_STATUS_META: Record<string, StatusMeta> = {
  pending: { label: "待处理", tagType: "warning" },
  accepted: { label: "已接受", tagType: "success" },
  rejected: { label: "已拒绝", tagType: "danger" },
  closed: { label: "已关闭", tagType: "info" },
};

export const TASK_STATUS_META: Record<string, StatusMeta> = {
  queued: { label: "排队中", tagType: "info" },
  running: { label: "执行中", tagType: "warning" },
  succeeded: { label: "已完成", tagType: "success" },
  failed: { label: "失败", tagType: "danger" },
};

export const TASK_PHASE_LABELS: Record<string, string> = {
  queued: "任务已受理，等待执行",
  analyzing: "图像分类与 Grad-CAM 分析",
  waiting_craft_confirmation: "等待确认工艺类型",
  searching: "检索技艺知识库",
  generating: "生成改进建议",
  completed: "分析完成",
  failed: "分析失败",
};

export type ConfidenceTier = "accept" | "suggest" | "confirm";

export interface ConfidenceMeta {
  tier: ConfidenceTier;
  label: string;
  message: string;
  tagType: TagType;
}

/**
 * 置信度三档处理规则（需求文档 3.7.2 / 分析报告 2.2.1）：
 * - >= 0.8 自动接受
 * - 0.6（含）~ 0.8（不含）标记“建议确认”
 * - < 0.6 请用户确认工艺类型
 */
export function getConfidenceTier(confidence: number | null | undefined): ConfidenceTier {
  if (typeof confidence !== "number" || Number.isNaN(confidence)) {
    return "confirm";
  }
  if (confidence >= 0.8) {
    return "accept";
  }
  if (confidence >= 0.6) {
    return "suggest";
  }
  return "confirm";
}

export function getConfidenceMeta(confidence: number | null | undefined): ConfidenceMeta {
  const tier = getConfidenceTier(confidence);
  if (tier === "accept") {
    return {
      tier,
      label: "自动接受",
      message: "置信度 ≥ 0.8，自动接受识别结果（不宣称识别绝对正确）。",
      tagType: "success",
    };
  }
  if (tier === "suggest") {
    return {
      tier,
      label: "建议确认",
      message: "置信度处于 0.6（含）～0.8（不含）区间，分析继续执行，请核对工艺类型与子类。",
      tagType: "warning",
    };
  }
  return {
    tier,
    label: "请确认工艺类型",
    message: "置信度低于 0.6，请确认工艺类型与子类后继续分析。",
    tagType: "danger",
  };
}

export function getWorkStatusMeta(status: string | null | undefined): StatusMeta {
  if (!status) {
    return { label: "未知", tagType: "info" };
  }
  return WORK_STATUS_META[status] ?? { label: status, tagType: "info" };
}

export function getTaskStatusMeta(status: string | null | undefined): StatusMeta {
  if (!status) {
    return { label: "未知", tagType: "info" };
  }
  return TASK_STATUS_META[status] ?? { label: status, tagType: "info" };
}

export function getTaskPhaseLabel(phase: string | null | undefined): string {
  if (!phase) {
    return "—";
  }
  return TASK_PHASE_LABELS[phase] ?? phase;
}
