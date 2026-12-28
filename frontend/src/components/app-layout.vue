<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { useAuthStore } from "../stores/auth";
import type { AuthUser } from "../api/types";
import AppIcon, { type AppIconName } from "./app-icon.vue";

interface NavItem {
  key: string;
  label: string;
  routeName: string;
  icon: AppIconName;
  showDot?: boolean;
}

const NAV_ITEMS_BY_ROLE: Record<AuthUser["role"], NavItem[]> = {
  inheritor: [
    { key: "works", label: "作品管理", routeName: "works", icon: "grid" },
    { key: "ai-assistant", label: "AI 助手", routeName: "ai-assistant", icon: "sparkles", showDot: true },
    { key: "work-upload", label: "上传作品", routeName: "work-upload", icon: "upload" },
    { key: "interests", label: "对接意向", routeName: "interests", icon: "link" },
    { key: "notifications", label: "通知", routeName: "notifications", icon: "bell" },
  ],
  buyer: [
    { key: "buyer-browse", label: "作品浏览", routeName: "buyer-browse", icon: "grid" },
    { key: "ai-assistant", label: "AI 助手", routeName: "ai-assistant", icon: "sparkles", showDot: true },
    { key: "interests", label: "对接意向", routeName: "interests", icon: "link" },
    { key: "notifications", label: "通知", routeName: "notifications", icon: "bell" },
  ],
  admin: [
    { key: "works", label: "作品管理", routeName: "works", icon: "grid" },
    { key: "ai-assistant", label: "AI 助手", routeName: "ai-assistant", icon: "sparkles", showDot: true },
  ],
};

const WORK_FLOW_ROUTE_NAMES = new Set(["works", "analysis-report", "market-match", "copy-publish"]);

const auth = useAuthStore();
const route = useRoute();
const router = useRouter();

const visibleNavItems = computed<NavItem[]>(() => {
  const role = auth.user?.role;
  return role ? (NAV_ITEMS_BY_ROLE[role] ?? []) : [];
});

const activeMenuKey = computed(() => {
  const currentName = typeof route.name === "string" ? route.name : "";
  if (!currentName) {
    return "";
  }
  if (WORK_FLOW_ROUTE_NAMES.has(currentName)) {
    return "works";
  }
  return currentName;
});

const homeRouteName = computed(() => (auth.user?.role === "buyer" ? "buyer-browse" : "works"));
const canViewNotifications = computed(() => auth.user?.role === "inheritor" || auth.user?.role === "buyer");
const userInitial = computed(() => auth.user?.username?.slice(0, 1).toUpperCase() ?? "?");
const hasUserMenu = computed(() => Boolean(auth.user));
const userMenuOpen = ref(false);
const userMenuRootRef = ref<HTMLElement | null>(null);
const userMenuButtonRef = ref<HTMLButtonElement | null>(null);
const userMenuPanelRef = ref<HTMLElement | null>(null);

const USER_MENU_PANEL_ID = "user-menu-panel";

const userRoleLabel = computed(() => {
  const user = auth.user;
  if (!user) {
    return "未登录";
  }
  if (user.role === "buyer") {
    return "买家";
  }
  if (user.role === "admin") {
    return "平台管理员";
  }
  if (user.cert_status === "verified") {
    return "已认证传承人";
  }
  if (user.cert_status === "pending") {
    return "待审核传承人";
  }
  return "传承人";
});

function userMenuItems(): HTMLButtonElement[] {
  return Array.from(userMenuPanelRef.value?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? []);
}

function focusUserMenuItem(index: number): void {
  const items = userMenuItems();
  if (items.length === 0) {
    return;
  }
  const normalized = ((index % items.length) + items.length) % items.length;
  items[normalized]?.focus();
}

function handleDocumentClick(event: MouseEvent): void {
  if (!userMenuOpen.value) {
    return;
  }
  const root = userMenuRootRef.value;
  const target = event.target;
  if (root && target instanceof Node && root.contains(target)) {
    return;
  }
  closeUserMenu(false);
}

function handleWindowKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && userMenuOpen.value) {
    event.preventDefault();
    closeUserMenu(true);
  }
}

async function openUserMenu(focusIndex = 0): Promise<void> {
  if (!hasUserMenu.value) {
    return;
  }
  userMenuOpen.value = true;
  if (typeof document !== "undefined") {
    document.addEventListener("click", handleDocumentClick);
  }
  if (typeof window !== "undefined") {
    window.addEventListener("keydown", handleWindowKeydown);
  }
  await nextTick();
  focusUserMenuItem(focusIndex);
}

function closeUserMenu(restoreFocus = false): void {
  userMenuOpen.value = false;
  if (typeof document !== "undefined") {
    document.removeEventListener("click", handleDocumentClick);
  }
  if (typeof window !== "undefined") {
    window.removeEventListener("keydown", handleWindowKeydown);
  }
  if (restoreFocus) {
    void nextTick(() => userMenuButtonRef.value?.focus());
  }
}

function toggleUserMenu(): void {
  if (userMenuOpen.value) {
    closeUserMenu(false);
  } else {
    void openUserMenu(0);
  }
}

function isSpaceKey(event: KeyboardEvent): boolean {
  return event.key === " " || event.key === "Spacebar" || event.code === "Space";
}

function handleUserMenuTriggerKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    if (userMenuOpen.value) {
      event.preventDefault();
      closeUserMenu(true);
    }
    return;
  }
  if (event.key === "ArrowDown") {
    event.preventDefault();
    if (userMenuOpen.value) {
      focusUserMenuItem(0);
    } else {
      void openUserMenu(0);
    }
    return;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    if (userMenuOpen.value) {
      focusUserMenuItem(-1);
    } else {
      void openUserMenu(-1);
    }
    return;
  }
  if (event.key === "Enter" || isSpaceKey(event)) {
    event.preventDefault();
    void openUserMenu(0);
  }
}

function handleUserMenuPanelKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    event.preventDefault();
    closeUserMenu(true);
    return;
  }
  const items = userMenuItems();
  const activeElement = document.activeElement;
  const currentIndex = activeElement instanceof HTMLButtonElement ? items.indexOf(activeElement) : -1;
  if (event.key === "ArrowDown") {
    event.preventDefault();
    focusUserMenuItem(currentIndex + 1);
    return;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    focusUserMenuItem(currentIndex < 0 ? items.length - 1 : currentIndex - 1);
    return;
  }
  if (event.key === "Home") {
    event.preventDefault();
    focusUserMenuItem(0);
    return;
  }
  if (event.key === "End") {
    event.preventDefault();
    focusUserMenuItem(items.length - 1);
    return;
  }
  if (event.key === "Tab") {
    closeUserMenu(false);
    return;
  }
  if (event.key === "Enter" || isSpaceKey(event)) {
    const target = event.target;
    if (target instanceof HTMLButtonElement && target.getAttribute("role") === "menuitem") {
      event.preventDefault();
      target.click();
    }
  }
}

async function handleProfileNavigate(): Promise<void> {
  closeUserMenu(false);
  await router.push({ name: "profile" });
}

async function handleLogout() {
  closeUserMenu(false);
  await auth.logout();
  ElMessage.success("已退出登录");
  await router.push({ name: "login" });
}

watch(hasUserMenu, (available) => {
  if (!available) {
    closeUserMenu(false);
  }
});

onBeforeUnmount(() => {
  closeUserMenu(false);
});
</script>

