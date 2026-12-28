<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElAlert, ElButton, ElInput, ElMessage, ElTag } from "element-plus";

import { authApi, type MeResponse, type UserProfileUpdatePayload } from "../api/auth";
import type { AuthUser } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { toUserMessage } from "../utils/error";

interface ProfileFormState {
  realName: string;
  region: string;
  studioName: string;
  companyName: string;
  bio: string;
}

interface NormalizedProfileFields {
  real_name: string | null;
  region: string | null;
  studio_name: string | null;
  company_name: string | null;
  bio: string | null;
}

const ROLE_LABELS: Record<AuthUser["role"], string> = {
  inheritor: "传承人",
  buyer: "买家",
  admin: "平台管理员",
};

const CERT_LABELS: Record<NonNullable<AuthUser["cert_status"]>, string> = {
  unverified: "未认证",
  pending: "待审核",
  verified: "已认证",
};

const authStore = useAuthStore();

const loading = ref(false);
const loadError = ref("");
const submitError = ref("");
const saving = ref(false);
const profileData = ref<MeResponse | null>(null);
const baseline = ref<NormalizedProfileFields>({
  real_name: null,
  region: null,
  studio_name: null,
  company_name: null,
  bio: null,
});
const fieldErrors = reactive<Record<string, string>>({});
const form = reactive<ProfileFormState>({
  realName: "",
  region: "",
  studioName: "",
  companyName: "",
  bio: "",
});

const user = computed<AuthUser | null>(() => profileData.value?.user ?? null);
const role = computed<AuthUser["role"] | null>(() => user.value?.role ?? null);
const isInheritor = computed(() => role.value === "inheritor");
const isBuyer = computed(() => role.value === "buyer");
const isAdmin = computed(() => role.value === "admin");
const accountReadonlyNote = computed(() =>
  isAdmin.value
    ? "登录账号、绑定手机号与邮箱的变更暂未开放。"
    : "登录账号、绑定手机号与邮箱的变更暂未开放，当前可修改下方基础资料",
);
const editableRole = computed<"inheritor" | "buyer" | null>(() => {
  if (isInheritor.value) {
    return "inheritor";
  }
  if (isBuyer.value) {
    return "buyer";
  }
  return null;
});

const roleLabel = computed(() => (user.value ? ROLE_LABELS[user.value.role] : "—"));
const certLabel = computed(() => {
  const status = user.value?.cert_status;
  return status ? CERT_LABELS[status] : "未认证";
});
const certTagType = computed<"success" | "warning" | "info">(() => {
  const status = user.value?.cert_status;
  if (status === "verified") {
    return "success";
  }
  if (status === "pending") {
    return "warning";
  }
  return "info";
});
const phoneDisplay = computed(() => user.value?.phone ?? "未绑定");
const emailDisplay = computed(() => user.value?.email ?? "未绑定");
const bioLength = computed(() => form.bio.length);

function normalizeOptional(value: string | null | undefined): string | null {
  const trimmed = (value ?? "").trim();
  return trimmed.length > 0 ? trimmed : null;
}

function normalizedFromForm(): NormalizedProfileFields {
  if (isInheritor.value) {
    return {
      real_name: normalizeOptional(form.realName),
      region: normalizeOptional(form.region),
      studio_name: normalizeOptional(form.studioName),
      company_name: null,
      bio: normalizeOptional(form.bio),
    };
  }
  if (isBuyer.value) {
    return {
      real_name: null,
      region: null,
      studio_name: null,
      company_name: normalizeOptional(form.companyName),
      bio: normalizeOptional(form.bio),
    };
  }
  return {
    real_name: null,
    region: null,
    studio_name: null,
    company_name: null,
    bio: null,
  };
}

