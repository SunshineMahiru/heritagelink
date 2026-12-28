<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElAlert, ElButton, ElInput, ElMessage, ElPagination, ElTag } from "element-plus";

import { agentApi } from "../api/agent";
import { useChatSession, type ChatErrorKind } from "../composables/useChatSession";
import { useAuthStore } from "../stores/auth";
import type { AgentMessage, AgentSession, AgentToolCall } from "../api/types";
import { isApiError } from "../utils/error";
import {
  buildSessionMarkdownExport,
  cleanSessionCustomTitle,
  deriveSessionSummaryTitle,
  getChatSessionStatusMeta,
  groupChatTurns,
  isSearchDegraded,
  parseChatRichBlocks,
  parseSearchKnowledgeOutput,
} from "../utils/chat";
import { formatDateTime, formatDuration } from "../utils/format";
import AppIcon from "../components/app-icon.vue";
import ChatToolCallCard from "../components/chat-tool-call-card.vue";
import KnowledgeDocDrawer from "../components/knowledge-doc-drawer.vue";

interface PresetQuestion {
  tag: string;
  text: string;
}

const buyerPresets: PresetQuestion[] = [
  { tag: "壹", text: "青花瓷和粉彩瓷在工艺上有什么区别？" },
  { tag: "贰", text: "苏绣和湘绣在针法与风格上各有什么特点？" },
  { tag: "叁", text: "传统陶瓷烧制技艺中常见的釉色有哪些分类？" },
];

const defaultPresets: PresetQuestion[] = [
  { tag: "壹", text: "青花瓷和粉彩瓷在工艺上有什么区别？" },
  { tag: "贰", text: "我有哪些作品？" },
  { tag: "叁", text: "请解读我最新作品的分析结果" },
];

interface PromptPlaybookTemplate {
  title: string;
  description: string;
  prompt: string;
}

const promptPlaybooks: PromptPlaybookTemplate[] = [
  {
    title: "工艺对比框架",
    description: "按原料、工序、烧成与审美四个维度对比",
    prompt:
      "请对比青花瓷与粉彩瓷在【原料与呈色机理】【核心工序】【烧成温度与气氛】【典型纹样与审美特征】四个方面的差异，分点简述，并检索知识库附上对应文献出处。",
  },
  {
    title: "工艺脉络框架",
    description: "按时间顺序梳理历史演变与代表技艺",
    prompt: "请梳理【苏绣】的历史发展脉络与代表技艺特点，按时间顺序分点说明关键演变，并检索知识库注明参考出处。",
  },
  {
    title: "材料与窑口框架",
    description: "厘清胎釉钴料与现代、古法工艺的区别",
    prompt:
      "请说明【景德镇青花瓷】所用胎釉与钴料的基本特点，以及现代工艺与古法工艺的主要区别，分点回答并检索知识库补充出处。",
  },
];

const MEANINGLESS_SESSION_PREVIEWS = new Set([
  "已完成",
  "进行中",
  "已失败",
  "失败",
  "排队中",
  "处理中",
  "成功",
  "完成",
  "等待中",
]);

const sessionFirstAskTitles = ref<Record<number, string>>({});

function displaySessionTitle(session: AgentSession): string {
  if (typeof session.title === "string" && session.title.trim().length > 0) {
    return session.title;
  }
  const cachedFirstAskTitle = sessionFirstAskTitles.value[session.session_id];
  if (typeof cachedFirstAskTitle === "string" && cachedFirstAskTitle.trim().length > 0) {
    return cachedFirstAskTitle;
  }
  const preview = (session.last_message_preview ?? "").trim();
  if (preview && !MEANINGLESS_SESSION_PREVIEWS.has(preview)) {
    const derived = deriveSessionSummaryTitle(preview);
    if (derived) {
      return derived;
    }
  }
  return `历史对话 · 编号 ${session.session_id}`;
}

const auth = useAuthStore();
const router = useRouter() as ReturnType<typeof useRouter> | undefined;
const {
  sessions,
  sessionsTotal,
  sessionsPage,
  sessionsPageSize,
  sessionsLoading,
  sessionsError,
  currentSession,
  messages,
  toolCalls,
  detailLoading,
  detailError,
  draft,
  sending,
  awaitingReply,
  replyTimedOut,
  transport,
  wsConnected,
  transportHint,
  infoNotice,
  errorNotice,
  retryableRequest,
  retryPendingPreview,
  inputLocked,
  canSubmit,
  inputPlaceholder,
  loadSessions,
  selectSession,
  startNewDraftSession,
  submitDraft,
  retryLastRequest,
  sendEditedDraftInsteadOfRetry,
  startNewSessionWithDraft,
  renameSessionTitle,
  refreshCurrent,
} = useChatSession();

const docDrawerVisible = ref(false);
const drawerChunkId = ref<number | null>(null);
const politeAnnouncement = ref("");
const chatScrollContainer = ref<HTMLElement | null>(null);
const chatInputRef = ref<{ focus?: () => void } | null>(null);
const renamingSessionId = ref<number | null>(null);
const renameDraft = ref("");
const renameSaving = ref(false);
const renameError = ref("");
const exportDialogVisible = ref(false);
const deleteTarget = ref<AgentSession | null>(null);
const deleteLoading = ref(false);
const deleteError = ref("");
const renameModalRef = ref<HTMLElement | null>(null);
const exportModalRef = ref<HTMLElement | null>(null);
const deleteModalRef = ref<HTMLElement | null>(null);
let modalKeydownAttached = false;
let pendingQuestionEl: HTMLElement | null = null;
let userScrolledUp = false;
let programmaticScrollTarget: number | null = null;
let programmaticScrollTimer: ReturnType<typeof setTimeout> | null = null;

const retryDraftChanged = computed(() => {
  const pendingMessage = retryableRequest.value?.message?.trim() ?? "";
  const currentDraft = draft.value.trim();
  return Boolean(pendingMessage && currentDraft && currentDraft !== pendingMessage);
});
const showRetryDraftChoice = computed(() =>
  Boolean(retryableRequest.value && !inputLocked.value && retryDraftChanged.value),
);

const role = computed(() => auth.user?.role ?? null);
const presets = computed(() => (role.value === "buyer" ? buyerPresets : defaultPresets));

const showWelcome = computed(
  () =>
    currentSession.value === null &&
    !detailLoading.value &&
    !detailError.value &&
    !errorNotice.value &&
    !sending.value &&
    !awaitingReply.value &&
    messages.value.length === 0,
);

const currentStatusMeta = computed(() =>
  currentSession.value ? getChatSessionStatusMeta(currentSession.value.status) : null,
);

const sessionProgressRatio = computed(() => {
  const raw = currentSession.value?.progress;
  if (typeof raw !== "number" || !Number.isFinite(raw)) {
    return 0;
  }
  return Math.min(1, Math.max(0, raw));
});

const sessionProgressPercent = computed(() => Math.round(sessionProgressRatio.value * 100));

const connectionLabel = computed(() => {
  if (transport.value === "websocket" && wsConnected.value) {
    return "实时进度通知";
  }
  if (transport.value === "polling") {
    return "定时同步进度";
  }
  if (transport.value === "websocket") {
    return "正在建立实时连接";
  }
  return "等待连接";
});

const sessionStatsText = computed(() => {
  const session = currentSession.value;
  if (!session) {
    return "";
  }
  return `累计 Tokens：${session.total_tokens} · 累计耗时：${formatDuration(session.total_latency)}`;
});

const currentStepLabel = computed(() => {
  const session = currentSession.value;
  if (!session) {
    return "正在整理答复";
  }
  return session.current_step || session.phase || "正在整理答复";
});

const grouped = computed(() => groupChatTurns(messages.value, toolCalls.value));
const pendingTools = computed<AgentToolCall[]>(() => [
  ...grouped.value.pendingToolCalls,
  ...grouped.value.orphanToolCalls,
]);

function collectCitationTitles(calls: AgentToolCall[]): string[] {
  const seen = new Set<string>();
  const titles: string[] = [];
  for (const call of calls) {
    if (call.tool_name !== "search_knowledge" || call.status !== "success") {
      continue;
    }
    const summary = parseSearchKnowledgeOutput(call);
    if (!summary) {
      continue;
    }
    for (const item of summary.items) {
      const title = item.title.trim();
      if (title && !seen.has(title)) {
        seen.add(title);
        titles.push(title);
      }
    }
  }
  return titles;
}

const citationTitlesForExport = computed<string[]>(() => collectCitationTitles(toolCalls.value));
const uniqueCitationTitleCount = computed(() => citationTitlesForExport.value.length);