<template>
  <div class="layout">
    <header class="app-header">
      <div class="header-left">
        <router-link :to="{ name: homeRouteName }" class="brand-lockup" aria-label="遗脉 HeritageLink 首页">
          <span class="seal" aria-hidden="true">遗</span>
          <span class="brand-text">
            <span class="brand-cn">遗脉</span>
            <span class="brand-en">HERITAGELINK</span>
          </span>
        </router-link>
        <div class="brand-divider" aria-hidden="true"></div>
        <nav class="top-nav" aria-label="主导航">
          <router-link
            v-for="item in visibleNavItems"
            :key="item.key"
            :to="{ name: item.routeName }"
            class="nav-link"
            :class="{ active: activeMenuKey === item.key }"
          >
            <AppIcon :name="item.icon" class="nav-icon" :size="16" />
            <span class="nav-link-label">{{ item.label }}</span>
            <span v-if="item.showDot" class="nav-dot" aria-hidden="true"></span>
          </router-link>
        </nav>
      </div>
      <div class="header-right">
        <router-link v-if="canViewNotifications" :to="{ name: 'notifications' }" class="icon-btn" aria-label="通知中心">
          <AppIcon name="bell" :size="18" />
          <span class="ping" aria-hidden="true"></span>
        </router-link>
        <div ref="userMenuRootRef" class="user-menu-root">
          <button
            ref="userMenuButtonRef"
            type="button"
            class="user-pill"
            :class="{ 'is-open': userMenuOpen }"
            aria-haspopup="menu"
            :aria-expanded="userMenuOpen ? 'true' : 'false'"
            :aria-controls="USER_MENU_PANEL_ID"
            :disabled="!hasUserMenu"
            @click="toggleUserMenu"
            @keydown="handleUserMenuTriggerKeydown"
          >
            <span class="avatar" aria-hidden="true">{{ userInitial }}</span>
            <span class="user-meta">
              <span class="user-name">{{ auth.user?.username ?? "未登录" }}</span>
              <span class="user-role">{{ userRoleLabel }}</span>
            </span>
            <AppIcon
              v-if="hasUserMenu"
              name="chevron-down"
              :size="15"
              class="user-chevron"
              :class="{ 'is-open': userMenuOpen }"
            />
          </button>
          <div
            v-if="userMenuOpen"
            :id="USER_MENU_PANEL_ID"
            ref="userMenuPanelRef"
            class="user-menu-panel"
            role="menu"
            aria-label="用户菜单"
            @keydown="handleUserMenuPanelKeydown"
          >
            <button type="button" role="menuitem" class="user-menu-item" @click="handleProfileNavigate">
              个人资料
            </button>
            <button
              type="button"
              role="menuitem"
              class="user-menu-item user-menu-item--danger user-menu-logout"
              @click="handleLogout"
            >
              退出登录
            </button>
          </div>
        </div>
        <button type="button" class="logout-btn" @click="handleLogout">退出登录</button>
      </div>
    </header>
    <main class="layout-main">
      <router-view />
    </main>
  </div>
</template>

<style scoped>
.layout {
  min-height: 100vh;
}

.app-header {
  display: flex;
  position: sticky;
  z-index: 20;
  top: 0;
  align-items: center;
  justify-content: space-between;
  height: 72px;
  padding: 0 36px;
  background: rgba(253, 252, 249, 0.92);
  border-bottom: 1px solid var(--hl-border);
  backdrop-filter: blur(12px);
}

.header-left {
  display: flex;
  align-items: center;
}

.brand-lockup {
  display: flex;
  align-items: center;
  gap: 13px;
  color: inherit;
  text-decoration: none;
}

.brand-lockup:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 4px;
  border-radius: 6px;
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
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 21px;
  font-weight: 700;
  letter-spacing: 0.14em;
  line-height: 1.1;
}

.brand-en {
  margin-top: 4px;
  color: var(--hl-muted);
  font-family: Georgia, serif;
  font-size: 9px;
  letter-spacing: 0.24em;
  line-height: 1.2;
}

.brand-divider {
  width: 1px;
  height: 30px;
  margin: 0 12px;
  background: var(--hl-border);
}

.top-nav {
  display: flex;
  height: 72px;
  align-items: center;
  gap: 4px;
}

.nav-link {
  position: relative;
  display: inline-flex;
  height: 72px;
  align-items: center;
  gap: 7px;
  padding: 0 15px;
  color: var(--hl-text-secondary);
  font-size: 14px;
  font-weight: 500;
  text-decoration: none;
  transition:
    background-color 160ms ease,
    color 160ms ease;
}

