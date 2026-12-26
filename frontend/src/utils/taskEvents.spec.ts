import { describe, expect, it } from "vitest";

import {
  applyTaskEvent,
  createInitialTaskState,
  getReconnectDelay,
  hasSequenceGap,
  isTerminalTaskStatus,
  mergeTaskSnapshot,
} from "./taskEvents";

describe("task event utils", () => {
  it("appends stream deltas and updates progress", () => {
    let state = createInitialTaskState();
    state = applyTaskEvent(state, {
      type: "progress",
      event_id: "e1",
      sequence: 1,
      status: "active",
      phase: "generating",
      progress: 0.5,
      current_step: "生成改进建议",
      content_delta: "第一段",
    });
    state = applyTaskEvent(state, {
      type: "progress",
      event_id: "e2",
      sequence: 2,
      progress: 0.6,
      content_delta: "第二段",
    });

    expect(state.streamText).toBe("第一段第二段");
    expect(state.progress).toBe(0.6);
    expect(state.currentStep).toBe("生成改进建议");
    expect(state.lastSequence).toBe(2);
  });

  it("deduplicates repeated events by event_id or sequence", () => {
    const initial = createInitialTaskState();
    const once = applyTaskEvent(initial, {
      type: "progress",
      event_id: "e1",
      sequence: 1,
      content_delta: "A",
      progress: 0.2,
    });
    const duplicateId = applyTaskEvent(once, {
      type: "progress",
      event_id: "e1",
      sequence: 1,
      content_delta: "A",
      progress: 0.2,
    });
    const duplicateSequence = applyTaskEvent(once, {
      type: "progress",
      event_id: "e2",
      sequence: 1,
      content_delta: "B",
    });

    expect(duplicateId).toBe(once);
    expect(duplicateSequence).toBe(once);
    expect(once.streamText).toBe("A");
  });

  it("detects sequence gaps", () => {
    expect(hasSequenceGap(1, 2)).toBe(false);
    expect(hasSequenceGap(1, 3)).toBe(true);
    expect(hasSequenceGap(0, 5)).toBe(false);
    expect(hasSequenceGap(2, undefined)).toBe(false);
  });

  it("handles completed and error events", () => {
    const completed = applyTaskEvent(createInitialTaskState(), {
      type: "completed",
      event_id: "c1",
      sequence: 5,
    });
    expect(completed.status).toBe("completed");
    expect(completed.progress).toBe(1);
    expect(isTerminalTaskStatus(completed.status)).toBe(true);

    const failed = applyTaskEvent(createInitialTaskState(), {
      type: "error",
      event_id: "x1",
      sequence: 5,
      error: { code: "50001", message: "模型推理失败" },
    });
    expect(failed.status).toBe("failed");
    expect(failed.errorMessage).toBe("模型推理失败");
  });

  it("merges REST snapshots without clearing streamed text", () => {
    const state = { ...createInitialTaskState(), streamText: "已有片段", progress: 0.3 };
    const merged = mergeTaskSnapshot(state, {
      status: "running",
      phase: "searching",
      progress: 0.7,
      current_step: "检索知识库",
      error: null,
    });
    expect(merged.streamText).toBe("已有片段");
    expect(merged.progress).toBe(0.7);
    expect(merged.currentStep).toBe("检索知识库");
  });

  it("keeps the confirm_required phase for copywriting review", () => {
    const reviewing = applyTaskEvent(createInitialTaskState(), {
      type: "confirm_required",
      event_id: "r1",
      sequence: 6,
      status: "active",
      phase: "reviewing",
    });
    expect(reviewing.phase).toBe("reviewing");
    expect(reviewing.status).toBe("active");
    expect(reviewing.currentStep).toBe("请审阅生成的文案草稿并确认");

    const craft = applyTaskEvent(createInitialTaskState(), {
      type: "confirm_required",
      event_id: "c2",
      sequence: 2,
    });
    expect(craft.phase).toBe("waiting_craft_confirmation");
    expect(craft.currentStep).toBe("等待确认工艺类型");
  });

  it("grows reconnect delay with a cap", () => {
    expect(getReconnectDelay(0)).toBe(1000);
    expect(getReconnectDelay(2)).toBe(4000);
    expect(getReconnectDelay(20)).toBe(30000);
  });
});