function buildExportFilename(sessionTitle: string): string {
  const safeFilename = sessionTitle.replace(/[\\/:*?"<>|]/g, "-").trim() || "chat-session";
  return `${safeFilename}-对话记录.md`;
}

const exportSessionTitle = computed(() => {
  if (currentSession.value) {
    return displaySessionTitle(currentSession.value);
  }
  return (
    deriveSessionSummaryTitle(
      messages.value.find((message) => message.sender === "user")?.content ?? messages.value[0]?.content ?? "",
    ) || "新对话"
  );
});
const previewExportFilename = computed(() => buildExportFilename(exportSessionTitle.value));
const sessionPageCount = computed(() => Math.max(1, Math.ceil(sessionsTotal.value / Math.max(1, sessionsPageSize))));

const richBlocksByMessageId = computed(() => {
  const blocksByMessageId = new Map<number, ReturnType<typeof parseChatRichBlocks>>();
  for (const message of messages.value) {
    if (message.sender === "agent") {
      blocksByMessageId.set(message.message_id, parseChatRichBlocks(message.content));
    }
  }
  return blocksByMessageId;
});

const hasDegradedSearch = computed(() =>
  toolCalls.value.some((call) => {
    if (call.tool_name !== "search_knowledge" || call.status !== "success") {
      return false;
    }
    return isSearchDegraded(parseSearchKnowledgeOutput(call));
  }),
);

function errorTitle(kind: ChatErrorKind): string {
  if (kind === "quota") {
    return "当前请求已达配额上限";
  }
  if (kind === "budget") {
    return "本轮问答已达预算上限";
  }
  if (kind === "idempotency") {
    return "本次请求重复或已受理";
  }
  if (kind === "conflict") {
    return "对话状态已更新，请刷新后再试";
  }
  if (kind === "timeout") {
    return "请求超时，服务端可能已收到";
  }
  if (kind === "network") {
    return "网络连接异常";
  }
  return "请求未成功";
}

function applyPreset(text: string): void {
  draft.value = text;
}

async function focusChatInput(): Promise<void> {
  await nextTick();
  try {
    const model = chatInputRef.value;
    if (model && typeof model.focus === "function") {
      model.focus();
    }
    const container = document.querySelector("#chat-message-input");
    const textarea =
      container instanceof HTMLTextAreaElement
        ? container
        : (container?.querySelector("textarea") ??
          document.querySelector<HTMLTextAreaElement>("textarea#chat-message-input"));
    if (textarea && document.activeElement !== textarea) {
      textarea.focus();
    }
  } catch {
    // 忽略聚焦失败，不影响草稿填入
  }
}

function applyPlaybook(prompt: string): void {
  draft.value = prompt;
  void focusChatInput();
}

function cacheFirstAskTitle(sessionId: number, list: AgentMessage[]): void {
  const listSession = sessions.value.find((item) => item.session_id === sessionId);
  const activeSession = currentSession.value?.session_id === sessionId ? currentSession.value : null;
  const hasServerTitle = [listSession, activeSession].some(
    (item) => item !== null && item !== undefined && typeof item.title === "string" && item.title.trim().length > 0,
  );
  if (hasServerTitle || sessionsFirstAskTitlePresent(sessionId)) {
    return;
  }
  const firstUserMessage = list.find((message) => message.sender === "user" && message.content.trim().length > 0);
  if (!firstUserMessage) {
    return;
  }
  const derived = deriveSessionSummaryTitle(firstUserMessage.content);
  if (!derived) {
    return;
  }
  sessionFirstAskTitles.value = { ...sessionFirstAskTitles.value, [sessionId]: derived };
}

function sessionsFirstAskTitlePresent(sessionId: number): boolean {
  return (sessionFirstAskTitles.value[sessionId] ?? "").trim().length > 0;
}

function restoreFocusAfterModalClose(selector: string): void {
  void nextTick(() => {
    try {
      const target = document.querySelector<HTMLElement>(selector);
      if (target && typeof target.focus === "function") {
        target.focus();
      }
    } catch {
      // 忽略焦点还原失败
    }
  });
}

async function focusRenameModalInput(): Promise<void> {
  await nextTick();
  try {
    const modal = renameModalRef.value;
    if (!modal) {
      return;
    }
    const input = modal.querySelector<HTMLInputElement | HTMLTextAreaElement>(
      ".session-rename-input textarea, .session-rename-input input, textarea, input",
    );
    if (input) {
      input.focus();
      return;
    }
    modal.querySelector<HTMLButtonElement>("button:not([disabled])")?.focus();
  } catch {
    // 忽略聚焦失败
  }
}

async function focusExportModalCancel(): Promise<void> {
  await nextTick();
  try {
    const modal = exportModalRef.value;
    if (!modal) {
      return;
    }
    const cancelButton = modal.querySelector<HTMLButtonElement>(".export-cancel-btn");
    if (cancelButton) {
      cancelButton.focus();
      return;
    }
    modal.querySelector<HTMLButtonElement>("button:not([disabled])")?.focus();
  } catch {
    // 忽略聚焦失败
  }
}

async function focusDeleteModalCancel(): Promise<void> {
  await nextTick();
  try {
    const modal = deleteModalRef.value;
    if (!modal) {
      return;
    }
    const cancelButton = modal.querySelector<HTMLButtonElement>(".delete-cancel-btn");
    if (cancelButton) {
      cancelButton.focus();
      return;
    }
    modal.querySelector<HTMLButtonElement>("button:not([disabled])")?.focus();
  } catch {
    // 忽略聚焦失败
  }
}

function handleModalKeydown(event: KeyboardEvent): void {
  const renameOpen = renamingSessionId.value !== null;
  const exportOpen = exportDialogVisible.value;
  const deleteOpen = deleteTarget.value !== null;
  if (!renameOpen && !exportOpen && !deleteOpen) {
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    if (renameOpen) {
      if (!renameSaving.value) {
        cancelRename();
      }
      return;
    }
    if (exportOpen) {
      closeExportDialog();
      return;
    }
    if (deleteOpen && !deleteLoading.value) {
      cancelDeleteDialog();
    }
    return;
  }
  if (event.key !== "Tab") {
    return;
  }
  const modal = renameOpen ? renameModalRef.value : exportOpen ? exportModalRef.value : deleteModalRef.value;
  if (!modal) {
    return;
  }
  const focusables = Array.from(
    modal.querySelectorAll<HTMLElement>('input, textarea, button:not([disabled]), [tabindex]:not([tabindex="-1"])'),
  ).filter((element) => {
    if ((element as HTMLButtonElement).disabled) {
      return false;
    }
    if (element.getAttribute("aria-hidden") === "true") {
      return false;
    }
    const style = window.getComputedStyle(element);
    return style.display !== "none" && style.visibility !== "hidden";
  });
  if (focusables.length === 0) {
    event.preventDefault();
    return;
  }
  const activeElement = document.activeElement as HTMLElement | null;
  const currentIndex = activeElement ? focusables.indexOf(activeElement) : -1;
  if (event.shiftKey) {
    if (currentIndex <= 0) {
      event.preventDefault();
      focusables[focusables.length - 1]?.focus();
    }
    return;
  }
  if (currentIndex === -1 || currentIndex === focusables.length - 1) {
    event.preventDefault();
    focusables[0]?.focus();
  }
}

function syncModalKeydownListener(): void {
  if (typeof window === "undefined") {
    return;
  }
  const modalOpen = renamingSessionId.value !== null || exportDialogVisible.value || deleteTarget.value !== null;
  if (modalOpen && !modalKeydownAttached) {
    window.addEventListener("keydown", handleModalKeydown);
    modalKeydownAttached = true;
  } else if (!modalOpen && modalKeydownAttached) {
    window.removeEventListener("keydown", handleModalKeydown);
    modalKeydownAttached = false;
  }
}

watch([renamingSessionId, exportDialogVisible, deleteTarget], () => syncModalKeydownListener());
onScopeDispose(() => {
  if (typeof window !== "undefined" && modalKeydownAttached) {
    window.removeEventListener("keydown", handleModalKeydown);
    modalKeydownAttached = false;
  }
});

function startRename(session: AgentSession): void {
  renamingSessionId.value = session.session_id;
  renameDraft.value = displaySessionTitle(session);
  renameError.value = "";
  void focusRenameModalInput();
}

function cancelRename(): void {
  if (renameSaving.value) {
    return;
  }
  renamingSessionId.value = null;
  renameDraft.value = "";
  renameError.value = "";
  restoreFocusAfterModalClose(".rename-session-top-btn");
}

function handleRenameKeydown(event: Event | KeyboardEvent): void {
  const keyEvent = event as KeyboardEvent;
  if (keyEvent.key !== "Enter" || keyEvent.shiftKey) {
    return;
  }
  keyEvent.preventDefault();
  if (keyEvent.isComposing || keyEvent.keyCode === 229 || renameSaving.value) {
    return;
  }
  void confirmRename();
}

async function confirmRename(): Promise<boolean> {
  if (renameSaving.value) {
    return false;
  }
  const sessionId = renamingSessionId.value;
  if (sessionId === null) {
    return false;
  }
  const title = cleanSessionCustomTitle(renameDraft.value);
  if (!title) {
    renameError.value = "标题不能为空";
    return false;
  }
  renameSaving.value = true;
  renameError.value = "";
  try {
    const saved = await renameSessionTitle(sessionId, title);
    if (saved) {
      renamingSessionId.value = null;
      renameDraft.value = "";
      renameError.value = "";
      restoreFocusAfterModalClose(".rename-session-top-btn");
      return true;
    }
    renameError.value = "标题保存失败，请稍后重试";
    return false;
  } catch {
    renameError.value = "标题保存失败，请稍后重试";
    return false;
  } finally {
    renameSaving.value = false;
  }
}

function startDelete(session: AgentSession): void {
  if (awaitingReply.value && currentSession.value?.session_id === session.session_id) {
    ElMessage.warning("当前对话正在生成回复，请稍候再删除");
    return;
  }
  deleteTarget.value = session;
  deleteError.value = "";
  void focusDeleteModalCancel();
}

function cancelDeleteDialog(): void {
  if (deleteLoading.value) {
    return;
  }
  const targetId = deleteTarget.value?.session_id ?? null;
  deleteTarget.value = null;
  deleteError.value = "";
  if (targetId !== null) {
    restoreFocusAfterModalClose(`.session-delete-icon-btn[data-session-delete-id="${targetId}"]`);
  }
}

function deleteErrorMessage(error: unknown): string {
  if (!isApiError(error)) {
    return "删除失败，请稍后重试";
  }
  const message = error.message.trim();
  return message || "删除失败，请稍后重试";
}

async function clearSessionQueryParams(): Promise<void> {
  const route = router?.currentRoute?.value;
  if (!route) {
    return;
  }
  const entries = Object.entries(route.query ?? {});
  const keptEntries = entries.filter(([key]) => !/session/i.test(key));
  if (keptEntries.length === entries.length) {
    return;
  }
  try {
    await router?.replace({
      path: route.path,
      query: Object.fromEntries(keptEntries),
      hash: route.hash,
    });
  } catch {
    // 忽略路由参数清理失败
  }
}

async function confirmDeleteDialog(): Promise<void> {
  if (deleteLoading.value || !deleteTarget.value) {
    return;
  }
  const target = deleteTarget.value;
  const sessionId = target.session_id;
  if (awaitingReply.value && currentSession.value?.session_id === sessionId) {
    deleteError.value = "当前对话正在生成回复，请稍候再删除";
    ElMessage.warning("当前对话正在生成回复，请稍候再删除");
    return;
  }
  deleteLoading.value = true;
  deleteError.value = "";
  try {
    await agentApi.deleteSession(sessionId);
    const wasCurrent = currentSession.value?.session_id === sessionId;
    const targetIndex = sessions.value.findIndex((item) => item.session_id === sessionId);
    const remaining = sessions.value.filter((item) => item.session_id !== sessionId);
    sessions.value = remaining;
    sessionsTotal.value = Math.max(0, sessionsTotal.value - 1);
    if (sessionFirstAskTitles.value[sessionId] !== undefined) {
      const nextTitles = { ...sessionFirstAskTitles.value };
      delete nextTitles[sessionId];
      sessionFirstAskTitles.value = nextTitles;
    }
    deleteTarget.value = null;
    deleteError.value = "";
    ElMessage.success("对话已删除");
    if (wasCurrent) {
      if (remaining.length > 0) {
        const nextIndex = targetIndex >= 0 ? targetIndex : 0;
        const nextSession = remaining[nextIndex] ?? remaining[nextIndex - 1] ?? remaining[0];
        await handleSelectSession(nextSession.session_id);
      } else {
        startNewDraftSession();
        await clearSessionQueryParams();
      }
    }
  } catch (error) {
    deleteError.value = deleteErrorMessage(error);
  } finally {
    deleteLoading.value = false;
  }
}

async function handleAskCitation(payload: { title: string; chunkId: number | null }): Promise<void> {
  const title = (payload?.title ?? "").trim().replace(/^《+/, "").replace(/》+$/, "").trim().slice(0, 30);
  if (!title) {
    return;
  }
  const existingDraft = draft.value.trim();
  if (!existingDraft) {
    draft.value = `请结合《${title}》中的相关记载，进一步说明：`;
  } else {
    draft.value = `${draft.value.trimEnd()}\n接着想了解《${title}》：`;
  }
  await focusChatInput();
}

function exportCurrentSessionMarkdown(): void {
  if (messages.value.length === 0) {
    return;
  }
  const sessionTitle = exportSessionTitle.value;
  const markdown = buildSessionMarkdownExport({
    sessionTitle,
    messages: messages.value.map((message) => ({
      sender: message.sender,
      content: message.content,
      sequence: message.sequence,
    })),
    citationTitles: citationTitlesForExport.value,
  });
  const filename = previewExportFilename.value;
  let objectUrl: string | null = null;
  let anchor: HTMLAnchorElement | null = null;
  try {
    const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
    objectUrl = URL.createObjectURL(blob);
    anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    anchor.style.display = "none";
    document.body.appendChild(anchor);
    anchor.click();
  } catch {
    // 忽略下载环境异常，不影响当前会话
  } finally {
    try {
      anchor?.remove();
    } catch {
      // ignore cleanup errors
    }
    if (objectUrl) {
      try {
        URL.revokeObjectURL(objectUrl);
      } catch {
        // ignore cleanup errors
      }
    }
  }
}

function openExportDialog(): void {
  if (messages.value.length === 0) {
    return;
  }
  exportDialogVisible.value = true;
  void focusExportModalCancel();
}

function closeExportDialog(): void {
  exportDialogVisible.value = false;
  restoreFocusAfterModalClose(".export-chat-btn");
}

async function confirmExportDownload(): Promise<void> {
  exportCurrentSessionMarkdown();
  exportDialogVisible.value = false;
  restoreFocusAfterModalClose(".export-chat-btn");
  await nextTick();
  ElMessage.success("问答记录已导出");
}

function openDoc(chunkId: number): void {
  drawerChunkId.value = chunkId;
  docDrawerVisible.value = true;
}

function handleSessionPageChange(page: number): void {
  void loadSessions(page);
}

function refreshSessionList(): void {
  void loadSessions(sessionsPage.value);
}

function handleTimeoutContinue(): void {
  void startNewSessionWithDraft();
}

function clearProgrammaticScrollTimer(): void {
  if (programmaticScrollTimer !== null) {
    clearTimeout(programmaticScrollTimer);
    programmaticScrollTimer = null;
  }
}

function markProgrammaticScroll(target: number): void {
  programmaticScrollTarget = target;
  clearProgrammaticScrollTimer();
  programmaticScrollTimer = setTimeout(() => {
    programmaticScrollTarget = null;
    programmaticScrollTimer = null;
  }, 150);
}

async function scrollChatToBottom(): Promise<void> {
  await nextTick();
  const container = chatScrollContainer.value;
  if (!container) {
    return;
  }
  container.scrollTop = container.scrollHeight;
  markProgrammaticScroll(container.scrollTop);
}

function capturePendingQuestionAnchor(): void {
  const container = chatScrollContainer.value;
  pendingQuestionEl = null;
  if (!container) {
    return;
  }
  const lastUserMessage = [...messages.value].reverse().find((message) => message.sender === "user");
  if (lastUserMessage) {
    const matched = container.querySelector<HTMLElement>(
      `.chat-message-item[data-sender="user"][data-message-id="${lastUserMessage.message_id}"]`,
    );
    if (matched) {
      pendingQuestionEl = matched;
      return;
    }
  }
  const userItems = container.querySelectorAll<HTMLElement>('.chat-message-item[data-sender="user"]');
  pendingQuestionEl = userItems[userItems.length - 1] ?? null;
}

function handleChatScroll(): void {
  const container = chatScrollContainer.value;
  if (!container) {
    return;
  }
  if (programmaticScrollTarget !== null) {
    const matchesProgrammaticTarget = Math.abs(container.scrollTop - programmaticScrollTarget) <= 1;
    programmaticScrollTarget = null;
    clearProgrammaticScrollTimer();
    if (matchesProgrammaticTarget) {
      return;
    }
  }
  if (!awaitingReply.value) {
    return;
  }
  const distanceToBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
  if (distanceToBottom > 100) {
    userScrolledUp = true;
  } else if (distanceToBottom <= 80) {
    userScrolledUp = false;
  }
}

function locatePendingQuestionEl(container: HTMLElement): HTMLElement | null {
  if (pendingQuestionEl && container.contains(pendingQuestionEl)) {
    return pendingQuestionEl;
  }
  const userItems = container.querySelectorAll<HTMLElement>('.chat-message-item[data-sender="user"]');
  return userItems[userItems.length - 1] ?? null;
}

async function positionAfterReplyCompletion(): Promise<void> {
  await nextTick();
  await nextTick();
  const container = chatScrollContainer.value;
  if (!container) {
    pendingQuestionEl = null;
    return;
  }
  if (userScrolledUp) {
    pendingQuestionEl = null;
    return;
  }
  capturePendingQuestionAnchor();
  const agentItems = container.querySelectorAll<HTMLElement>('.chat-message-item[data-sender="agent"]');
  const lastAgentItem = agentItems[agentItems.length - 1] ?? null;
  const answerBody = lastAgentItem?.querySelector<HTMLElement>(".chat-bubble-text") ?? null;
  const bodyRectHeight = answerBody?.getBoundingClientRect().height ?? 0;
  const fallbackHeight = answerBody?.scrollHeight ?? lastAgentItem?.getBoundingClientRect().height ?? 0;
  const answerHeight = bodyRectHeight > 0 ? bodyRectHeight : fallbackHeight;
  if (answerHeight > container.clientHeight) {
    const questionEl = locatePendingQuestionEl(container);
    if (questionEl) {
      const containerRect = container.getBoundingClientRect();
      const questionRect = questionEl.getBoundingClientRect();
      const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
      const targetScrollTop = Math.min(
        Math.max(container.scrollTop + (questionRect.top - containerRect.top) - 16, 0),
        maxScroll,
      );
      container.scrollTop = targetScrollTop;
      markProgrammaticScroll(container.scrollTop);
      pendingQuestionEl = null;
      return;
    }
  }
  pendingQuestionEl = null;
  await scrollChatToBottom();
}

async function beginPendingReplyScroll(): Promise<void> {
  userScrolledUp = false;
  await nextTick();
  capturePendingQuestionAnchor();
  await scrollChatToBottom();
  capturePendingQuestionAnchor();
}

let selectScrollSeq = 0;

async function handleSelectSession(sessionId: number): Promise<void> {
  const seq = ++selectScrollSeq;
  await selectSession(sessionId);
  if (seq !== selectScrollSeq) {
    return;
  }
  if (currentSession.value?.session_id === sessionId) {
    cacheFirstAskTitle(sessionId, messages.value);
    userScrolledUp = false;
    await nextTick();
    capturePendingQuestionAnchor();
    await scrollChatToBottom();
  }
}

async function handleSubmitDraft(): Promise<void> {
  if (!canSubmit.value) {
    return;
  }
  await submitDraft();
  if (awaitingReply.value) {
    await beginPendingReplyScroll();
  }
}

async function handleRetryLastRequest(): Promise<void> {
  await retryLastRequest();
  if (awaitingReply.value) {
    await beginPendingReplyScroll();
  }
}

async function handleSendCurrentInsteadOfRetry(): Promise<void> {
  await sendEditedDraftInsteadOfRetry();
  if (awaitingReply.value) {
    await beginPendingReplyScroll();
  }
}

function handleInputKeydown(event: Event | KeyboardEvent): void {
  if (!(event instanceof KeyboardEvent)) {
    return;
  }
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (event.isComposing || event.keyCode === 229) {
      return;
    }
    void handleSubmitDraft();
  }
}

watch(sending, (value) => {
  if (value) {
    politeAnnouncement.value = "";
  }
});

watch(
  () => currentSession.value?.session_id,
  () => {
    politeAnnouncement.value = "";
  },
);

watch(messages, (list) => {
  const session = currentSession.value;
  if (session) {
    cacheFirstAskTitle(session.session_id, list);
  }
});

watch(infoNotice, (value) => {
  if (value === "已为您另启新对话继续追问，原对话记录已保留" && !docDrawerVisible.value) {
    politeAnnouncement.value = "已另启新对话，可继续追问。";
  }
});

watch(awaitingReply, (newValue, oldValue) => {
  if (oldValue && !newValue) {
    if (currentSession.value?.status === "completed" && !docDrawerVisible.value) {
      politeAnnouncement.value = "本轮 AI 回复已完成，可继续提问。";
    }
    void positionAfterReplyCompletion();
  }
});

onScopeDispose(() => {
  clearProgrammaticScrollTimer();
});

onMounted(() => {
  void loadSessions(1);
});
</script>

<template>
  <div class="page-container ai-assistant-root-scope" data-testid="ai-assistant-root">
    <div class="assistant-grid">
      <aside class="card session-sidebar side-panel" data-testid="chat-session-sidebar" aria-label="历史对话">
        <button type="button" class="btn-new" :disabled="sending" aria-label="新建对话" @click="startNewDraftSession">
          <span class="btn-new-left">
            <AppIcon name="plus" :size="15" />
            <span>新建对话</span>
          </span>
        </button>

        <div class="sidebar-toolbar">
          <ElButton size="small" link :disabled="sessionsLoading" @click="loadSessions(sessionsPage)">
            刷新列表
          </ElButton>
        </div>

        <h2 class="session-sidebar-title">
          <span>最近对话</span>
          <span class="side-label-note">{{ sessionsTotal > 0 ? `${sessionsTotal} 条` : "对话类型：工艺问答" }}</span>
        </h2>

        <p v-if="sessionsError" class="side-error">{{ sessionsError }}</p>

        <div v-if="sessionsLoading && sessions.length === 0" class="session-empty">
          <p class="session-empty-title">正在加载历史对话…</p>
        </div>

        <div v-else-if="sessions.length > 0" class="session-list">
          <div v-for="item in sessions" :key="item.session_id" class="session-item-row">
            <button
              type="button"
              class="session-item session-row"
              :class="{ active: currentSession?.session_id === item.session_id }"
              :aria-current="currentSession?.session_id === item.session_id ? 'true' : undefined"
              @click="handleSelectSession(item.session_id)"
            >
              <span class="session-title-text" :title="displaySessionTitle(item)">{{ displaySessionTitle(item) }}</span>
              <span class="s-meta">
                <ElTag size="small" :type="getChatSessionStatusMeta(item.status).tagType">
                  {{ getChatSessionStatusMeta(item.status).label }}
                </ElTag>
                <span class="s-time tabular-nums">{{ formatDateTime(item.updated_at) }}</span>
              </span>
            </button>
            <button
              type="button"
              class="session-rename-icon-btn"
              aria-label="重命名会话"
              title="重命名对话"
              @click.stop="startRename(item)"
            >
              <svg
                viewBox="0 0 16 16"
                width="12"
                height="12"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M11 2.5l2.5 2.5L6 12.5H3.5V10z" />
                <path d="M9.5 4l2.5 2.5" />
              </svg>
            </button>
            <button
              type="button"
              class="session-delete-icon-btn"
              :data-session-delete-id="item.session_id"
              aria-label="删除会话"
              title="删除对话"
              @click.stop="startDelete(item)"
            >
              <svg
                viewBox="0 0 16 16"
                width="12"
                height="12"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M2.5 4.5h11" />
                <path d="M6 4.5V3a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v1.5" />
                <path d="M4 4.5l.6 8a1 1 0 0 0 1 .9h4.8a1 1 0 0 0 1-.9l.6-8" />
                <path d="M6.5 7v4M9.5 7v4" />
              </svg>
            </button>
          </div>
        </div>

        <div v-else class="session-empty">
          <p class="session-empty-title">暂无历史对话</p>
          <p class="session-empty-hint">发送第一个问题后，对话记录会保存在这里。</p>
        </div>

        <p v-if="sessionsTotal > 0 && sessionsTotal <= sessionsPageSize" class="session-total-note">
          共 {{ sessionsTotal }} 条会话，已显示全部
        </p>
        <div v-else-if="sessionsTotal > sessionsPageSize" class="session-pagination">
          <span class="session-page-indicator tabular-nums">第 {{ sessionsPage }} / {{ sessionPageCount }} 页</span>
          <ElPagination
            size="small"
            layout="prev, next"
            :page-size="sessionsPageSize"
            :total="sessionsTotal"
            :current-page="sessionsPage"
            @current-change="handleSessionPageChange"
          />
        </div>

        <div class="side-foot">
          <AppIcon name="shield" :size="15" class="side-foot-icon" />
          <span>仅作只读检索 · 不执行发布操作</span>
        </div>
      </aside>

      <main class="card chat-main-panel main-stage" data-testid="chat-main-panel">
        <div v-if="showWelcome" class="empty-hero">
          <div class="eyebrow">非遗工艺知识库 · 智能问答</div>
          <h1 class="hero-title ai-welcome-heading">寻艺问技，有据可循</h1>
          <p class="hero-sub">依托平台工艺文献库与作品档案作答，每则回答均附可核对的原文出处。</p>

          <div class="composer chat-input-area empty-composer" data-testid="chat-input-area">
            <div class="chat-input-label-row">
              <label for="chat-message-input" class="chat-input-label">提问内容</label>
              <span class="chat-input-hint">Enter 发送 · Shift+Enter 换行</span>
            </div>
            <ElInput
              id="chat-message-input"
              ref="chatInputRef"
              v-model="draft"
              class="composer-input"
              type="textarea"
              :rows="3"
              resize="none"
              maxlength="4000"
              show-word-limit
              :placeholder="inputPlaceholder"
              :disabled="inputLocked"
              @keydown="handleInputKeydown"
            />
            <div class="composer-bar">
              <div class="tool-chips">
                <span class="tool-chip">
                  <AppIcon name="search" :size="13" class="tool-chip-icon" />
                  <span>知识库检索</span>
                </span>
                <span class="tool-chip">
                  <AppIcon name="layers" :size="13" class="tool-chip-icon" />
                  <span>作品查询</span>
                </span>
                <span class="tool-chip">
                  <AppIcon name="book" :size="13" class="tool-chip-icon" />
                  <span>出处可核对</span>
                </span>
              </div>
              <div class="send-zone">
                <ElButton
                  type="primary"
                  native-type="button"
                  class="send-btn"
                  :loading="sending"
                  :disabled="!canSubmit"
                  @click="handleSubmitDraft"
                >
                  发送
                </ElButton>
              </div>
            </div>
          </div>

          <div class="suggest-label">
            <span>不妨这样问</span>
            <span class="suggest-sep" aria-hidden="true">|</span>
            <span>点击可填入输入框，核对后再发送</span>
          </div>

          <div class="suggest-grid">
            <button
              v-for="item in presets"
              :key="item.tag"
              type="button"
              class="suggest-card preset-question-btn"
              @click="applyPreset(item.text)"
            >
              <span class="suggest-text">
                <span class="suggest-tag">{{ item.tag }}</span>
                {{ item.text }}
              </span>
              <AppIcon name="arrow-up-right" :size="15" class="suggest-arrow" />
            </button>
          </div>

          <section class="prompt-playbook-section" aria-labelledby="prompt-playbook-heading">
            <h2 id="prompt-playbook-heading" class="prompt-playbook-title">结构化提问框架（填入后可修改再发送）</h2>
            <div class="prompt-playbook-grid">
              <button
                v-for="item in promptPlaybooks"
                :key="item.title"
                type="button"
                class="prompt-playbook-card"
                title="将模板填入输入框"
                @click="applyPlaybook(item.prompt)"
              >
                <strong class="playbook-title">{{ item.title }}</strong>
                <span class="playbook-desc">{{ item.description }}</span>
              </button>
            </div>
          </section>
        </div>

        <div v-else class="chat-conversation">
          <div class="ctx-bar">
            <div class="ctx-title">
              <span class="crumb">历史对话 /</span>
              <span class="ctx-name">
                {{ currentSession ? displaySessionTitle(currentSession) : "新对话" }}
              </span>
            </div>
            <div class="ctx-tools">
              <div v-if="currentSession" class="ctx-stats">
                <ElTag v-if="currentStatusMeta" :type="currentStatusMeta.tagType" size="small">
                  {{ currentStatusMeta.label }}
                </ElTag>
                <span class="tabular-nums">{{ sessionStatsText }}</span>
              </div>
              <button
                v-if="currentSession"
                type="button"
                class="rename-session-top-btn"
                @click="startRename(currentSession)"
              >
                重命名
              </button>
              <button
                v-if="currentSession || messages.length > 0"
                type="button"
                class="export-chat-btn"
                :disabled="messages.length === 0"
                @click="openExportDialog"
              >
                导出问答
              </button>
            </div>
          </div>

          <div
            v-if="errorNotice || infoNotice || hasDegradedSearch || replyTimedOut || detailError"
            class="chat-banners"
          >
            <ElAlert
              v-if="errorNotice"
              type="error"
              class="chat-error-banner"
              :closable="false"
              :title="errorTitle(errorNotice.kind)"
            >
              <div class="chat-banner-body">
                <p class="chat-banner-message">{{ errorNotice.message }}</p>
                <p v-if="errorNotice.kind === 'budget'" class="chat-banner-hint">
                  可在额度恢复后重新发送，页面不会自动重试。
                </p>
                <p v-if="showRetryDraftChoice" class="chat-banner-hint retry-draft-hint">
                  输入框已有新草稿：重发上次提问成功后仍会为您保留当前草稿，也可改发当前输入。
                  <span v-if="retryPendingPreview" class="retry-pending-preview"
                    >上次提问：{{ retryPendingPreview }}</span
                  >
                </p>
                <div class="chat-banner-actions">
                  <ElButton
                    v-if="
                      retryableRequest &&
                      !inputLocked &&
                      (errorNotice.kind === 'timeout' || errorNotice.kind === 'network')
                    "
                    type="primary"
                    size="small"
                    @click="handleRetryLastRequest"
                  >
                    重试上次提问
                  </ElButton>
                  <button
                    v-if="showRetryDraftChoice"
                    type="button"
                    class="send-current-draft-btn"
                    :disabled="sending"
                    @click="handleSendCurrentInsteadOfRetry"
                  >
                    发送当前输入的新草稿
                  </button>
                  <ElButton
                    v-if="errorNotice.kind === 'idempotency'"
                    link
                    type="primary"
                    size="small"
                    @click="refreshSessionList"
                  >
                    刷新对话列表
                  </ElButton>
                  <ElButton
                    v-if="errorNotice.kind === 'timeout' || errorNotice.kind === 'network'"
                    size="small"
                    @click="refreshCurrent"
                  >
                    重新获取状态
                  </ElButton>
                  <ElButton
                    v-if="
                      errorNotice.kind === 'budget' || errorNotice.kind === 'conflict' || errorNotice.kind === 'network'
                    "
                    link
                    type="primary"
                    size="small"
                    @click="handleTimeoutContinue"
                  >
                    开启新对话继续
                  </ElButton>
                </div>
              </div>
            </ElAlert>

            <ElAlert
              v-if="infoNotice && !errorNotice"
              type="info"
              class="chat-info-banner el-alert--info"
              role="note"
              :closable="false"
              :title="infoNotice"
            />

            <ElAlert
              v-if="hasDegradedSearch"
              type="warning"
              class="chat-degraded-banner"
              :closable="false"
              title="本次检索已切换为关键词匹配，结果可能不够完整"
            />

            <ElAlert
              v-if="replyTimedOut"
              type="warning"
              class="chat-timeout-banner"
              :closable="false"
              title="等待答复超过 90 秒，已暂停自动更新"
            >
              <div class="chat-banner-body">
                <p class="chat-banner-message">请重新获取状态确认，或开启新对话继续（不要重复提交同一问题）。</p>
                <div class="chat-banner-actions">
                  <ElButton size="small" @click="refreshCurrent">重新获取状态</ElButton>
                  <ElButton type="primary" size="small" @click="handleTimeoutContinue">开启新对话继续</ElButton>
                </div>
              </div>
            </ElAlert>

            <ElAlert v-if="detailError" type="error" class="chat-error-banner" :closable="false" :title="detailError" />
          </div>

          <div v-if="detailLoading" class="chat-loading-state">正在加载历史会话…</div>

          <div v-else ref="chatScrollContainer" class="chat-scroll" @scroll="handleChatScroll">
            <template v-if="grouped.turns.length">
              <div v-for="group in grouped.turns" :key="group.key" class="chat-turn-group">
                <div
                  v-for="msg in group.messages"
                  :key="msg.message_id"
                  class="chat-message-item"
                  :data-sender="msg.sender"
                  :data-message-id="msg.message_id"
                >
                  <template v-if="msg.sender === 'user'">
                    <div class="chat-bubble chat-bubble--user">
                      <div class="chat-bubble-text">{{ msg.content }}</div>
                    </div>
                    <span class="chat-message-meta">
                      我 · <span class="tabular-nums">{{ formatDateTime(msg.created_at) }}</span>
                    </span>
                  </template>
                  <template v-else-if="msg.sender === 'agent'">
                    <div class="ai-row">
                      <div class="ai-avatar" aria-hidden="true">遗</div>
                      <div class="ai-body">
                        <div class="ai-name">
                          遗脉智能助手 ·
                          <span class="tabular-nums">{{ formatDateTime(msg.created_at) }}</span>
                        </div>
                        <div class="chat-bubble-text chat-md-body">
                          <template
                            v-for="(block, blockIndex) in richBlocksByMessageId.get(msg.message_id) ?? []"
                            :key="`${msg.message_id}-${blockIndex}`"
                          >
                            <p v-if="block.type === 'paragraph'" class="chat-md-p">
                              <template v-for="(segments, itemIndex) in block.items" :key="`p-${itemIndex}`">
                                <template v-for="(seg, segIndex) in segments" :key="`ps-${segIndex}`">
                                  <strong v-if="seg.type === 'strong'" class="chat-md-strong">{{ seg.text }}</strong>
                                  <code v-else-if="seg.type === 'code'" class="chat-md-code">{{ seg.text }}</code>
                                  <em v-else-if="seg.type === 'em'">{{ seg.text }}</em>
                                  <span v-else>{{ seg.text }}</span>
                                </template>
                              </template>
                            </p>
                            <ul v-else-if="block.type === 'ul'" class="chat-md-list">
                              <li v-for="(segments, itemIndex) in block.items" :key="`uli-${itemIndex}`">
                                <template v-for="(seg, segIndex) in segments" :key="`us-${segIndex}`">
                                  <strong v-if="seg.type === 'strong'" class="chat-md-strong">{{ seg.text }}</strong>
                                  <code v-else-if="seg.type === 'code'" class="chat-md-code">{{ seg.text }}</code>
                                  <em v-else-if="seg.type === 'em'">{{ seg.text }}</em>
                                  <span v-else>{{ seg.text }}</span>
                                </template>
                              </li>
                            </ul>
                            <ol
                              v-else-if="block.type === 'ol'"
                              class="chat-md-list"
                              :start="block.start && block.start > 1 ? block.start : undefined"
                            >
                              <li v-for="(segments, itemIndex) in block.items" :key="`oli-${itemIndex}`">
                                <template v-for="(seg, segIndex) in segments" :key="`os-${segIndex}`">
                                  <strong v-if="seg.type === 'strong'" class="chat-md-strong">{{ seg.text }}</strong>
                                  <code v-else-if="seg.type === 'code'" class="chat-md-code">{{ seg.text }}</code>
                                  <em v-else-if="seg.type === 'em'">{{ seg.text }}</em>
                                  <span v-else>{{ seg.text }}</span>
                                </template>
                              </li>
                            </ol>
                          </template>
                        </div>
                      </div>
                    </div>
                  </template>
                  <template v-else>
                    <div class="chat-system-note">
                      <div class="chat-bubble-text">{{ msg.content }}</div>
                    </div>
                  </template>
                </div>

                <div v-if="group.toolCalls.length" class="chat-turn-tools">
                  <div class="chat-turn-tools-title">本轮检索与引用依据（{{ group.toolCalls.length }}）</div>
                  <ChatToolCallCard
                    v-for="call in group.toolCalls"
                    :key="call.id"
                    :tool-call="call"
                    @show-doc="openDoc"
                    @ask-citation="handleAskCitation"
                  />
                </div>
              </div>
            </template>

            <div v-if="pendingTools.length" class="chat-turn-tools">
              <div class="chat-turn-tools-title">最新调用记录（{{ pendingTools.length }}）</div>
              <p v-if="awaitingReply" class="chat-pending-hint">正在检索并查询相关记录…</p>
              <ChatToolCallCard
                v-for="call in pendingTools"
                :key="`pending-${call.id}`"
                :tool-call="call"
                @show-doc="openDoc"
                @ask-citation="handleAskCitation"
              />
            </div>

            <div v-if="sending && !messages.length" class="chat-loading-state">正在提交问题…</div>
          </div>

          <div v-if="awaitingReply" class="reply-status-card">
            <div class="reply-status-head">
              <div class="reply-status-title">
                <span class="reply-dot" aria-hidden="true"></span>
                <span>正在检索文献并整理答复</span>
              </div>
              <span class="reply-status-conn">{{ connectionLabel }}</span>
            </div>
            <p class="reply-status-step">
              {{ currentStepLabel }} ·
              <span class="tabular-nums">{{ sessionProgressPercent }}%</span>
            </p>
            <div
              class="progress-bar-track"
              role="progressbar"
              :aria-valuenow="sessionProgressPercent"
              aria-valuemin="0"
              aria-valuemax="100"
              aria-label="答复整理进度"
            >
              <div class="progress-bar-fill" :style="{ width: `${sessionProgressPercent}%` }" />
            </div>
            <div class="reply-status-foot">
              <span class="small muted">{{ transportHint || "正在等待答复返回，可稍候或刷新状态。" }}</span>
              <ElButton link type="primary" size="small" @click="refreshCurrent">刷新状态</ElButton>
            </div>
          </div>

          <div class="composer chat-input-area bottom-composer" data-testid="chat-input-area">
            <div class="chat-input-label-row">
              <label for="chat-message-input" class="chat-input-label">提问内容</label>
              <span class="chat-input-hint">Enter 发送，Shift+Enter 换行</span>
            </div>
            <ElInput
              id="chat-message-input"
              ref="chatInputRef"
              v-model="draft"
              class="composer-input"
              type="textarea"
              :rows="3"
              resize="none"
              maxlength="4000"
              show-word-limit
              :placeholder="inputPlaceholder"
              :disabled="inputLocked"
              @keydown="handleInputKeydown"
            />
            <div class="chat-input-actions">
              <span class="chat-input-mode">
                {{
                  currentSession
                    ? currentSession.status === "completed"
                      ? "当前在同一对话内继续追问"
                      : currentSession.status === "active"
                        ? "当前对话正在进行中"
                        : "发送后将开启新的对话"
                    : "发送后将开启新的对话"
                }}
              </span>
              <ElButton
                type="primary"
                native-type="button"
                class="send-btn"
                :loading="sending"
                :disabled="!canSubmit"
                @click="handleSubmitDraft"
              >
                发送
              </ElButton>
            </div>
          </div>
        </div>

        <div class="empty-foot">
          <AppIcon name="shield" :size="13" class="empty-foot-icon" />
          <span>引用出处逐条可核对 · 仅作只读检索，不改动作品数据</span>
        </div>
      </main>
    </div>

    <div class="chat-live-region sr-only" role="status" aria-live="polite" aria-atomic="true">
      {{ politeAnnouncement }}
    </div>

    <KnowledgeDocDrawer
      :model-value="docDrawerVisible"
      :chunk-id="drawerChunkId"
      @update:model-value="docDrawerVisible = $event"
    />

    <div v-if="renamingSessionId !== null" class="chat-modal-backdrop rename-modal-backdrop" @click.self="cancelRename">
      <section
        ref="renameModalRef"
        class="chat-modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="rename-modal-title"
      >
        <h3 id="rename-modal-title" class="modal-title">重命名对话</h3>
        <p class="modal-desc">为这段对话设置一个便于查找的名称，保存后将同步到服务端。</p>
        <ElInput
          v-model="renameDraft"
          size="default"
          maxlength="60"
          class="session-rename-input"
          aria-label="会话标题"
          @keydown="handleRenameKeydown"
        />
        <p v-if="renameError" class="rename-error-text" role="alert">{{ renameError }}</p>
        <div class="modal-actions">
          <button type="button" class="rename-cancel-btn" :disabled="renameSaving" @click="cancelRename">取消</button>
          <button
            type="button"
            class="rename-confirm-btn"
            :disabled="renameSaving || !renameDraft.trim()"
            @click="confirmRename"
          >
            {{ renameSaving ? "保存中…" : "保存" }}
          </button>
        </div>
      </section>
    </div>

    <div v-if="exportDialogVisible" class="chat-modal-backdrop export-modal-backdrop" @click.self="closeExportDialog">
      <section
        ref="exportModalRef"
        class="chat-modal-card export-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-modal-title"
      >
        <h3 id="export-modal-title" class="modal-title">导出问答记录</h3>
        <p class="modal-desc">
          将把当前对话的提问、回答与引用来源汇总整理为 Markdown 文档，仅下载保存到您的本机设备，不会修改对话内容。
        </p>
        <ul class="export-summary-list">
          <li>导出格式：Markdown（.md）</li>
          <li>消息条数：{{ messages.length }} 条</li>
          <li>引用来源：{{ uniqueCitationTitleCount }} 条</li>
        </ul>
        <p class="export-filename-preview">预计文件名：{{ previewExportFilename }}</p>
        <div class="modal-actions">
          <button type="button" class="export-cancel-btn" @click="closeExportDialog">取消</button>
          <button type="button" class="export-confirm-btn" @click="confirmExportDownload">确认导出</button>
        </div>
      </section>
    </div>

    <div v-if="deleteTarget" class="chat-modal-backdrop delete-modal-backdrop" @click.self="cancelDeleteDialog">
      <section
        ref="deleteModalRef"
        class="chat-modal-card delete-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-modal-title"
      >
        <h3 id="delete-modal-title" class="modal-title">删除对话</h3>
        <p class="modal-desc delete-modal-desc">
          确认删除对话「{{ displaySessionTitle(deleteTarget) }}」？删除后该对话将从列表中移除。
        </p>
        <p v-if="deleteError" class="delete-error-text" role="alert">{{ deleteError }}</p>
        <div class="modal-actions">
          <button type="button" class="delete-cancel-btn" :disabled="deleteLoading" @click="cancelDeleteDialog">
            取消
          </button>
          <button type="button" class="delete-confirm-btn" :disabled="deleteLoading" @click="confirmDeleteDialog">
            {{ deleteLoading ? "删除中…" : "确认删除" }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.ai-assistant-root-scope.page-container {
  max-width: 1380px;
  padding: 26px 36px 32px;
}

.ai-assistant-root-scope .ai-welcome-heading,
.ai-assistant-root-scope .session-sidebar-title {
  text-wrap: balance;
}

.ai-assistant-root-scope .assistant-grid {
  display: grid;
  grid-template-columns: 272px minmax(0, 1fr);
  gap: 22px;
  align-items: stretch;
}

.ai-assistant-root-scope .side-panel {
  display: flex;
  min-height: 430px;
  flex-direction: column;
  padding: 14px;
  background: rgba(253, 252, 249, 0.65);
  border: 1px solid var(--hl-border);
  border-radius: 14px;
  box-shadow: none;
}

.ai-assistant-root-scope .btn-new {
  display: flex;
  width: 100%;
  height: 40px;
  align-items: center;
  justify-content: center;
  padding: 0 14px;
  color: #fff;
  background: var(--hl-primary);
  border: none;
  border-radius: 9px;
  box-shadow: 0 2px 6px rgba(31, 61, 92, 0.16);
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
}

.ai-assistant-root-scope .btn-new:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.ai-assistant-root-scope .btn-new-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ai-assistant-root-scope .sidebar-toolbar {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}

.ai-assistant-root-scope .session-sidebar-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 14px 6px 8px;
  color: var(--hl-muted);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.1em;
  line-height: 1.4;
}

.ai-assistant-root-scope .side-label-note {
  font-weight: 400;
  letter-spacing: 0;
}

.ai-assistant-root-scope .side-error {
  margin: 4px 4px 8px;
  color: var(--hl-danger);
  font-size: 12px;
  line-height: 1.5;
}

.ai-assistant-root-scope .session-list {
  display: flex;
  min-height: 0;
  max-height: none;
  flex: 1 1 0;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  padding-right: 3px;
}

.ai-assistant-root-scope .session-item-row {
  position: relative;
  display: block;
}

.ai-assistant-root-scope .session-item-row .session-item {
  width: 100%;
  min-width: 0;
}

.ai-assistant-root-scope .session-rename-icon-btn,
.ai-assistant-root-scope .session-delete-icon-btn {
  position: absolute;
  top: 7px;
  display: inline-flex;
  width: 24px;
  height: 24px;
  align-items: center;
  justify-content: center;
  padding: 0;
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  transition:
    opacity 160ms ease,
    background-color 160ms ease,
    color 160ms ease;
}

.ai-assistant-root-scope .session-rename-icon-btn {
  right: 7px;
  color: var(--hl-muted-strong);
  opacity: 0.62;
}

.ai-assistant-root-scope .session-delete-icon-btn {
  right: 33px;
  color: var(--hl-muted-strong);
  opacity: 0.62;
}

.ai-assistant-root-scope .session-item-row:hover .session-rename-icon-btn,
.ai-assistant-root-scope .session-item-row:focus-within .session-rename-icon-btn,
.ai-assistant-root-scope .session-rename-icon-btn:focus-visible {
  opacity: 1;
  color: var(--hl-primary);
  background: var(--hl-primary-soft);
}

.ai-assistant-root-scope .session-item-row:hover .session-delete-icon-btn,
.ai-assistant-root-scope .session-item-row:focus-within .session-delete-icon-btn,
.ai-assistant-root-scope .session-delete-icon-btn:focus-visible {
  opacity: 1;
  color: var(--hl-danger);
  background: var(--hl-vermilion-soft);
}

.ai-assistant-root-scope .session-rename-icon-btn:focus-visible,
.ai-assistant-root-scope .session-delete-icon-btn:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
}

