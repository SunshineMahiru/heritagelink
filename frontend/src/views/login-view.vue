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
        <span class="brand-mark">遗</span>
        <span>遗脉 HeritageLink</span>
      </div>
      <h1>让非遗技艺<br />被看见、被理解、被传承</h1>
      <p>面向陶瓷与刺绣传承人的智能助手平台：作品分析、技艺提升、市场匹配、营销发布，一条链路走通。</p>
      <ul class="hero-points">
        <li>· 上传作品照片，获取工艺识别与 Grad-CAM 可解释分析报告</li>
        <li>· 检索技艺知识库，获得个性化改进建议</li>
        <li>· 匹配潜在买家与渠道，确认定价并生成多版本文案</li>
      </ul>
    </section>

    <section class="auth-panel">
      <div class="auth-card" data-testid="auth-card">
        <el-tabs v-model="mode" class="auth-tabs">
          <el-tab-pane label="登录" name="login" />
          <el-tab-pane label="注册" name="register" />
        </el-tabs>

        <el-form v-if="mode === 'login'" label-position="top" @submit.prevent="handleLogin">
          <el-form-item label="登录标识" required>
            <el-input
              v-model="loginForm.identifier"
              data-testid="login-identifier"
              placeholder="用户名 / 手机号 / 邮箱"
              maxlength="100"
            />
          </el-form-item>
          <el-form-item label="密码" required>
            <el-input
              v-model="loginForm.password"
              data-testid="login-password"
              type="password"
              show-password
              placeholder="8～64 位，至少包含字母和数字"
              @keyup.enter="handleLogin"
            />
            <div class="form-help">登录失败统一提示“登录标识或密码错误”，不暴露账号是否存在</div>
          </el-form-item>
          <el-button
            type="primary"
            size="large"
            class="full-width"
            data-testid="login-submit"
            :loading="submitting"
            @click="handleLogin"
          >
            登录
          </el-button>
          <div class="flex-between mt-16 small muted">
            <span>登录后按账号角色进入传承人端或买家端</span>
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

          <el-form-item v-if="registerForm.role === 'buyer'" label="注册方式（买家二选一）" required>
            <el-radio-group v-model="registerForm.contactMethod">
              <el-radio-button value="phone">手机号</el-radio-button>
              <el-radio-button value="email">邮箱</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item v-if="sendCodeTarget.type === 'phone'" label="手机号" required>
            <el-input v-model="registerForm.phone" placeholder="请输入大陆手机号" maxlength="11" />
            <div v-if="registerForm.role === 'inheritor'" class="form-help">传承人必须使用手机号注册</div>
          </el-form-item>
          <el-form-item v-else label="邮箱" required>
            <el-input v-model="registerForm.email" placeholder="最长 100 字符（买家可使用邮箱注册）" maxlength="100" />
          </el-form-item>

          <el-form-item label="验证码" required>
            <div class="code-row">
              <el-input v-model="registerForm.code" placeholder="6 位数字验证码（5 分钟内有效）" maxlength="6" />
              <el-button :loading="sendingCode" :disabled="codeCountdown > 0" @click="handleSendCode">
                {{ codeCountdown > 0 ? `${codeCountdown}s 后可重发` : "发送验证码" }}
              </el-button>
            </div>
            <div class="form-help">60 秒后可重发（resend_after=60），5 分钟内有效（expires_in=300）</div>
          </el-form-item>

          <el-form-item label="密码" required>
            <el-input
              v-model="registerForm.password"
              type="password"
              show-password
              placeholder="8～64 位，至少包含一个字母和一个数字，无空白"
            />
          </el-form-item>

          <template v-if="registerForm.role === 'inheritor'">
            <el-form-item label="真实姓名" required>
              <el-input v-model="registerForm.realName" placeholder="1～50 字符，用于展示与认证" maxlength="50" />
            </el-form-item>
            <el-form-item label="擅长工艺（craft_types，1～2 项）" required>
              <el-checkbox-group v-model="registerForm.craftTypes">
                <el-checkbox v-for="item in PHONE_CRAFT_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="子类（sub_types，须属于已选工艺类型）" required>
              <el-checkbox-group v-model="registerForm.subTypes">
                <el-checkbox v-for="item in availableSubTypes" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
              <div class="form-help">P0 覆盖青花瓷、粉彩瓷、苏绣、湘绣</div>
            </el-form-item>
            <el-form-item label="所在地区" required>
              <el-input v-model="registerForm.region" placeholder="如：江西省景德镇市" maxlength="100" />
            </el-form-item>
            <el-form-item label="工作室名称（选填）">
              <el-input v-model="registerForm.studioName" placeholder="1～100 字符" maxlength="100" />
            </el-form-item>
            <el-alert
              type="info"
              :closable="false"
              title="P0：传承人资料填写完整即认证通过（verified），注册成功直接登录；认证材料提交与管理员审核为 P1。"
            />
          </template>

          <template v-else>
            <el-form-item label="买家类型（buyer_type）" required>
              <el-select v-model="registerForm.buyerType" placeholder="请选择买家类型" class="full-width">
                <el-option label="品牌方（brand）" value="brand" />
                <el-option label="平台 / 渠道（platform）" value="platform" />
                <el-option label="收藏者（collector）" value="collector" />
                <el-option label="设计师（designer）" value="designer" />
                <el-option label="其他（other）" value="other" />
              </el-select>
            </el-form-item>
            <el-form-item label="感兴趣工艺（interested_crafts，1～2 项）" required>
              <el-checkbox-group v-model="registerForm.interestedCrafts">
                <el-checkbox v-for="item in PHONE_CRAFT_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="公司 / 机构名称（选填）">
              <el-input v-model="registerForm.companyName" placeholder="1～100 字符" maxlength="100" />
            </el-form-item>
            <el-form-item label="预算区间（选填，仅展示偏好）">
              <el-input v-model="registerForm.budgetRange" placeholder="1～50 字符" maxlength="50" />
            </el-form-item>
            <el-form-item label="简介（选填）">
              <el-input
                v-model="registerForm.buyerBio"
                type="textarea"
                :rows="2"
                placeholder="1～1000 字符"
                maxlength="1000"
              />
            </el-form-item>
            <el-alert type="info" :closable="false" title="买家 cert_status=null；注册成功直接登录。" />
          </template>

          <el-button type="primary" size="large" class="full-width mt-16" :loading="submitting" @click="handleRegister">
            注册并进入
          </el-button>
        </el-form>
      </div>
    </section>
  </main>
