import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElRadio, ElRadioGroup, ElTag } from "element-plus";
import { createPinia, setActivePinia } from "pinia";
import { h } from "vue";
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthUser, CopyDraft, Page, PublishRecord, WorkDetail } from "../api/types";
import { useAuthStore } from "../stores/auth";
import CopyPublishView from "./copy-publish-view.vue";

vi.mock("../api/publish", () => ({
  publishApi: {
    generateCopy: vi.fn(),
    listDrafts: vi.fn(),
    getDraft: vi.fn(),
    updateDraft: vi.fn(),
    confirmPublish: vi.fn(),
    listRecords: vi.fn(),
  },
}));

vi.mock("../api/works", () => ({
  worksApi: {
    getWork: vi.fn(),
  },
}));

vi.mock("../composables/useAgentSessionProgress", () => ({
  useAgentSessionProgress: () => ({
    state: {
      transport: "idle",
      status: "idle",
      phase: "idle",
      progress: 0,
      currentStep: "",
      connected: false,
      degradedReason: "",
    },
    start: vi.fn(),
    stop: vi.fn(),
  }),
}));

import { publishApi } from "../api/publish";
import { worksApi } from "../api/works";

const DummyView = { name: "DummyView", render: () => h("div", "dummy-view") };
const routes: RouteRecordRaw[] = [
  { path: "/works", name: "works", component: DummyView },
  { path: "/works/:workId(\\d+)/market", name: "market-match", component: DummyView },
  { path: "/works/:workId(\\d+)/publish", name: "copy-publish", component: DummyView },
];

function makeWork(overrides: Partial<WorkDetail> = {}): WorkDetail {
  return {
    id: 14,
    title: "青花缠枝莲纹梅瓶",
    craft_type: "ceramic",
    sub_type: "blue_and_white",
    style_tags: ["traditional_pattern"],
    status: "matched",
    review_status: "approved",
    primary_image: null,
    price_min: "128000.00",
    price_max: "256800.00",
    inheritor: { id: 101, display_name: "林师傅", avatar_url: null, is_certified: true },
    view_count: 10,
    like_count: 2,
    favorite_count: 1,
    created_at: "2026-12-20T09:00:00Z",
    updated_at: "2026-12-20T09:00:00Z",
    published_at: null,
    description: "青花瓷作品",
    images: [],
    analysis_summary: null,
    version: 1,
    archived_at: null,
    ...overrides,
  };
}

function makeDraft(overrides: Partial<CopyDraft> = {}): CopyDraft {
  return {
    draft_id: 71,
    work_id: 14,
    content_type: "ecommerce",
    title: "青花瓷梅瓶电商详情文案",
    content: "景德镇青花瓷梅瓶正文：介绍青花分水工艺与缠枝莲纹寓意。",
    tone: "克制专业",
    status: "draft",
    review_status: "approved",
    source: "agent",
    version: 2,
    word_count: 86,
    created_at: "2026-12-27T10:00:00Z",
    updated_at: "2026-12-27T10:05:00Z",
    ...overrides,
  };
}

function makeRecord(overrides: Partial<PublishRecord> = {}): PublishRecord {
  return {
    publish_record_id: 91,
    work_id: 14,
    draft_id: 71,
    platform: "heritage_link",
    content_type: "ecommerce",
    title: "历史发布记录标题",
    content: "历史发布记录正文内容，用于管理员只读核对。",
    status: "published",
    review_status: "approved",
    confirmed_by: 101,
    published_url: "/buyer/works/14",
    copy_text: null,
    external_action: null,
    failure_reason: null,
    created_at: "2026-12-27T11:00:00Z",
    published_at: "2026-12-27T11:00:00Z",
    ...overrides,
  };
}

function makePage<T>(items: T[], pageSize = 50): Page<T> {
  return { items, page: 1, page_size: pageSize, total: items.length, total_pages: 1 };
}

function createUser(role: AuthUser["role"] = "inheritor"): AuthUser {
  return {
    id: role === "admin" ? 303 : 101,
    username: role === "admin" ? "hl_admin_ops" : "lin_master",
    phone: null,
    email: null,
    role,
    avatar_url: null,
    is_active: true,
    is_verified: true,
    cert_status: role === "inheritor" ? "verified" : null,
    created_at: "2026-12-01T08:00:00+08:00",
    updated_at: "2026-12-01T08:00:00+08:00",
  };
}

const wrappers: VueWrapper[] = [];