.ai-assistant-root-scope .session-item {
  display: flex;
  width: 100%;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  color: var(--hl-text);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.ai-assistant-root-scope .session-item:hover {
  background-color: var(--hl-bg);
  border-color: var(--hl-line-strong);
}

.ai-assistant-root-scope .session-item.active {
  background-color: var(--hl-primary-soft);
  border-color: var(--hl-border);
  box-shadow: inset 2px 0 0 var(--hl-vermilion);
  color: var(--hl-text);
}

.ai-assistant-root-scope .session-item:focus-visible {
  outline-color: var(--hl-primary);
  outline-offset: 2px;
}

.ai-assistant-root-scope .session-item .session-title-text {
  display: block;
  overflow: hidden;
  padding-right: 60px;
  color: var(--hl-text);
  font-weight: 500;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-assistant-root-scope .session-item.active .session-title-text {
  color: var(--hl-primary);
}

.ai-assistant-root-scope .s-meta {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--hl-muted-strong);
  font-size: 11px;
  white-space: nowrap;
}

.ai-assistant-root-scope .s-time {
  white-space: nowrap;
}

.ai-assistant-root-scope .session-empty {
  display: flex;
  min-height: 220px;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  padding: 16px 14px;
  background: var(--hl-paper-soft);
  border: 1px dashed var(--hl-line-strong);
  border-radius: 10px;
}

.ai-assistant-root-scope .session-empty-title {
  margin: 0;
  color: var(--hl-text);
  font-size: 13px;
  font-weight: 600;
}

.ai-assistant-root-scope .session-empty-hint {
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.6;
}

.ai-assistant-root-scope .session-total-note {
  margin: 10px 0 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
  line-height: 1.5;
  text-align: left;
}

.ai-assistant-root-scope .session-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 8px;
  margin-top: 10px;
  white-space: nowrap;
}