.nav-link:hover {
  color: var(--hl-primary);
}

.nav-link:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: -4px;
}

.nav-icon {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  color: #6d756e;
}

.nav-link.active {
  color: var(--hl-primary);
  font-weight: 700;
}

.nav-link.active .nav-icon {
  color: var(--hl-primary);
}

.nav-link.active::after {
  content: "";
  position: absolute;
  right: 16px;
  bottom: 0;
  left: 16px;
  height: 2px;
  background: var(--hl-vermilion);
  border-radius: 2px 2px 0 0;
}

.nav-dot {
  width: 5px;
  height: 5px;
  margin-left: -2px;
  background: var(--hl-vermilion);
  border-radius: 50%;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 14px;
}

.icon-btn {
  position: relative;
  display: flex;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  color: var(--hl-text-secondary);
  background: transparent;
  border: none;
  border-radius: 8px;
  text-decoration: none;
}

.icon-btn:hover {
  background: var(--hl-sand);
}

.icon-btn:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
}

.ping {
  position: absolute;
  top: 8px;
  right: 9px;
  width: 6px;
  height: 6px;
  background: var(--hl-vermilion);
  border: 1.5px solid var(--hl-card-bg);
  border-radius: 50%;
}

.user-menu-root {
  position: relative;
}

.user-pill {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 5px 8px 5px 5px;
  color: inherit;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 999px;
  font-family: inherit;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    border-color 160ms ease;
}

.user-pill:hover:not(:disabled),
.user-pill.is-open {
  background: var(--hl-paper-soft);
  border-color: var(--hl-line-strong);
}

.user-pill:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
}

.user-pill:disabled {
  cursor: not-allowed;
  opacity: 0.7;
}

.avatar {
  display: flex;
  width: 30px;
  height: 30px;
  align-items: center;
  justify-content: center;
  color: #fff;
  background: var(--hl-primary);
  border-radius: 50%;
  font-family: var(--font-serif);
  font-size: 14px;
}

.user-meta {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}

.user-name {
  color: var(--hl-text);
  font-size: 13px;
  font-weight: 600;
}

.user-role {
  margin-top: 2px;
  color: var(--hl-muted);
  font-size: 11px;
}

.user-chevron {
  color: var(--hl-muted);
  transition: transform 160ms ease;
}

.user-chevron.is-open {
  transform: rotate(180deg);
}

.user-menu-panel {
  position: absolute;
  z-index: 30;
  top: calc(100% + 8px);
  right: 0;
  display: flex;
  min-width: 148px;
  flex-direction: column;
  gap: 2px;
  padding: 6px;
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
  border-radius: 10px;
  box-shadow: 0 12px 28px rgba(32, 38, 34, 0.12);
}

.user-menu-item {
  display: flex;
  width: 100%;
  align-items: center;
  padding: 8px 12px;
  color: var(--hl-text);
  background: transparent;
  border: none;
  border-radius: 6px;
  font-family: inherit;
  font-size: 13px;
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    color 140ms ease;
}

.user-menu-item:hover,
.user-menu-item:focus-visible {
  background: var(--hl-paper-soft);
  outline: none;
}

.user-menu-item:focus-visible {
  box-shadow: inset 0 0 0 2px var(--hl-primary);
}

.user-menu-item--danger {
  color: var(--hl-danger);
}

.user-menu-item--danger:hover,
.user-menu-item--danger:focus-visible {
  background: var(--hl-vermilion-soft);
}

.logout-btn {
  height: 32px;
  padding: 0 12px;
  color: var(--hl-text-secondary);
  background: transparent;
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    color 160ms ease,
    border-color 160ms ease;
}

.logout-btn:hover {
  color: var(--hl-primary);
  background: var(--hl-sand);
  border-color: var(--hl-line-strong);
}

.logout-btn:focus-visible {
  outline: 2px solid var(--hl-primary);
  outline-offset: 2px;
}

.layout-main {
  padding-bottom: 32px;
}
</style>