async function mountCopyPublish(role: AuthUser["role"] = "inheritor") {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  auth.$patch({ accessToken: "test-token", user: createUser(role) });
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push("/works/14/publish");
  await router.isReady();
  const wrapper = mount(CopyPublishView, {
    global: {
      plugins: [pinia, router],
      components: { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElRadio, ElRadioGroup, ElTag },
      directives: { loading: {} },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  await flushPromises();
  return { wrapper, router };
}

describe("copy-publish-view", () => {
  beforeEach(() => {
    vi.mocked(worksApi.getWork).mockResolvedValue(makeWork());
    vi.mocked(publishApi.listDrafts).mockResolvedValue(makePage([makeDraft()]));
    vi.mocked(publishApi.listRecords).mockResolvedValue(makePage([makeRecord()], 20));
  });

  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) {
      wrapper.unmount();
    }
    vi.resetAllMocks();
  });

  it("renders drafts and records read-only for admin without generate, save or publish controls", async () => {
    const { wrapper } = await mountCopyPublish("admin");

    expect(worksApi.getWork).toHaveBeenCalledWith(14);
    expect(publishApi.listDrafts).toHaveBeenCalledWith({ work_id: 14, page: 1, page_size: 50 });
    expect(publishApi.listRecords).toHaveBeenCalledWith({ work_id: 14, page: 1, page_size: 20 });
    expect(wrapper.text()).toContain("管理员只读预览：文案生成、修改与确认发布仅作品归属传承人可操作。");
    expect(wrapper.find('[data-testid="generate-copy-button"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="draft-title-input"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="draft-content-input"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="save-draft-button"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="confirm-publish-button"]').exists()).toBe(false);

    const readonlyDraft = wrapper.find('[data-testid="admin-draft-readonly"]');
    expect(readonlyDraft.exists()).toBe(true);
    expect(readonlyDraft.find('[data-testid="admin-draft-title"]').text()).toBe("青花瓷梅瓶电商详情文案");
    expect(readonlyDraft.find('[data-testid="admin-draft-content"]').text()).toContain("景德镇青花瓷梅瓶正文");
    const recordsSection = wrapper.find('[data-testid="publish-records-section"]');
    expect(recordsSection.text()).toContain("历史发布记录标题");
    expect(recordsSection.text()).toContain("历史发布记录正文内容，用于管理员只读核对。");
    expect(publishApi.generateCopy).not.toHaveBeenCalled();
    expect(publishApi.updateDraft).not.toHaveBeenCalled();
    expect(publishApi.confirmPublish).not.toHaveBeenCalled();
  });

  it("shows the admin empty draft copy without any generation entry", async () => {
    vi.mocked(publishApi.listDrafts).mockResolvedValue(makePage([], 50));
    vi.mocked(publishApi.listRecords).mockResolvedValue(makePage([], 20));
    const { wrapper } = await mountCopyPublish("admin");

    expect(wrapper.find('[data-testid="drafts-empty-state"]').text()).toContain("该作品暂无文案草稿");
    expect(wrapper.find('[data-testid="drafts-empty-state"]').text()).not.toContain("点击「生成文案」");
    expect(wrapper.find('[data-testid="generate-copy-button"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="publish-records-section"]').text()).toContain("暂无发布记录");
  });

  it("keeps inheritor draft editing and publish controls unchanged", async () => {
    const { wrapper } = await mountCopyPublish("inheritor");

    expect(wrapper.find('[data-testid="generate-copy-button"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="draft-title-input"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="draft-content-input"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="save-draft-button"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="confirm-publish-button"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="admin-draft-readonly"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="publish-admin-readonly-alert"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="publish-records-section"]').text()).toContain("历史发布记录标题");
  });

  it("clears dirty state after saving a title with surrounding whitespace", async () => {
    vi.mocked(publishApi.updateDraft).mockResolvedValue(makeDraft({ version: 3 }));
    const { wrapper } = await mountCopyPublish("inheritor");

    const titleInput = wrapper.find('[data-testid="draft-title-input"]');
    await titleInput.setValue(`  ${makeDraft().title}  `);
    expect(wrapper.find('[data-testid="confirm-publish-button"]').attributes("disabled")).toBeDefined();

    await wrapper.find('[data-testid="save-draft-button"]').trigger("click");
    await flushPromises();

    expect(publishApi.updateDraft).toHaveBeenCalledWith(71, expect.objectContaining({ title: makeDraft().title }));
    expect((wrapper.find('[data-testid="draft-title-input"]').element as HTMLInputElement).value).toBe(
      makeDraft().title,
    );
    expect(wrapper.find('[data-testid="confirm-publish-button"]').attributes("disabled")).toBeUndefined();
  });
});