.ai-assistant-root-scope .session-page-indicator {
  display: inline-flex;
  height: 24px;
  align-items: center;
  color: var(--hl-muted-strong);
  font-size: 11px;
  white-space: nowrap;
}

.ai-assistant-root-scope .session-pagination :deep(.el-pagination) {
  height: 24px;
  align-items: center;
  flex-wrap: nowrap;
  white-space: nowrap;
}

.ai-assistant-root-scope .side-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: auto;
  padding-top: 12px;
  padding-left: 4px;
  color: var(--hl-text-secondary);
  border-top: 1px solid var(--hl-border);
  font-size: 11.5px;
}

.ai-assistant-root-scope .side-foot-icon {
  flex: 0 0 auto;
  color: var(--hl-celadon);
}

.ai-assistant-root-scope .main-stage {
  display: flex;
  min-height: 742px;
  flex-direction: column;
  margin-top: 0;
  padding: 38px 44px 28px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 14px;
  box-shadow: 0 2px 8px rgba(32, 38, 34, 0.03);
}

.ai-assistant-root-scope .empty-hero {
  width: 100%;
  max-width: 800px;
  margin: 34px auto 0;
}

.ai-assistant-root-scope .eyebrow {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--hl-primary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.14em;
}

.ai-assistant-root-scope .eyebrow::before {
  content: "";
  width: 18px;
  height: 1.5px;
  background: var(--hl-vermilion);
}

