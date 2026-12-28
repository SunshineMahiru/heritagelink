import { computed, ref } from "vue";
import { defineStore } from "pinia";

import { authApi } from "../api/auth";
import { configureHttp, setAccessToken } from "../api/http";
import type { AuthUser, LoginRequest, RegisterRequest, TokenResponse } from "../api/types";

export const useAuthStore = defineStore("auth", () => {
  const accessToken = ref<string | null>(null);
  const user = ref<AuthUser | null>(null);
  const initialized = ref(false);
  let refreshPromise: Promise<string | null> | null = null;

  function applySession(session: TokenResponse): void {
    accessToken.value = session.access_token;
    setAccessToken(session.access_token);
    user.value = session.user;
  }

  function clearSession(): void {
    accessToken.value = null;
    user.value = null;
    setAccessToken(null);
  }

  async function refreshSession(): Promise<string | null> {
    if (refreshPromise) {
      return refreshPromise;
    }
    refreshPromise = (async () => {
      try {
        const session = await authApi.refresh();
        applySession(session);
        return session.access_token;
      } catch {
        clearSession();
        return null;
      } finally {
        refreshPromise = null;
      }
    })();
    return refreshPromise;
  }

  configureHttp({
    refresh: refreshSession,
    onAuthFailure: clearSession,
  });

  async function bootstrap(): Promise<void> {
    if (initialized.value) {
      return;
    }
    try {
      await refreshSession();
      if (accessToken.value && !user.value) {
        user.value = (await authApi.me()).user;
      }
    } catch {
      clearSession();
    } finally {
      initialized.value = true;
    }
  }

  async function login(payload: LoginRequest): Promise<AuthUser> {
    const session = await authApi.login(payload);
    applySession(session);
    return session.user;
  }

  async function register(payload: RegisterRequest): Promise<AuthUser> {
    const session = await authApi.register(payload);
    applySession(session);
    return session.user;
  }

  async function logout(): Promise<void> {
    try {
      await authApi.logout();
    } catch {
      // 登出失败不阻塞本地会话清理
    } finally {
      clearSession();
    }
  }

  async function logoutAll(): Promise<void> {
    try {
      await authApi.logoutAll();
    } finally {
      clearSession();
    }
  }

  const isAuthenticated = computed(() => accessToken.value !== null);
  const role = computed(() => user.value?.role ?? null);
  const homePath = computed(() => (user.value?.role === "buyer" ? "/buyer/works" : "/works"));

  return {
    accessToken,
    user,
    initialized,
    isAuthenticated,
    role,
    homePath,
    bootstrap,
    refreshSession,
    login,
    register,
    logout,
    logoutAll,
    clearSession,
  };
});
