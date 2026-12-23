<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";

import { useAuthStore } from "../stores/auth";

const auth = useAuthStore();
const router = useRouter();

const roleLabel = computed(() => {
  if (auth.user?.role === "buyer") {
    return "买家端";
  }
  if (auth.user?.role === "admin") {
    return "管理端";
  }
  return "传承人端";
});

const certLabel = computed(() => {
  if (auth.user?.role !== "inheritor") {
    return "";
  }
  if (auth.user?.cert_status === "verified") {
    return "已认证";
  }
  if (auth.user?.cert_status === "pending") {
    return "待审核";
  }
  return "未认证";
});

async function handleLogout() {
  await auth.logout();
  ElMessage.success("已退出登录");
  await router.push({ name: "login" });
}
</script>

<template>
  <div class="layout">
    <header class="app-header">
      <div class="header-left">
        <span class="brand-mark">遗</span>
        <span class="brand-name"
          >遗脉 <span class="brand-sub">HeritageLink · {{ roleLabel }}</span></span
        >
        <nav class="top-nav" aria-label="主导航">
          <template v-if="auth.user?.role === 'buyer'">
            <router-link :to="{ name: 'buyer-browse' }" class="nav-link" active-class="active">作品浏览</router-link>
          </template>
          <template v-else-if="auth.user?.role === 'inheritor'">
            <router-link :to="{ name: 'works' }" class="nav-link" active-class="active">作品管理</router-link>
            <router-link :to="{ name: 'work-upload' }" class="nav-link" active-class="active">上传作品</router-link>
          </template>
          <template v-if="auth.user?.role === 'inheritor' || auth.user?.role === 'buyer'">
            <router-link :to="{ name: 'interests' }" class="nav-link" active-class="active">对接意向</router-link>
            <router-link :to="{ name: 'notifications' }" class="nav-link" active-class="active">通知</router-link>
          </template>
        </nav>
      </div>
      <div class="header-right">
        <span class="user-chip">
          <span class="avatar">{{ auth.user?.username?.slice(0, 1).toUpperCase() ?? "?" }}</span>
          <span>{{ auth.user?.username ?? "未登录" }}</span>
          <el-tag v-if="certLabel" :type="auth.user?.cert_status === 'verified' ? 'success' : 'info'" size="small">
            {{ certLabel }}
          </el-tag>
        </span>
        <el-button size="small" @click="handleLogout">退出登录</el-button>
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
  z-index: 10;
  top: 0;
  align-items: center;
  justify-content: space-between;
  height: 60px;
  padding: 0 32px;
  background: #fff;
  border-bottom: 1px solid var(--hl-border);
}

.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: #fff;
  background: var(--hl-primary);
  border-radius: 8px;
  font-weight: 700;
}

.brand-name {
  font-size: 16px;
  font-weight: 600;
}

.brand-sub {
  color: var(--hl-muted);
  font-size: 12px;
  font-weight: 400;
}

.top-nav {
  display: flex;
  gap: 4px;
  margin-left: 24px;
}

.nav-link {
  padding: 6px 14px;
  color: var(--hl-text-secondary);
  border-radius: 6px;
  font-size: 14px;
}

.nav-link:hover {
  background: var(--hl-bg);
}

.nav-link.active {
  color: var(--hl-primary);
  background: #ecf5ff;
  font-weight: 600;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.user-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  color: #fff;
  background: #2f6fd0;
  border-radius: 50%;
  font-size: 12px;
}

.layout-main {
  padding-bottom: 32px;
}
</style>