.ai-assistant-root-scope .hero-title {
  margin: 14px 0 12px;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 34px;
  font-weight: 700;
  letter-spacing: 0.06em;
  line-height: 1.3;
}

.ai-assistant-root-scope .hero-sub {
  margin: 0 0 28px;
  color: var(--hl-text-secondary);
  font-size: 14px;
}

.ai-assistant-root-scope .composer {
  padding: 18px 20px 14px;
  background: #fff;
  border: 1px solid var(--hl-line-strong);
  border-radius: 16px;
  box-shadow:
    0 2px 4px rgba(32, 38, 34, 0.03),
    0 14px 34px rgba(31, 61, 92, 0.06);
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.ai-assistant-root-scope .composer:focus-within {
  border-color: var(--hl-primary);
  box-shadow:
    0 2px 4px rgba(32, 38, 34, 0.03),
    0 14px 34px rgba(31, 61, 92, 0.12);
}

.ai-assistant-root-scope .bottom-composer {
  margin-top: 14px;
  padding: 12px 16px 10px;
  box-shadow:
    0 2px 4px rgba(32, 38, 34, 0.03),
    0 10px 24px rgba(31, 61, 92, 0.05);
}

.ai-assistant-root-scope .composer :deep(.el-textarea__inner) {
  min-height: 60px;
  padding: 0;
  color: var(--hl-text);
  background: transparent;
  border: none;
  border-radius: 0;
  box-shadow: none;
  font-family: inherit;
  font-size: 15px;
  line-height: 1.6;
  resize: none;
}

.ai-assistant-root-scope .composer :deep(.el-textarea__inner::placeholder) {
  color: var(--hl-muted);
}

.ai-assistant-root-scope .composer :deep(.el-textarea__inner:focus),
.ai-assistant-root-scope .composer :deep(.el-textarea__inner:focus-visible) {
  box-shadow: none;
  outline: none;
}

.ai-assistant-root-scope .composer :deep(.el-input__count) {
  right: 2px;
  bottom: 0;
  color: var(--hl-muted);
  background: transparent;
  font-size: 10.5px;
}

.ai-assistant-root-scope .chat-input-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.ai-assistant-root-scope .chat-input-label {
  color: var(--hl-text);
  font-size: 12.5px;
  font-weight: 600;
}

.ai-assistant-root-scope .chat-input-hint {
  color: var(--hl-muted-strong);
  font-size: 11.5px;
}

.ai-assistant-root-scope .composer-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}

