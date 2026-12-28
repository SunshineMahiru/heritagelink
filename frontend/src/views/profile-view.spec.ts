import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { ElMessage } from "element-plus";
import { createPinia, setActivePinia } from "pinia";
import { nextTick } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { authApi, type MeResponse } from "../api/auth";
import type { AuthUser } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { ApiError } from "../utils/error";
import ProfileView from "./profile-view.vue";

vi.mock("../api/auth", () => ({
  authApi: {
    me: vi.fn(),
    updateMe: vi.fn(),
  },
}));

const wrappers: VueWrapper[] = [];
let successSpy: ReturnType<typeof vi.spyOn>;

function createUser(overrides: Partial<AuthUser> = {}): AuthUser {
  return {
    id: 101,
    username: "lin_master",
    phone: "138****8000",
    email: null,
    role: "inheritor",
    avatar_url: null,
    is_active: true,
    is_verified: true,
    cert_status: "verified",
    created_at: "2026-12-01T08:00:00+08:00",
    updated_at: "2026-12-01T08:00:00+08:00",
    ...overrides,
  };
}

function createInheritorMe(overrides: Partial<MeResponse> = {}): MeResponse {
  const user = createUser();
  return {
    user,
    inheritor_profile: {
      real_name: "林师傅",
      craft_types: ["ceramic"],
      sub_types: ["blue_and_white"],
      region: "江西景德镇",
      studio_name: "青禾工坊",
      years_exp: 18,
      bio: "专注青花分水",
      awards: [],
      cert_status: "verified",
      is_certified: true,
      cert_level: "市级",
    },
    buyer_profile: null,
    ...overrides,
  };
}

function createBuyerMe(overrides: Partial<MeResponse> = {}): MeResponse {
  const user = createUser({
    id: 202,
    username: "chen_collector",
    phone: null,
    email: "buyer@example.com",
    role: "buyer",
    cert_status: null,
  });
  return {
    user,
    inheritor_profile: null,
    buyer_profile: {
      buyer_type: "collector",
      interested_crafts: ["ceramic"],
      company_name: "云上藏瓷",
      budget_range: "10万-30万",
      bio: "长期收藏明清青花",
    },
    ...overrides,
  };
}

function createAdminMe(overrides: Partial<MeResponse> = {}): MeResponse {
  const user = createUser({
    id: 303,
    username: "hl_admin_ops",
    phone: "139****0000",
    email: "admin@example.invalid",
    role: "admin",
    cert_status: null,
  });
  return {
    user,
    inheritor_profile: null,
    buyer_profile: null,
    ...overrides,
  };
}