function baselineFromResponse(data: MeResponse): NormalizedProfileFields {
  if (data.user.role === "inheritor" && data.inheritor_profile) {
    return {
      real_name: normalizeOptional(data.inheritor_profile.real_name),
      region: normalizeOptional(data.inheritor_profile.region),
      studio_name: normalizeOptional(data.inheritor_profile.studio_name),
      company_name: null,
      bio: normalizeOptional(data.inheritor_profile.bio),
    };
  }
  if (data.user.role === "buyer" && data.buyer_profile) {
    return {
      real_name: null,
      region: null,
      studio_name: null,
      company_name: normalizeOptional(data.buyer_profile.company_name),
      bio: normalizeOptional(data.buyer_profile.bio),
    };
  }
  return {
    real_name: null,
    region: null,
    studio_name: null,
    company_name: null,
    bio: null,
  };
}

function applyProfileToForm(data: MeResponse): void {
  if (data.user.role === "inheritor") {
    const profile = data.inheritor_profile;
    form.realName = profile?.real_name ?? "";
    form.region = profile?.region ?? "";
    form.studioName = profile?.studio_name ?? "";
    form.companyName = "";
    form.bio = profile?.bio ?? "";
  } else if (data.user.role === "buyer") {
    const profile = data.buyer_profile;
    form.realName = "";
    form.region = "";
    form.studioName = "";
    form.companyName = profile?.company_name ?? "";
    form.bio = profile?.bio ?? "";
  } else {
    form.realName = "";
    form.region = "";
    form.studioName = "";
    form.companyName = "";
    form.bio = "";
  }
  baseline.value = baselineFromResponse(data);
}

const hasChanges = computed(() => {
  const current = normalizedFromForm();
  const base = baseline.value;
  if (isInheritor.value) {
    return (
      current.real_name !== base.real_name ||
      current.region !== base.region ||
      current.studio_name !== base.studio_name ||
      current.bio !== base.bio
    );
  }
  if (isBuyer.value) {
    return current.company_name !== base.company_name || current.bio !== base.bio;
  }
  return false;
});

function clearFieldErrors(): void {
  for (const key of Object.keys(fieldErrors)) {
    delete fieldErrors[key];
  }
}

function errorMessageOrFallback(error: unknown, fallback: string): string {
  const message = toUserMessage(error).trim();
  return message || fallback;
}

function validateForm(): boolean {
  clearFieldErrors();
  if (isInheritor.value) {
    const realName = form.realName.trim();
    if (!realName) {
      fieldErrors.realName = "请填写真实姓名";
    } else if (realName.length > 50) {
      fieldErrors.realName = "真实姓名不能超过 50 个字符";
    }
    const region = form.region.trim();
    if (!region) {
      fieldErrors.region = "请填写所在地区";
    } else if (region.length > 100) {
      fieldErrors.region = "所在地区不能超过 100 个字符";
    }
    const studioName = form.studioName.trim();
    if (studioName.length > 100) {
      fieldErrors.studioName = "工作室名称不能超过 100 个字符";
    }
    if (form.bio.length > 1000) {
      fieldErrors.bio = "个人简介不能超过 1000 个字符";
    }
  } else if (isBuyer.value) {
    const companyName = form.companyName.trim();
    if (companyName.length > 100) {
      fieldErrors.companyName = "企业 / 机构名称不能超过 100 个字符";
    }
    if (form.bio.length > 1000) {
      fieldErrors.bio = "个人简介不能超过 1000 个字符";
    }
  }
  return Object.keys(fieldErrors).length === 0;
}

function buildChangedPayload(): UserProfileUpdatePayload | null {
  const current = normalizedFromForm();
  const base = baseline.value;
  if (isInheritor.value) {
    const payload: UserProfileUpdatePayload = {};
    if (current.real_name !== base.real_name && current.real_name !== null) {
      payload.real_name = current.real_name;
    }
    if (current.region !== base.region && current.region !== null) {
      payload.region = current.region;
    }
    if (current.studio_name !== base.studio_name) {
      payload.studio_name = current.studio_name;
    }
    if (current.bio !== base.bio) {
      payload.bio = current.bio;
    }
    return payload;
  }
  if (isBuyer.value) {
    const payload: UserProfileUpdatePayload = {};
    if (current.company_name !== base.company_name) {
      payload.company_name = current.company_name;
    }
    if (current.bio !== base.bio) {
      payload.bio = current.bio;
    }
    return payload;
  }
  return null;
}