</template>

<style scoped>
.auth-page {
  display: grid;
  grid-template-columns: 1.05fr 1fr;
  min-height: 100vh;
  background: #fff;
}

.auth-hero {
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 72px 88px;
  color: #fff;
  background: linear-gradient(150deg, #1f3c66 0%, #2f6fd0 55%, #5aa6f5 100%);
}

.hero-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 40px;
  font-size: 18px;
  font-weight: 600;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  color: #1f3c66;
  background: #fff;
  border-radius: 8px;
  font-weight: 700;
}

.auth-hero h1 {
  margin: 0 0 16px;
  font-size: 40px;
  line-height: 1.3;
}

.auth-hero p {
  max-width: 480px;
  margin: 0;
  color: rgb(255 255 255 / 82%);
  font-size: 16px;
  line-height: 1.9;
}

.hero-points {
  margin: 36px 0 0;
  padding: 0;
  color: rgb(255 255 255 / 90%);
  list-style: none;
  line-height: 2.2;
}

.auth-panel {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px;
  background: var(--hl-bg);
}

.auth-card {
  width: 520px;
  max-height: calc(100vh - 80px);
  overflow-y: auto;
  padding: 28px 36px;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 8px 32px rgb(31 60 102 / 10%);
}

.auth-tabs {
  margin-bottom: 8px;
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