.ai-assistant-root-scope .tool-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ai-assistant-root-scope .tool-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  color: var(--hl-text-secondary);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 6px;
  font-size: 12px;
}

.ai-assistant-root-scope .tool-chip-icon {
  flex: 0 0 auto;
  color: var(--hl-primary);
}

.ai-assistant-root-scope .send-zone {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--hl-muted);
  font-size: 11.5px;
}

.ai-assistant-root-scope .send-btn {
  height: 34px;
  padding: 0 18px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.08em;
}

.ai-assistant-root-scope .chat-input-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}

.ai-assistant-root-scope .chat-input-mode {
  color: var(--hl-muted);
  font-size: 11.5px;
}

.ai-assistant-root-scope .suggest-label {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 26px 0 12px;
  color: var(--hl-muted);
  font-size: 12px;
}

.ai-assistant-root-scope .suggest-sep {
  color: var(--hl-line-strong);
}

.ai-assistant-root-scope .suggest-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.ai-assistant-root-scope .suggest-card,
.ai-assistant-root-scope .preset-question-btn {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 13px 14px;
  color: var(--hl-text);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    color 160ms ease,
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.ai-assistant-root-scope .preset-question-btn:hover {
  background-color: var(--hl-bg);
  border-color: var(--hl-line-strong);
}

.ai-assistant-root-scope .preset-question-btn:active {
  background-color: var(--hl-primary-soft);
  border-color: var(--hl-primary);
}

.ai-assistant-root-scope .preset-question-btn:focus-visible {
  outline-color: var(--hl-primary);
  outline-offset: 2px;
}

.ai-assistant-root-scope .suggest-text {
  display: inline-flex;
  min-width: 0;
  align-items: center;
}

.ai-assistant-root-scope .suggest-tag {
  margin-right: 7px;
  color: var(--hl-vermilion);
  font-family: var(--font-serif);
  font-weight: 700;
}

.ai-assistant-root-scope .suggest-arrow {
  flex: 0 0 auto;
  color: var(--hl-muted);
}

.ai-assistant-root-scope .prompt-playbook-section {
  margin-top: 22px;
}

.ai-assistant-root-scope .prompt-playbook-title {
  margin: 0 0 10px;
  color: var(--hl-text-secondary);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.ai-assistant-root-scope .prompt-playbook-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 10px;
}

.ai-assistant-root-scope .prompt-playbook-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 11px 13px;
  color: var(--hl-text);
  background: #fff;
  border: 1px solid var(--hl-border);
  border-radius: 10px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease;
}