async function loadProfile(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  submitError.value = "";
  clearFieldErrors();
  try {
    const data = await authApi.me();
    profileData.value = data;
    applyProfileToForm(data);
  } catch (error) {
    profileData.value = null;
    loadError.value = errorMessageOrFallback(error, "个人资料加载失败，请稍后重试");
  } finally {
    loading.value = false;
  }
}

async function handleSave(): Promise<void> {
  if (saving.value || loading.value || !profileData.value || !editableRole.value) {
    return;
  }
  submitError.value = "";
  if (!validateForm()) {
    return;
  }
  const payload = buildChangedPayload();
  if (!payload || Object.keys(payload).length === 0) {
    return;
  }
  saving.value = true;
  try {
    const updated = await authApi.updateMe(payload);
    profileData.value = updated;
    applyProfileToForm(updated);
    authStore.user = updated.user;
    clearFieldErrors();
    ElMessage.success("个人资料已更新");
  } catch (error) {
    submitError.value = errorMessageOrFallback(error, "个人资料保存失败，请稍后重试");
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadProfile();
});
</script>

<template>
  <div class="page-container profile-page" data-testid="profile-root">
    <div class="page-header">
      <div>
        <h1 class="page-title">个人资料</h1>
        <p class="page-desc">查看当前登录账号信息，并维护当前角色可编辑的基础资料。</p>
      </div>
    </div>

    <section v-if="loading" class="card profile-state-card" data-testid="profile-loading">
      <p class="profile-state-text">正在加载个人资料…</p>
    </section>

    <section v-else-if="loadError" class="card" data-testid="profile-load-error">
      <ElAlert type="error" :closable="false" title="个人资料加载失败">
        <div class="profile-alert-body">
          <p class="profile-alert-text">{{ loadError }}</p>
          <ElButton size="small" data-testid="profile-retry-btn" @click="loadProfile">重试</ElButton>
        </div>
      </ElAlert>
    </section>

    <template v-else-if="profileData && user">
      <section class="card profile-card" aria-labelledby="profile-account-heading">
        <h2 id="profile-account-heading" class="card-title">账号信息</h2>
        <p class="card-subtitle">登录账号、角色与联系方式信息当前仅供查看。</p>
        <dl class="profile-info-grid">
          <div class="profile-info-item">
            <dt>用户名</dt>
            <dd data-testid="profile-username">{{ user.username }}</dd>
          </div>
          <div class="profile-info-item">
            <dt>账号角色</dt>
            <dd>
              <ElTag size="small" type="info">{{ roleLabel }}</ElTag>
            </dd>
          </div>
          <div class="profile-info-item">
            <dt>认证状态</dt>
            <dd>
              <ElTag size="small" :type="certTagType">{{ certLabel }}</ElTag>
            </dd>
          </div>
          <div class="profile-info-item">
            <dt>绑定手机号</dt>
            <dd class="profile-value-break" data-testid="profile-phone">{{ phoneDisplay }}</dd>
          </div>
          <div class="profile-info-item">
            <dt>绑定邮箱</dt>
            <dd class="profile-email-row">
              <span class="profile-value-break" data-testid="profile-email">{{ emailDisplay }}</span>
              <span class="profile-inline-note">换绑邮箱暂未开放</span>
            </dd>
          </div>
        </dl>
        <p class="profile-readonly-note">{{ accountReadonlyNote }}</p>
      </section>

      <section
        v-if="isAdmin"
        class="card profile-card admin-readonly-card"
        aria-labelledby="profile-admin-readonly-heading"
        data-testid="profile-admin-readonly-card"
      >
        <h2 id="profile-admin-readonly-heading" class="card-title">管理员账号说明</h2>
        <p class="profile-admin-readonly-text">
          平台管理员账号用于全平台监管与只读查看，无传承人/买家业务档案；账号安全与凭证由平台运维统一维护。
        </p>
      </section>

      <section v-else class="card profile-card" aria-labelledby="profile-basic-heading">
        <h2 id="profile-basic-heading" class="card-title">基础资料</h2>
        <p class="card-subtitle">
          {{
            isInheritor
              ? "以下信息用于传承人主页与作品展示，仅提交本次修改的字段。"
              : "以下信息用于买家资料展示，仅提交本次修改的字段。"
          }}
        </p>

        <ElAlert v-if="submitError" type="error" :closable="false" :title="submitError" class="profile-submit-error" />

        <form v-if="editableRole" class="profile-form" novalidate @submit.prevent="handleSave">
          <template v-if="isInheritor">
            <div class="profile-field">
              <label for="profile-real-name" class="profile-label">
                真实姓名 <span class="required-mark" aria-hidden="true">*</span>
              </label>
              <ElInput
                id="profile-real-name"
                v-model="form.realName"
                name="real_name"
                maxlength="50"
                placeholder="请输入真实姓名"
                aria-describedby="profile-real-name-error"
              />
              <p v-if="fieldErrors.realName" id="profile-real-name-error" class="profile-field-error" role="alert">
                {{ fieldErrors.realName }}
              </p>
            </div>

            <div class="profile-field">
              <label for="profile-region" class="profile-label">
                所在地区 <span class="required-mark" aria-hidden="true">*</span>
              </label>
              <ElInput
                id="profile-region"
                v-model="form.region"
                name="region"
                maxlength="100"
                placeholder="请输入所在地区，例如：江西景德镇"
                aria-describedby="profile-region-error"
              />
              <p v-if="fieldErrors.region" id="profile-region-error" class="profile-field-error" role="alert">
                {{ fieldErrors.region }}
              </p>
            </div>

            <div class="profile-field">
              <label for="profile-studio-name" class="profile-label">
                工作室名称 <span class="optional-hint">选填</span>
              </label>
              <ElInput
                id="profile-studio-name"
                v-model="form.studioName"
                name="studio_name"
                maxlength="100"
                placeholder="可填写工作室或工坊名称"
                aria-describedby="profile-studio-name-error"
              />
              <p v-if="fieldErrors.studioName" id="profile-studio-name-error" class="profile-field-error" role="alert">
                {{ fieldErrors.studioName }}
              </p>
            </div>
          </template>

          <template v-else-if="isBuyer">
            <div class="profile-field">
              <label for="profile-company-name" class="profile-label">
                企业 / 机构名称 <span class="optional-hint">选填</span>
              </label>
              <ElInput
                id="profile-company-name"
                v-model="form.companyName"
                name="company_name"
                maxlength="100"
                placeholder="可填写企业、品牌或机构名称"
                aria-describedby="profile-company-name-error"
              />
              <p
                v-if="fieldErrors.companyName"
                id="profile-company-name-error"
                class="profile-field-error"
                role="alert"
              >
                {{ fieldErrors.companyName }}
              </p>
            </div>
          </template>

          <div class="profile-field">
            <div class="profile-label-row">
              <label for="profile-bio" class="profile-label"> 个人简介 <span class="optional-hint">选填</span> </label>
              <span class="profile-counter tabular-nums" data-testid="profile-bio-counter">{{ bioLength }} / 1000</span>
            </div>
            <ElInput
              id="profile-bio"
              v-model="form.bio"
              class="profile-bio-input"
              name="bio"
              type="textarea"
              :rows="4"
              resize="none"
              maxlength="1000"
              placeholder="介绍您的工艺经历、擅长领域或收藏方向（最多 1000 字）"
              aria-describedby="profile-bio-error"
            />
            <p v-if="fieldErrors.bio" id="profile-bio-error" class="profile-field-error" role="alert">
              {{ fieldErrors.bio }}
            </p>
          </div>

          <div class="profile-form-actions">
            <span v-if="!hasChanges && !saving" class="profile-no-change">暂无修改</span>
            <span v-else class="profile-change-hint">仅保存已修改的字段</span>
            <ElButton
              type="primary"
              native-type="button"
              class="profile-save-btn"
              :loading="saving"
              :disabled="saving || loading || !hasChanges"
              @click="handleSave"
            >
              {{ saving ? "保存中…" : "保存修改" }}
            </ElButton>
          </div>
        </form>

        <p v-else class="profile-state-text">当前账号角色暂不支持编辑基础资料。</p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.profile-page {
  max-width: 1180px;
}

