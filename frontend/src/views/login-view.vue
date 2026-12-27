<script setup lang="ts">
import { computed, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { authApi } from "../api/auth";
import type { BuyerRegisterRequest, InheritorRegisterRequest, RegisterRequest } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { toUserMessage } from "../utils/error";
import { CRAFT_TYPE_OPTIONS, getSubTypeOptions } from "../utils/taxonomy";

type AuthMode = "login" | "register";
type RegisterRole = "inheritor" | "buyer";
type ContactMethod = "phone" | "email";

const PHONE_PATTERN = /^1[3-9]\d{9}$/;
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PASSWORD_PATTERN = /^(?=.*[A-Za-z])(?=.*\d)\S{8,64}$/;

const PHONE_CRAFT_OPTIONS = CRAFT_TYPE_OPTIONS.map((item) => ({ value: item.value, label: item.label }));

const auth = useAuthStore();
const router = useRouter();
const route = useRoute();

const mode = ref<AuthMode>("login");
const submitting = ref(false);
const sendingCode = ref(false);
const codeCountdown = ref(0);
const challengeId = ref<number | null>(null);
let countdownTimer: ReturnType<typeof setInterval> | null = null;

const loginForm = reactive({
  identifier: "",
  password: "",
});

const registerForm = reactive({
  role: "inheritor" as RegisterRole,
  username: "",
  contactMethod: "phone" as ContactMethod,
  phone: "",
  email: "",
  code: "",
  password: "",
  realName: "",
  craftTypes: ["ceramic"] as string[],
  subTypes: [] as string[],
  region: "",
  studioName: "",
  buyerType: "",
  interestedCrafts: ["ceramic"] as string[],
  companyName: "",
  budgetRange: "",
  buyerBio: "",
});

const availableSubTypes = computed(() => {
  const items = registerForm.craftTypes.flatMap((craft) =>
    getSubTypeOptions(craft as "ceramic" | "embroidery").map((item) => ({ ...item, craft })),
  );
  return items;
});

const sendCodeTarget = computed(() => {
  if (registerForm.role === "buyer" && registerForm.contactMethod === "email") {
    return { type: "email" as const, value: registerForm.email.trim() };
  }
  return { type: "phone" as const, value: registerForm.phone.trim() };
});

watch(
  () => registerForm.craftTypes,
  (crafts) => {
    const allowed = new Set(
      crafts.flatMap((craft) => getSubTypeOptions(craft as "ceramic" | "embroidery").map((item) => item.value)),
    );
    registerForm.subTypes = registerForm.subTypes.filter((item) => allowed.has(item));
  },
  { deep: true },
);

watch(
  () => registerForm.role,
  (role) => {
    if (role === "inheritor") {
      registerForm.contactMethod = "phone";
    }
  },
);

onUnmounted(() => {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
  }
});

function startCountdown(seconds: number) {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
  }
  codeCountdown.value = seconds;
  countdownTimer = setInterval(() => {
    codeCountdown.value -= 1;
    if (codeCountdown.value <= 0) {
      codeCountdown.value = 0;
      if (countdownTimer !== null) {
        clearInterval(countdownTimer);
        countdownTimer = null;
      }
    }
  }, 1000);
}

async function handleSendCode() {
  const target = sendCodeTarget.value;
  if (target.type === "email") {
    if (!EMAIL_PATTERN.test(target.value) || target.value.length > 100) {
      ElMessage.warning("请输入正确的邮箱地址");
      return;
    }
  } else if (!PHONE_PATTERN.test(target.value)) {
    ElMessage.warning("请输入正确的大陆手机号");
    return;
  }
  sendingCode.value = true;
  try {
    const result = await authApi.sendVerificationCode({
      target_type: target.type,
      target: target.value,
      purpose: "register",
    });
    challengeId.value = result.challenge_id;
    startCountdown(result.resend_after || 60);
    ElMessage.success(`验证码已发送至 ${result.target_masked}，5 分钟内有效`);
  } catch (error) {
    ElMessage.error(toUserMessage(error));
  } finally {
    sendingCode.value = false;
  }
}

function validatePassword(password: string): boolean {
  return PASSWORD_PATTERN.test(password);
}