.ai-assistant-root-scope .prompt-playbook-card:hover {
  background: var(--hl-paper-soft);
  border-color: var(--hl-line-strong);
}

.ai-assistant-root-scope .prompt-playbook-card:active {
  background: var(--hl-primary-soft);
  border-color: var(--hl-primary);
}

.ai-assistant-root-scope .prompt-playbook-card:focus-visible {
  outline-color: var(--hl-primary);
}

.ai-assistant-root-scope .playbook-title {
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
}

.ai-assistant-root-scope .playbook-desc {
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.55;
}

.ai-assistant-root-scope .chat-conversation {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.ai-assistant-root-scope .ctx-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--hl-border);
}

.ai-assistant-root-scope .ctx-title {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
  color: var(--hl-text);
  font-size: 14px;
  font-weight: 600;
}

.ai-assistant-root-scope .ctx-title .crumb {
  color: var(--hl-muted);
  font-weight: 400;
  white-space: nowrap;
}

.ai-assistant-root-scope .ctx-name {
  overflow: hidden;
  max-width: 360px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-assistant-root-scope .ctx-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px 12px;
}

.ai-assistant-root-scope .ctx-stats {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  color: var(--hl-text-secondary);
  font-size: 12px;
}

.ai-assistant-root-scope .rename-session-top-btn,
.ai-assistant-root-scope .export-chat-btn {
  display: inline-flex;
  height: 28px;
  align-items: center;
  padding: 0 10px;
  border: 1px solid var(--hl-border);
  border-radius: 7px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease,
    color 160ms ease;
}

.ai-assistant-root-scope .rename-session-top-btn {
  color: var(--hl-text-secondary);
  background: var(--hl-card-bg);
}

.ai-assistant-root-scope .rename-session-top-btn:hover {
  color: var(--hl-primary);
  background: var(--hl-primary-soft);
  border-color: var(--hl-primary);
}

.ai-assistant-root-scope .rename-session-top-btn:focus-visible,
.ai-assistant-root-scope .export-chat-btn:focus-visible {
  outline-color: var(--hl-primary);
}

.ai-assistant-root-scope .export-chat-btn {
  color: var(--hl-primary);
  background: var(--hl-paper-soft);
}

.ai-assistant-root-scope .export-chat-btn:hover:not(:disabled) {
  background: var(--hl-primary-soft);
  border-color: var(--hl-primary);
}

.ai-assistant-root-scope .export-chat-btn:disabled {
  color: var(--hl-muted);
  opacity: 0.6;
  cursor: not-allowed;
}

.ai-assistant-root-scope .chat-banners {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}

.ai-assistant-root-scope .chat-banners :deep(.el-alert) {
  border-radius: 8px;
}

.ai-assistant-root-scope .chat-banner-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ai-assistant-root-scope .chat-banner-message {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
}

.ai-assistant-root-scope .chat-banner-hint {
  margin: 0;
  color: var(--hl-muted-strong);
  font-size: 12px;
  line-height: 1.6;
}

.ai-assistant-root-scope .chat-banner-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ai-assistant-root-scope .retry-draft-hint {
  color: var(--hl-text-secondary);
}

.ai-assistant-root-scope .retry-pending-preview {
  display: inline-block;
  margin-left: 4px;
  color: var(--hl-muted-strong);
}

.ai-assistant-root-scope .send-current-draft-btn {
  height: 24px;
  padding: 0 10px;
  color: var(--hl-primary);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-primary);
  border-radius: 6px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
}

.ai-assistant-root-scope .send-current-draft-btn:hover:not(:disabled) {
  background: var(--hl-primary-soft);
}