.profile-card {
  padding: 22px 26px;
}

.profile-card .card-subtitle {
  margin-bottom: 18px;
}

.profile-info-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px 20px;
  margin: 18px 0 0;
}

.profile-info-item {
  min-width: 0;
  padding: 12px 14px;
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
}

.profile-info-item dt {
  margin: 0 0 6px;
  color: var(--hl-muted);
  font-size: 12px;
}

.profile-info-item dd {
  min-width: 0;
  margin: 0;
  color: var(--hl-text);
  font-size: 14px;
  font-weight: 500;
  line-height: 1.5;
}

.profile-info-item :deep(.el-tag) {
  color: var(--hl-text);
  font-weight: 600;
}

.profile-value-break {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.profile-email-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
}

.profile-inline-note {
  color: var(--hl-muted);
  font-size: 11.5px;
  font-weight: 400;
}

.profile-readonly-note {
  margin: 16px 0 0;
  padding-top: 14px;
  border-top: 1px dashed var(--hl-border);
  color: var(--hl-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
}

.profile-admin-readonly-card {
  border-color: var(--hl-line-strong);
}

.profile-admin-readonly-text {
  margin: 14px 0 0;
  color: var(--hl-text);
  font-size: 13.5px;
  line-height: 1.75;
}

.profile-form {
  display: flex;
  max-width: 720px;
  flex-direction: column;
  gap: 16px;
  margin-top: 16px;
}

.profile-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
}