async function mountProfile(initialUser: AuthUser | null = null): Promise<{
  wrapper: VueWrapper;
  auth: ReturnType<typeof useAuthStore>;
}> {
  const pinia = createPinia();
  setActivePinia(pinia);
  const auth = useAuthStore();
  if (initialUser) {
    auth.$patch({ accessToken: "test-token", user: initialUser });
  }
  const wrapper = mount(ProfileView, {
    global: { plugins: [pinia] },
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  await flushPromises();
  return { wrapper, auth };
}

function field(wrapper: VueWrapper, name: string): HTMLInputElement {
  const element = wrapper.find(`[name="${name}"]`).element;
  return element as HTMLInputElement;
}

beforeEach(() => {
  vi.mocked(authApi.me).mockReset();
  vi.mocked(authApi.updateMe).mockReset();
  successSpy = vi.spyOn(ElMessage, "success").mockImplementation((() => ({ close: () => undefined })) as never);
});

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) {
    wrapper.unmount();
  }
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("profile-view", () => {
  it("shows read-only account info with masked phone, unbound email and exact footer note", async () => {
    vi.mocked(authApi.me).mockResolvedValue(createInheritorMe());
    const { wrapper } = await mountProfile();

    expect(wrapper.find('[data-testid="profile-username"]').text()).toBe("lin_master");
    expect(wrapper.text()).toContain("传承人");
    expect(wrapper.text()).toContain("已认证");
    expect(wrapper.find('[data-testid="profile-phone"]').text()).toBe("138****8000");
    expect(wrapper.find('[data-testid="profile-email"]').text()).toBe("未绑定");
    expect(wrapper.text()).toContain("换绑邮箱暂未开放");
    expect(wrapper.text()).toContain("登录账号、绑定手机号与邮箱的变更暂未开放，当前可修改下方基础资料");
    expect(wrapper.find(".profile-readonly-note").text()).toBe(
      "登录账号、绑定手机号与邮箱的变更暂未开放，当前可修改下方基础资料",
    );
    expect(wrapper.find('input[name="company_name"]').exists()).toBe(false);
    expect(wrapper.find('input[name="real_name"]').exists()).toBe(true);
    expect(field(wrapper, "real_name").value).toBe("林师傅");
    expect(field(wrapper, "region").value).toBe("江西景德镇");
    expect(field(wrapper, "studio_name").value).toBe("青禾工坊");
    expect((wrapper.find('textarea[name="bio"]').element as HTMLTextAreaElement).value).toBe("专注青花分水");
    expect(wrapper.find('[data-testid="profile-bio-counter"]').text()).toBe("6 / 1000");
    expect(wrapper.find(".profile-save-btn").attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("暂无修改");
  });

  it("renders admin read-only account info and explanation card without edit form or PATCH", async () => {
    const adminMe = createAdminMe();
    vi.mocked(authApi.me).mockResolvedValue(adminMe);
    const { wrapper } = await mountProfile(adminMe.user);

    expect(wrapper.find('[data-testid="profile-username"]').text()).toBe("hl_admin_ops");
    expect(wrapper.text()).toContain("平台管理员");
    expect(wrapper.text()).toContain("未认证");
    expect(wrapper.find('[data-testid="profile-phone"]').text()).toBe("139****0000");
    expect(wrapper.find('[data-testid="profile-email"]').text()).toBe("admin@example.invalid");
    expect(wrapper.findAll(".profile-info-item .el-tag--plain")).toHaveLength(0);
    expect(wrapper.find(".profile-readonly-note").text()).toBe("登录账号、绑定手机号与邮箱的变更暂未开放。");

    const adminCard = wrapper.find('[data-testid="profile-admin-readonly-card"]');
    expect(adminCard.exists()).toBe(true);
    expect(adminCard.text()).toContain(
      "平台管理员账号用于全平台监管与只读查看，无传承人/买家业务档案；账号安全与凭证由平台运维统一维护。",
    );
    expect(wrapper.find('[data-testid="profile-basic-heading"]').exists()).toBe(false);
    expect(wrapper.find(".profile-form").exists()).toBe(false);
    expect(wrapper.find(".profile-save-btn").exists()).toBe(false);
    expect(wrapper.find('input[name="real_name"]').exists()).toBe(false);
    expect(wrapper.find('input[name="company_name"]').exists()).toBe(false);
    expect(wrapper.find('textarea[name="bio"]').exists()).toBe(false);
    expect(authApi.updateMe).not.toHaveBeenCalled();
  });

  it("submits only changed inheritor fields, clears nullable values with null and refreshes baseline/store", async () => {
    const initial = createInheritorMe();
    vi.mocked(authApi.me).mockResolvedValue(initial);
    const { wrapper, auth } = await mountProfile(initial.user);
    await wrapper.find('input[name="real_name"]').setValue("  林师傅（新） ");
    await wrapper.find('input[name="region"]').setValue("  江西景德镇  ");
    await wrapper.find('input[name="studio_name"]').setValue("   ");
    await wrapper.find('textarea[name="bio"]').setValue("");
    await nextTick();

    const updatedUser = { ...initial.user, updated_at: "2026-12-28T09:00:00+08:00" };
    const updated: MeResponse = {
      ...initial,
      user: updatedUser,
      inheritor_profile: {
        ...initial.inheritor_profile!,
        real_name: "林师傅（新）",
        studio_name: null,
        bio: null,
      },
    };
    vi.mocked(authApi.updateMe).mockResolvedValue(updated);
    const saveButton = wrapper.find(".profile-save-btn");
    expect(saveButton.attributes("disabled")).toBeUndefined();
    await saveButton.trigger("click");
    await flushPromises();

    expect(authApi.updateMe).toHaveBeenCalledTimes(1);
    expect(authApi.updateMe).toHaveBeenCalledWith({
      real_name: "林师傅（新）",
      studio_name: null,
      bio: null,
    });
    expect(successSpy).toHaveBeenCalledWith("个人资料已更新");
    expect(field(wrapper, "real_name").value).toBe("林师傅（新）");
    expect(field(wrapper, "region").value).toBe("江西景德镇");
    expect(field(wrapper, "studio_name").value).toBe("");
    expect((wrapper.find('textarea[name="bio"]').element as HTMLTextAreaElement).value).toBe("");
    expect(wrapper.find('[data-testid="profile-bio-counter"]').text()).toBe("0 / 1000");
    expect(auth.user?.updated_at).toBe("2026-12-28T09:00:00+08:00");
    expect(wrapper.find(".profile-save-btn").attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("暂无修改");
  });

  it("renders buyer-only editable fields and submits company_name/bio without crossing roles", async () => {
    const initial = createBuyerMe();
    vi.mocked(authApi.me).mockResolvedValue(initial);
    const { wrapper } = await mountProfile(initial.user);

    expect(wrapper.find('[data-testid="profile-email"]').text()).toBe("buyer@example.com");
    expect(wrapper.text()).toContain("换绑邮箱暂未开放");
    expect(wrapper.find('input[name="real_name"]').exists()).toBe(false);
    expect(wrapper.find('input[name="region"]').exists()).toBe(false);
    expect(wrapper.find('input[name="studio_name"]').exists()).toBe(false);
    expect(wrapper.find('input[name="company_name"]').exists()).toBe(true);
    expect(field(wrapper, "company_name").value).toBe("云上藏瓷");
    expect((wrapper.find('textarea[name="bio"]').element as HTMLTextAreaElement).value).toBe("长期收藏明清青花");

    await wrapper.find('input[name="company_name"]').setValue(" ");
    await wrapper.find('textarea[name="bio"]').setValue("长期收藏瓷器与青花");
    await nextTick();
    const updated = createBuyerMe({
      buyer_profile: {
        ...initial.buyer_profile!,
        company_name: null,
        bio: "长期收藏瓷器与青花",
      },
    });
    vi.mocked(authApi.updateMe).mockResolvedValue(updated);
    await wrapper.find(".profile-save-btn").trigger("click");
    await flushPromises();

    expect(authApi.updateMe).toHaveBeenCalledTimes(1);
    const payload = vi.mocked(authApi.updateMe).mock.calls[0][0];
    expect(payload).toEqual({ company_name: null, bio: "长期收藏瓷器与青花" });
    expect(Object.keys(payload)).toEqual(["company_name", "bio"]);
    expect(successSpy).toHaveBeenCalledWith("个人资料已更新");
  });

  it.each([
    ["400", new ApiError({ status: 400, code: 40001, message: "存在当前角色不可修改的资料字段" })],
    ["422", new ApiError({ status: 422, code: 42201, message: "real_name 长度需为 1~50" })],
    ["network", new Error("网络连接异常，请稍后重试")],
  ])("keeps input and shows backend error on %s failure", async (_label, failure) => {
    const initial = createInheritorMe();
    vi.mocked(authApi.me).mockResolvedValue(initial);
    vi.mocked(authApi.updateMe).mockRejectedValue(failure);
    const { wrapper } = await mountProfile(initial.user);

    await wrapper.find('input[name="real_name"]').setValue("待保存的新姓名");
    await nextTick();
    await wrapper.find(".profile-save-btn").trigger("click");
    await flushPromises();

    expect(authApi.updateMe).toHaveBeenCalledWith({ real_name: "待保存的新姓名" });
    expect(field(wrapper, "real_name").value).toBe("待保存的新姓名");
    const errorAlert = wrapper.find(".profile-submit-error");
    expect(errorAlert.exists()).toBe(true);
    expect(errorAlert.text()).toContain(failure.message);
    expect(successSpy).not.toHaveBeenCalled();
    expect(wrapper.find(".profile-save-btn").attributes("disabled")).toBeUndefined();
  });

  it("shows loading state, then a retryable failure alert before rendering real profile data", async () => {
    let resolveMe: ((value: MeResponse) => void) | null = null;
    vi.mocked(authApi.me).mockImplementationOnce(
      () =>
        new Promise<MeResponse>((resolve) => {
          resolveMe = resolve;
        }),
    );
    const { wrapper } = await mountProfile();

    expect(wrapper.find('[data-testid="profile-loading"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("正在加载个人资料…");
    expect(resolveMe).not.toBeNull();
    resolveMe!(createInheritorMe());
    await flushPromises();
    expect(wrapper.find('[data-testid="profile-loading"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="profile-username"]').text()).toBe("lin_master");
  });

  it("keeps input, prevents duplicate submits while saving and retries initial load failures", async () => {
    vi.mocked(authApi.me).mockRejectedValueOnce(
      new ApiError({ status: 503, code: 50301, message: "数据库服务暂不可用" }),
    );
    const { wrapper } = await mountProfile();
    expect(wrapper.find('[data-testid="profile-load-error"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="profile-load-error"]').text()).toContain("数据库服务暂不可用");

    vi.mocked(authApi.me).mockResolvedValueOnce(createInheritorMe());
    await wrapper.find('[data-testid="profile-retry-btn"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="profile-load-error"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="profile-username"]').text()).toBe("lin_master");

    const initial = createInheritorMe();
    await wrapper.find('input[name="real_name"]').setValue("防重复提交");
    await nextTick();
    let resolveUpdate: ((value: MeResponse) => void) | null = null;
    vi.mocked(authApi.updateMe).mockImplementationOnce(
      () =>
        new Promise<MeResponse>((resolve) => {
          resolveUpdate = resolve;
        }),
    );
    await wrapper.find(".profile-save-btn").trigger("click");
    await nextTick();
    expect(authApi.updateMe).toHaveBeenCalledTimes(1);
    const savingButton = wrapper.find(".profile-save-btn");
    expect(savingButton.text()).toContain("保存中…");
    expect(savingButton.attributes("disabled")).toBeDefined();
    await savingButton.trigger("click");
    expect(authApi.updateMe).toHaveBeenCalledTimes(1);

    resolveUpdate!({
      ...initial,
      inheritor_profile: { ...initial.inheritor_profile!, real_name: "防重复提交" },
    });
    await flushPromises();
    expect(successSpy).toHaveBeenCalledWith("个人资料已更新");
  });

  it("validates required fields and upper bounds without sending a request", async () => {
    const initial = createInheritorMe();
    vi.mocked(authApi.me).mockResolvedValue(initial);
    const { wrapper } = await mountProfile(initial.user);

    await wrapper.find('input[name="real_name"]').setValue("   ");
    await nextTick();
    await wrapper.find(".profile-save-btn").trigger("click");
    await nextTick();
    expect(authApi.updateMe).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("请填写真实姓名");

    await wrapper.find('input[name="real_name"]').setValue("姓".repeat(51));
    await nextTick();
    await wrapper.find(".profile-save-btn").trigger("click");
    await nextTick();
    expect(authApi.updateMe).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("真实姓名不能超过 50 个字符");

    await wrapper.find('input[name="real_name"]').setValue("林师傅");
    await wrapper.find('input[name="region"]').setValue("   ");
    await nextTick();
    await wrapper.find(".profile-save-btn").trigger("click");
    await nextTick();
    expect(authApi.updateMe).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("请填写所在地区");
  });
});