.ai-assistant-root-scope .send-current-draft-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.ai-assistant-root-scope .send-current-draft-btn:focus-visible {
  outline-color: var(--hl-primary);
}

.ai-assistant-root-scope .chat-loading-state {
  padding: 36px 16px;
  color: var(--hl-muted);
  font-size: 13px;
  text-align: center;
}

.ai-assistant-root-scope .chat-scroll {
  display: flex;
  min-height: 240px;
  max-height: none;
  flex: 1 1 0;
  flex-direction: column;
  gap: 18px;
  overflow-y: auto;
  padding: 16px 4px;
}

.ai-assistant-root-scope .chat-turn-group {
  display: flex;
  width: 100%;
  max-width: 768px;
  flex-direction: column;
  gap: 12px;
  margin-inline: auto;
}

.ai-assistant-root-scope .chat-message-item {
  display: flex;
  flex-direction: column;
}

.ai-assistant-root-scope .chat-message-item[data-sender="user"] {
  align-items: flex-end;
}

.ai-assistant-root-scope .chat-message-item[data-sender="agent"] {
  align-items: stretch;
}

.ai-assistant-root-scope .chat-message-item[data-sender="system"] {
  align-items: center;
}

.ai-assistant-root-scope .chat-bubble--user {
  max-width: 80%;
  margin-left: auto;
  padding: 10px 16px;
  color: #fff;
  background: var(--hl-primary);
  border-radius: 14px 14px 3px 14px;
}

.ai-assistant-root-scope .chat-bubble-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.7;
  overflow-wrap: break-word;
  white-space: pre-wrap;
}

.ai-assistant-root-scope .chat-message-item[data-sender="agent"] .chat-bubble-text {
  width: 100%;
  max-inline-size: none;
  text-wrap: pretty;
}

.ai-assistant-root-scope .chat-md-body {
  white-space: normal;
}

.ai-assistant-root-scope .chat-md-p {
  margin: 0 0 8px;
  white-space: pre-line;
}

.ai-assistant-root-scope .chat-md-p:last-child {
  margin-bottom: 0;
}

.ai-assistant-root-scope .chat-md-list {
  margin: 0 0 8px;
  padding-left: 1.4em;
}

.ai-assistant-root-scope .chat-md-list:last-child {
  margin-bottom: 0;
}

.ai-assistant-root-scope .chat-md-list li {
  margin-top: 4px;
  white-space: pre-line;
}

.ai-assistant-root-scope .chat-md-list li:first-child {
  margin-top: 0;
}

.ai-assistant-root-scope .chat-md-strong {
  color: var(--hl-text);
  font-weight: 700;
}

.ai-assistant-root-scope .chat-md-code {
  padding: 1px 5px;
  color: var(--hl-text);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 4px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 0.92em;
}

.ai-assistant-root-scope .chat-md-body em {
  font-style: italic;
}

.ai-assistant-root-scope .chat-message-meta {
  margin-top: 6px;
  color: var(--hl-muted);
  font-size: 11px;
}

.ai-assistant-root-scope .ai-row {
  display: flex;
  gap: 12px;
}

.ai-assistant-root-scope .ai-avatar {
  display: flex;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
  color: #fff8f2;
  background: var(--hl-vermilion);
  border-radius: 5px;
  font-family: var(--font-kai);
  font-size: 16px;
}

.ai-assistant-root-scope .ai-body {
  min-width: 0;
  flex: 1;
}

.ai-assistant-root-scope .ai-name {
  margin-bottom: 6px;
  color: var(--hl-text);
  font-size: 12.5px;
  font-weight: 700;
}

.ai-assistant-root-scope .chat-system-note {
  max-width: 80%;
  padding: 6px 12px;
  color: var(--hl-text-secondary);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: break-word;
  white-space: pre-wrap;
}

.ai-assistant-root-scope .chat-turn-tools {
  margin-top: 2px;
}

.ai-assistant-root-scope .chat-turn-tools-title {
  color: var(--hl-text-secondary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.ai-assistant-root-scope .chat-pending-hint {
  margin: 6px 0 0;
  color: var(--hl-muted);
  font-size: 12px;
}

.ai-assistant-root-scope .reply-status-card {
  margin-top: 14px;
  padding: 14px 16px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
}

.ai-assistant-root-scope .reply-status-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.ai-assistant-root-scope .reply-status-title {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--hl-text);
  font-size: 13px;
  font-weight: 600;
}

.ai-assistant-root-scope .reply-dot {
  width: 7px;
  height: 7px;
  background: var(--hl-vermilion);
  border-radius: 50%;
}

.ai-assistant-root-scope .reply-status-conn {
  color: var(--hl-primary);
  font-size: 12px;
}

.ai-assistant-root-scope .reply-status-step {
  margin: 8px 0;
  color: var(--hl-text-secondary);
  font-size: 12px;
}

.ai-assistant-root-scope .reply-status-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 8px;
}

.ai-assistant-root-scope .empty-foot {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: auto;
  padding-top: 28px;
  color: var(--hl-muted);
  font-size: 11.5px;
}

.ai-assistant-root-scope .empty-foot-icon {
  flex: 0 0 auto;
  color: var(--hl-celadon);
}

.ai-assistant-root-scope .sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

.ai-assistant-root-scope .chat-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1800;
  display: flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  padding: 20px;
  background: rgba(22, 34, 48, 0.34);
}

.ai-assistant-root-scope .chat-modal-card {
  box-sizing: border-box;
  width: 420px;
  max-width: 100%;
  padding: 24px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 14px;
  box-shadow: 0 20px 48px rgba(22, 34, 48, 0.16);
}

.ai-assistant-root-scope .modal-title {
  margin: 0 0 8px;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 18px;
  font-weight: 700;
  line-height: 1.4;
}

.ai-assistant-root-scope .modal-desc {
  margin: 0 0 16px;
  color: var(--hl-text-secondary);
  font-size: 13px;
  line-height: 1.65;
}

.ai-assistant-root-scope .chat-modal-card .session-rename-input {
  width: 100%;
}

.ai-assistant-root-scope .chat-modal-card .session-rename-input :deep(.el-input__wrapper) {
  min-height: 40px;
  padding: 4px 12px;
  border-radius: 8px;
  font-size: 14px;
}

.ai-assistant-root-scope .chat-modal-card .session-rename-input :deep(.el-input__inner) {
  font-size: 14px;
  line-height: 1.5;
}

.ai-assistant-root-scope .rename-error-text {
  margin: 8px 0 0;
  color: var(--hl-danger);
  font-size: 12px;
  line-height: 1.5;
}

.ai-assistant-root-scope .delete-modal-desc {
  overflow-wrap: anywhere;
}

.ai-assistant-root-scope .delete-error-text {
  margin: 8px 0 0;
  color: var(--hl-danger);
  font-size: 12px;
  line-height: 1.5;
}

.ai-assistant-root-scope .modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 20px;
}

.ai-assistant-root-scope .rename-confirm-btn,
.ai-assistant-root-scope .rename-cancel-btn,
.ai-assistant-root-scope .export-confirm-btn,
.ai-assistant-root-scope .export-cancel-btn,
.ai-assistant-root-scope .delete-confirm-btn,
.ai-assistant-root-scope .delete-cancel-btn {
  height: 32px;
  padding: 0 14px;
  border-radius: 8px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease,
    color 160ms ease;
}

.ai-assistant-root-scope .rename-confirm-btn,
.ai-assistant-root-scope .export-confirm-btn {
  color: #fff;
  background: var(--hl-primary);
  border: 1px solid var(--hl-primary);
}

.ai-assistant-root-scope .delete-confirm-btn {
  color: #fff;
  background: var(--hl-vermilion);
  border: 1px solid var(--hl-vermilion);
}

.ai-assistant-root-scope .rename-confirm-btn:disabled,
.ai-assistant-root-scope .export-confirm-btn:disabled,
.ai-assistant-root-scope .delete-confirm-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.ai-assistant-root-scope .rename-cancel-btn,
.ai-assistant-root-scope .export-cancel-btn,
.ai-assistant-root-scope .delete-cancel-btn {
  color: var(--hl-text-secondary);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
}

.ai-assistant-root-scope .rename-confirm-btn:hover:not(:disabled),
.ai-assistant-root-scope .export-confirm-btn:hover:not(:disabled) {
  background: var(--hl-primary-hover);
  border-color: var(--hl-primary-hover);
}

.ai-assistant-root-scope .delete-confirm-btn:hover:not(:disabled) {
  background: #962f24;
  border-color: #962f24;
}

.ai-assistant-root-scope .rename-cancel-btn:hover:not(:disabled),
.ai-assistant-root-scope .export-cancel-btn:hover,
.ai-assistant-root-scope .delete-cancel-btn:hover:not(:disabled) {
  color: var(--hl-text);
  background: var(--hl-bg);
  border-color: var(--hl-line-strong);
}

.ai-assistant-root-scope .rename-confirm-btn:focus-visible,
.ai-assistant-root-scope .rename-cancel-btn:focus-visible,
.ai-assistant-root-scope .export-confirm-btn:focus-visible,
.ai-assistant-root-scope .export-cancel-btn:focus-visible,
.ai-assistant-root-scope .delete-confirm-btn:focus-visible,
.ai-assistant-root-scope .delete-cancel-btn:focus-visible {
  outline-color: var(--hl-primary);
}

.ai-assistant-root-scope .export-summary-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 12px 14px;
  color: var(--hl-text-secondary);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
  font-size: 12.5px;
  line-height: 1.5;
  list-style: none;
}

.ai-assistant-root-scope .export-filename-preview {
  margin: 10px 2px 0;
  color: var(--hl-muted-strong);
  font-size: 11.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
</style>