.profile-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.profile-label {
  color: var(--hl-text);
  font-size: 13px;
  font-weight: 600;
}

.required-mark {
  color: var(--hl-danger);
}

.optional-hint {
  margin-left: 4px;
  color: var(--hl-muted);
  font-size: 11.5px;
  font-weight: 400;
}

.profile-counter {
  color: var(--hl-muted);
  font-size: 11.5px;
  white-space: nowrap;
}

.profile-field :deep(.el-input__wrapper),
.profile-field :deep(.el-textarea__inner) {
  border-radius: 8px;
  font-family: inherit;
}

.profile-bio-input :deep(.el-textarea__inner) {
  min-height: 112px;
  line-height: 1.65;
}

.profile-field-error {
  margin: 0;
  color: var(--hl-danger);
  font-size: 12px;
  line-height: 1.5;
}

.profile-submit-error {
  margin-bottom: 14px;
}

.profile-form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 4px;
}

.profile-no-change,
.profile-change-hint {
  color: var(--hl-muted);
  font-size: 12px;
}

.profile-state-card {
  padding: 36px 24px;
}

.profile-state-text {
  margin: 0;
  color: var(--hl-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.profile-alert-body {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
}

.profile-alert-text {
  margin: 0;
}

@media (max-width: 760px) {
  :global(body:has([data-testid="profile-root"])) {
    min-width: 0;
  }

  :global(body:has([data-testid="profile-root"]) .app-header) {
    height: auto;
    min-height: 72px;
    flex-wrap: wrap;
    gap: 10px 14px;
    padding: 10px 16px;
  }

  :global(body:has([data-testid="profile-root"]) .header-left),
  :global(body:has([data-testid="profile-root"]) .header-right) {
    flex-wrap: wrap;
    gap: 8px 10px;
  }

  :global(body:has([data-testid="profile-root"]) .top-nav) {
    height: auto;
    flex-wrap: wrap;
  }

  :global(body:has([data-testid="profile-root"]) .nav-link) {
    height: 40px;
    padding: 0 8px;
  }

  .profile-page {
    padding-right: 16px;
    padding-left: 16px;
  }

  .profile-card {
    padding: 18px 16px;
  }

  .profile-info-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