async function handleLogin() {
  if (!loginForm.identifier.trim()) {
    ElMessage.warning("请输入登录标识");
    return;
  }
  if (!loginForm.password) {
    ElMessage.warning("请输入密码");
    return;
  }
  submitting.value = true;
  try {
    await auth.login({ identifier: loginForm.identifier.trim(), password: loginForm.password });
    ElMessage.success("登录成功");
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : auth.homePath;
    await router.push(redirect);
  } catch (error) {
    ElMessage.error(toUserMessage(error));
  } finally {
    submitting.value = false;
  }
}

function buildRegisterPayload(): RegisterRequest | null {
  const username = registerForm.username.trim();
  if (!/^[A-Za-z0-9_]{3,50}$/.test(username)) {
    ElMessage.warning("用户名需为 3～50 位字母、数字或下划线");
    return null;
  }
  if (challengeId.value === null || !/^\d{6}$/.test(registerForm.code.trim())) {
    ElMessage.warning("请先获取并填写 6 位验证码");
    return null;
  }
  if (!validatePassword(registerForm.password)) {
    ElMessage.warning("密码需为 8～64 位，至少包含一个字母和一个数字且不含空白");
    return null;
  }

  if (registerForm.role === "inheritor") {
    const phone = registerForm.phone.trim();
    if (!PHONE_PATTERN.test(phone)) {
      ElMessage.warning("传承人必须使用正确的手机号注册");
      return null;
    }
    if (!registerForm.realName.trim()) {
      ElMessage.warning("请填写真实姓名");
      return null;
    }
    if (registerForm.craftTypes.length < 1 || registerForm.craftTypes.length > 2) {
      ElMessage.warning("擅长工艺需选择 1～2 项");
      return null;
    }
    if (registerForm.subTypes.length < 1 || registerForm.subTypes.length > 10) {
      ElMessage.warning("请至少选择 1 个子类");
      return null;
    }
    if (!registerForm.region.trim()) {
      ElMessage.warning("请填写所在地区");
      return null;
    }
    const payload: InheritorRegisterRequest = {
      role: "inheritor",
      username,
      password: registerForm.password,
      phone,
      email: null,
      challenge_id: challengeId.value,
      verification_code: registerForm.code.trim(),
      real_name: registerForm.realName.trim(),
      craft_types: registerForm.craftTypes as Array<"ceramic" | "embroidery">,
      sub_types: [...registerForm.subTypes],
      region: registerForm.region.trim(),
      studio_name: registerForm.studioName.trim() || null,
    };
    return payload;
  }

  const isEmail = registerForm.contactMethod === "email";
  const phone = isEmail ? null : registerForm.phone.trim();
  const email = isEmail ? registerForm.email.trim() : null;
  if (isEmail) {
    if (!email || !EMAIL_PATTERN.test(email) || email.length > 100) {
      ElMessage.warning("请输入正确的邮箱地址");
      return null;
    }
  } else if (!phone || !PHONE_PATTERN.test(phone)) {
    ElMessage.warning("请输入正确的手机号");
    return null;
  }
  if (!registerForm.buyerType) {
    ElMessage.warning("请选择买家类型");
    return null;
  }
  if (registerForm.interestedCrafts.length < 1 || registerForm.interestedCrafts.length > 2) {
    ElMessage.warning("感兴趣工艺需选择 1～2 项");
    return null;
  }
  const payload: BuyerRegisterRequest = {
    role: "buyer",
    username,
    password: registerForm.password,
    phone,
    email,
    challenge_id: challengeId.value,
    verification_code: registerForm.code.trim(),
    buyer_type: registerForm.buyerType as BuyerRegisterRequest["buyer_type"],
    interested_crafts: registerForm.interestedCrafts as Array<"ceramic" | "embroidery">,
    company_name: registerForm.companyName.trim() || null,
    budget_range: registerForm.budgetRange.trim() || null,
    bio: registerForm.buyerBio.trim() || null,
  };
  return payload;
}

async function handleRegister() {
  const payload = buildRegisterPayload();
  if (!payload) {
    return;
  }
  submitting.value = true;
  try {
    await auth.register(payload);
    ElMessage.success("注册成功，已自动登录");
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : auth.homePath;
    await router.push(redirect);
  } catch (error) {
    ElMessage.error(toUserMessage(error));
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <main class="auth-page">
    <section class="auth-hero">
      <div class="hero-brand">
        <span class="seal" aria-hidden="true">遗</span>
        <span class="brand-text">
          <span class="brand-cn">遗脉</span>
          <span class="brand-en">HERITAGELINK</span>
        </span>
      </div>

      <div class="hero-copy">
        <div class="hero-kicker">INTANGIBLE CULTURAL HERITAGE</div>
        <h1 class="hero-poem">器以载道<br />技有所承</h1>
        <p class="hero-desc">
          为非遗技艺建立可信的数字档案，以人工智能梳理工艺脉络、连接市场需求，让每一门手艺被看见、被理解、被传承。
        </p>
        <ul class="hero-points">
          <li class="hp">
            <span class="hp-ic" aria-hidden="true">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
                <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
              </svg>
            </span>
            <span>工艺知识检索 · 答复附原文出处</span>
          </li>
          <li class="hp">
            <span class="hp-ic" aria-hidden="true">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path
                  d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"
                />
                <path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65" />
                <path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65" />
              </svg>
            </span>
            <span>作品图像与工艺特征的智能分析</span>
          </li>
          <li class="hp">
            <span class="hp-ic" aria-hidden="true">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
                <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
              </svg>
            </span>
            <span>促成传承人与收藏者的精准对接</span>
          </li>
        </ul>
      </div>

      <svg class="vase-art" viewBox="0 0 240 460" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="hl-login-vase" x1="0" x2="1">
            <stop offset="0" stop-color="#DCE7EF" stop-opacity="0.88" />
            <stop offset="0.45" stop-color="#FFFFFF" stop-opacity="0.96" />
            <stop offset="1" stop-color="#B9CDDD" stop-opacity="0.9" />
          </linearGradient>
        </defs>
        <path
          d="M95 18 H145 L141 58 C141 74 174 86 182 132 C194 200 188 332 162 412 L155 430 H85 L78 412 C52 332 46 200 58 132 C66 86 99 74 99 58 Z"
          fill="url(#hl-login-vase)"
          stroke="#8FB0C9"
          stroke-width="1.5"
        />
        <path d="M93 34 H147 M95 44 H145" stroke="#2F5D8C" stroke-width="2" />
        <g stroke="#2F5D8C" fill="none" stroke-width="1.5" opacity="0.8">
          <path d="M62 150 Q120 120 178 150 T182 190 Q120 162 58 190" />
          <path d="M56 286 Q120 318 184 286 M54 302 Q120 334 186 302" />
          <path d="M84 214 C96 188 126 188 138 214 C126 238 96 238 84 214 Z" />
          <circle cx="120" cy="214" r="8" />
          <path d="M72 236 C90 222 98 250 120 238 C142 226 150 254 170 236" />
          <path d="M74 256 C92 242 100 270 120 258 C140 246 150 274 168 256" />
        </g>
        <rect x="106" y="158" width="22" height="22" rx="2" fill="#B23A2C" opacity="0.88" />
        <text x="117" y="174" text-anchor="middle" font-size="13" fill="#FFF8F2" font-family="KaiTi">遗</text>
      </svg>

      <div class="hero-foot">遗脉 HERITAGELINK · 非遗技艺数字化保护与传承平台</div>
    </section>

    <section class="auth-panel">
      <div class="auth-card" data-testid="auth-card">
        <div class="login-eyebrow">{{ mode === "login" ? "欢迎回来" : "加入遗脉" }}</div>
        <h1 class="login-heading">{{ mode === "login" ? "登录遗脉工作台" : "创建遗脉账号" }}</h1>
        <p class="login-sub">
          {{
            mode === "login"
              ? "进入遗脉工作台，管理工艺作品与智能分析任务。"
              : "注册传承人或买家账号，记录与传扬非遗工艺之美。"
          }}
        </p>

        <el-tabs v-model="mode" class="auth-tabs">
          <el-tab-pane label="登录" name="login" />
          <el-tab-pane label="注册" name="register" />
        </el-tabs>

        <el-form v-if="mode === 'login'" label-position="top" @submit.prevent="handleLogin">
          <el-form-item label="手机号 / 用户名" required>
            <el-input
              v-model="loginForm.identifier"
              data-testid="login-identifier"
              placeholder="请输入手机号、用户名或邮箱"
              maxlength="100"
            >
              <template #prefix>
                <svg
                  class="field-icon"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
                  <circle cx="12" cy="7" r="4" />
                </svg>
              </template>
            </el-input>
          </el-form-item>
          <el-form-item label="登录密码" required>
            <el-input
              v-model="loginForm.password"
              data-testid="login-password"
              type="password"
              show-password
              placeholder="请输入登录密码（8～64 位，至少包含字母和数字）"
              @keyup.enter="handleLogin"
            >
              <template #prefix>
                <svg
                  class="field-icon"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
                  <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                </svg>
              </template>
            </el-input>
            <div class="form-help">登录失败时将统一提示，保障账号信息安全。</div>
          </el-form-item>
          <el-button
            type="primary"
            size="large"
            class="full-width login-submit"
            data-testid="login-submit"
            :loading="submitting"
            @click="handleLogin"
          >
            登录
          </el-button>
          <div class="login-notice">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path
                d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"
              />
              <path d="m9 12 2 2 4-4" />
            </svg>
            <span>平台采用加密认证方式。登录后将按账号角色进入相应工作台。</span>
          </div>
        </el-form>

        <el-form v-else label-position="top" @submit.prevent="handleRegister">
          <el-form-item label="注册角色" required>
            <el-radio-group v-model="registerForm.role">
              <el-radio value="inheritor">传承人</el-radio>
              <el-radio value="buyer">买家</el-radio>
            </el-radio-group>
          </el-form-item>

          <el-form-item label="用户名" required>
            <el-input v-model="registerForm.username" placeholder="3～50 位字母、数字或下划线" maxlength="50" />
          </el-form-item>

          <el-form-item v-if="registerForm.role === 'buyer'" label="注册方式（手机号或邮箱）" required>
            <el-radio-group v-model="registerForm.contactMethod">
              <el-radio-button value="phone">手机号</el-radio-button>
              <el-radio-button value="email">邮箱</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item v-if="sendCodeTarget.type === 'phone'" label="手机号" required>
            <el-input v-model="registerForm.phone" placeholder="请输入中国大陆手机号" maxlength="11" />
            <div v-if="registerForm.role === 'inheritor'" class="form-help">传承人账号须使用手机号注册。</div>
          </el-form-item>
          <el-form-item v-else label="邮箱" required>
            <el-input
              v-model="registerForm.email"
              placeholder="不超过 100 个字符（买家可使用邮箱注册）"
              maxlength="100"
            />
          </el-form-item>

          <el-form-item label="验证码" required>
            <div class="code-row">
              <el-input v-model="registerForm.code" placeholder="6 位数字验证码（5 分钟内有效）" maxlength="6" />
              <el-button :loading="sendingCode" :disabled="codeCountdown > 0" @click="handleSendCode">
                {{ codeCountdown > 0 ? `${codeCountdown} 秒后可重发` : "发送验证码" }}
              </el-button>
            </div>
            <div class="form-help">验证码 60 秒后可重新发送，5 分钟内有效。</div>
          </el-form-item>

          <el-form-item label="登录密码" required>
            <el-input
              v-model="registerForm.password"
              type="password"
              show-password
              placeholder="8～64 位，至少包含一个字母和一个数字，无空白"
            />
          </el-form-item>

          <template v-if="registerForm.role === 'inheritor'">
            <el-form-item label="真实姓名" required>
              <el-input
                v-model="registerForm.realName"
                placeholder="1～50 个字符，用于公开展示与身份认证"
                maxlength="50"
              />
            </el-form-item>
            <el-form-item label="擅长工艺（选择 1～2 项）" required>
              <el-checkbox-group v-model="registerForm.craftTypes">
                <el-checkbox v-for="item in PHONE_CRAFT_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="子类（须与所选工艺类型相符）" required>
              <el-checkbox-group v-model="registerForm.subTypes">
                <el-checkbox v-for="item in availableSubTypes" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
              <div class="form-help">当前支持青花瓷、粉彩瓷、苏绣、湘绣四类工艺。</div>
            </el-form-item>
            <el-form-item label="所在地区" required>
              <el-input v-model="registerForm.region" placeholder="如：江西省景德镇市" maxlength="100" />
            </el-form-item>
            <el-form-item label="工作室名称（选填）">
              <el-input v-model="registerForm.studioName" placeholder="1～100 个字符" maxlength="100" />
            </el-form-item>
            <el-alert
              type="info"
              :closable="false"
              title="传承人资料填写完整即完成认证并直接登录；认证材料提交与管理员审核将在后续版本开放。"
            />
          </template>

          <template v-else>
            <el-form-item label="买家类型" required>
              <el-select v-model="registerForm.buyerType" placeholder="请选择买家类型" class="full-width">
                <el-option label="品牌方" value="brand" />
                <el-option label="平台 / 渠道" value="platform" />
                <el-option label="收藏者" value="collector" />
                <el-option label="设计师" value="designer" />
                <el-option label="其他" value="other" />
              </el-select>
            </el-form-item>
            <el-form-item label="感兴趣工艺（选择 1～2 项）" required>
              <el-checkbox-group v-model="registerForm.interestedCrafts">
                <el-checkbox v-for="item in PHONE_CRAFT_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="公司 / 机构名称（选填）">
              <el-input v-model="registerForm.companyName" placeholder="1～100 个字符" maxlength="100" />
            </el-form-item>
            <el-form-item label="预算区间（选填，仅展示偏好）">
              <el-input v-model="registerForm.budgetRange" placeholder="1～50 个字符" maxlength="50" />
            </el-form-item>
            <el-form-item label="简介（选填）">
              <el-input
                v-model="registerForm.buyerBio"
                type="textarea"
                :rows="2"
                placeholder="1～1000 个字符"
                maxlength="1000"
              />
            </el-form-item>
            <el-alert type="info" :closable="false" title="买家账号无需传承人认证，注册成功后将直接登录。" />
          </template>

          <el-button type="primary" size="large" class="full-width mt-16" :loading="submitting" @click="handleRegister">
            注册并进入工作台
          </el-button>
        </el-form>
      </div>
    </section>
  </main>
</template>

<style scoped>
.auth-page {
  display: grid;
  grid-template-columns: 46% 54%;
  min-height: 100vh;
  align-items: stretch;
}

.auth-hero {
  position: sticky;
  top: 0;
  display: flex;
  align-self: flex-start;
  height: 100vh;
  min-height: 640px;
  flex-direction: column;
  justify-content: space-between;
  overflow: hidden;
  padding: 56px 58px;
  color: #f6f1e7;
  background: #18314a;
}

.auth-hero::before {
  content: "";
  position: absolute;
  inset: 0;
  background: radial-gradient(circle at 78% 42%, rgba(104, 151, 183, 0.22), transparent 55%);
  pointer-events: none;
}

.hero-brand {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 13px;
}

.seal {
  display: flex;
  width: 38px;
  height: 38px;
  align-items: center;
  justify-content: center;
  color: #fff8f2;
  background: var(--hl-vermilion);
  border-radius: 4px;
  box-shadow:
    inset 0 0 0 1.5px rgba(255, 248, 242, 0.32),
    0 2px 5px rgba(178, 58, 44, 0.18);
  font-family: var(--font-kai);
  font-size: 23px;
  font-weight: 700;
  line-height: 1;
}

.brand-text {
  display: flex;
  flex-direction: column;
}

.brand-cn {
  color: #f8f3e8;
  font-family: var(--font-serif);
  font-size: 24px;
  font-weight: 700;
  letter-spacing: 0.14em;
  line-height: 1.1;
}

.brand-en {
  margin-top: 4px;
  color: rgba(248, 243, 232, 0.6);
  font-family: Georgia, serif;
  font-size: 9px;
  letter-spacing: 0.24em;
}

.hero-copy {
  position: relative;
  z-index: 2;
  width: 100%;
  max-width: 368px;
  margin-top: 48px;
}

.hero-kicker {
  margin-bottom: 16px;
  color: #d8c39b;
  font-size: 11px;
  letter-spacing: 0.2em;
}

.hero-poem {
  margin: 0 0 18px;
  color: #fbf7ef;
  font-family: var(--font-kai);
  font-size: 42px;
  font-weight: 400;
  letter-spacing: 0.12em;
  line-height: 1.35;
}

.hero-desc {
  margin: 0 0 34px;
  color: rgba(244, 239, 229, 0.78);
  font-size: 14px;
  line-height: 1.9;
  text-wrap: pretty;
}

.hero-points {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.hp {
  display: flex;
  align-items: center;
  gap: 11px;
  color: rgba(248, 244, 236, 0.92);
  font-size: 13.5px;
}

.hp-ic {
  display: flex;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  color: #d9c39a;
  background: rgba(255, 255, 255, 0.09);
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 8px;
}

.hp-ic svg {
  width: 15px;
  height: 15px;
}

.vase-art {
  position: absolute;
  right: 8px;
  bottom: 36px;
  width: 224px;
  height: 440px;
  opacity: 0.96;
  pointer-events: none;
}

.hero-foot {
  position: relative;
  z-index: 2;
  color: rgba(244, 239, 229, 0.48);
  font-size: 11.5px;
  letter-spacing: 0.06em;
}

.auth-panel {
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 48px 60px 64px;
  background: var(--hl-card-bg);
}

.auth-card {
  width: 400px;
  max-height: none;
  overflow: visible;
  padding: 4px;
}

.login-eyebrow {
  color: var(--hl-vermilion);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.16em;
}

.login-heading {
  margin: 10px 0 8px;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 30px;
  font-weight: 700;
  letter-spacing: 0.05em;
  line-height: 1.3;
}

.login-sub {
  margin: 0 0 28px;
  color: var(--hl-text-secondary);
  font-size: 13.5px;
}

.auth-tabs {
  margin-bottom: 20px;
}

.auth-card :deep(.el-tabs__header) {
  margin-bottom: 20px;
}

.auth-card :deep(.el-tabs__nav-wrap::after) {
  height: 1px;
  background: var(--hl-border);
}

.auth-card :deep(.el-tabs__item) {
  height: 40px;
  padding: 0;
  margin-right: 24px;
  color: var(--hl-muted);
  font-size: 14px;
}

.auth-card :deep(.el-tabs__item.is-active) {
  color: var(--hl-primary);
  font-weight: 700;
}

.auth-card :deep(.el-tabs__active-bar) {
  height: 2px;
  background: var(--hl-primary);
}

.auth-card :deep(.el-form-item) {
  margin-bottom: 18px;
}

.auth-card :deep(.el-form-item__label) {
  margin-bottom: 4px;
  color: var(--hl-text-secondary);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
}

.auth-card :deep(.el-input__wrapper),
.auth-card :deep(.el-select__wrapper) {
  min-height: 46px;
  padding: 1px 13px;
  background: #fff;
  border-radius: 9px;
  box-shadow: 0 0 0 1px var(--hl-line-strong) inset;
}

.auth-card :deep(.el-input__wrapper.is-focus),
.auth-card :deep(.el-select__wrapper.is-focused) {
  box-shadow: 0 0 0 1px var(--hl-primary) inset;
}

.auth-card :deep(.el-input__inner) {
  color: var(--hl-text);
  font-size: 14px;
}

.auth-card :deep(.el-input__inner::placeholder),
.auth-card :deep(.el-textarea__inner::placeholder) {
  color: var(--hl-muted);
}

.auth-card :deep(.el-textarea__inner) {
  padding: 10px 13px;
  background: #fff;
  border-radius: 9px;
  box-shadow: 0 0 0 1px var(--hl-line-strong) inset;
}

.auth-card :deep(.el-textarea__inner:focus) {
  box-shadow: 0 0 0 1px var(--hl-primary) inset;
}

.field-icon {
  width: 16px;
  height: 16px;
  color: var(--hl-muted);
}

.auth-card :deep(.el-button--primary) {
  min-height: 46px;
  background: var(--hl-primary);
  border-color: var(--hl-primary);
  border-radius: 9px;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.1em;
}

.auth-card :deep(.el-button--primary:hover),
.auth-card :deep(.el-button--primary:focus-visible) {
  background: var(--hl-primary-hover);
  border-color: var(--hl-primary-hover);
}

.auth-card :deep(.el-checkbox__input.is-checked .el-checkbox__inner),
.auth-card :deep(.el-radio__input.is-checked .el-radio__inner) {
  background-color: var(--hl-primary);
  border-color: var(--hl-primary);
}

.auth-card :deep(.el-checkbox__input.is-checked + .el-checkbox__label),
.auth-card :deep(.el-radio__input.is-checked + .el-radio__label) {
  color: var(--hl-primary);
}

.auth-card :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) {
  background: var(--hl-primary);
  border-color: var(--hl-primary);
  box-shadow: -1px 0 0 0 var(--hl-primary);
}

.auth-card :deep(.el-alert) {
  border-radius: 8px;
}

.login-submit {
  margin-top: 8px;
}

.login-notice {
  display: flex;
  gap: 8px;
  margin-top: 22px;
  padding: 11px 13px;
  color: var(--hl-muted);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.6;
}

.login-notice svg {
  width: 15px;
  height: 15px;
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--hl-celadon);
}

.code-row {
  display: flex;
  width: 100%;
  gap: 8px;
}

.full-width {
  width: 100%;
}
</style>
