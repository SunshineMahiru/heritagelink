import { createRouter, createWebHistory } from "vue-router";

import { useAuthStore } from "../stores/auth";

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: "/login",
      name: "login",
      component: () => import("../views/login-view.vue"),
      meta: { public: true, title: "登录 / 注册" },
    },
    {
      path: "/",
      component: () => import("../components/app-layout.vue"),
      meta: { requiresAuth: true },
      children: [
        { path: "", redirect: { name: "works" } },
        {
          path: "works",
          name: "works",
          component: () => import("../views/works-list-view.vue"),
          meta: { requiresAuth: true, title: "作品管理", roles: ["inheritor", "admin"] },
        },
        {
          path: "works/upload",
          name: "work-upload",
          component: () => import("../views/work-upload-view.vue"),
          meta: { requiresAuth: true, title: "上传作品", roles: ["inheritor"] },
        },
        {
          path: "works/:workId(\\d+)/report",
          name: "analysis-report",
          component: () => import("../views/analysis-report-view.vue"),
          meta: { requiresAuth: true, title: "分析报告", roles: ["inheritor", "admin"] },
        },
        {
          path: "works/:workId(\\d+)/market",
          name: "market-match",
          component: () => import("../views/market-match-view.vue"),
          meta: { requiresAuth: true, title: "市场匹配与定价确认", roles: ["inheritor", "admin"] },
        },
        {
          path: "works/:workId(\\d+)/publish",
          name: "copy-publish",
          component: () => import("../views/copy-publish-view.vue"),
          meta: { requiresAuth: true, title: "文案确认与发布", roles: ["inheritor", "admin"] },
        },
        {
          path: "assistant",
          name: "ai-assistant",
          component: () => import("../views/ai-assistant-view.vue"),
          meta: { requiresAuth: true, title: "AI 助手", roles: ["inheritor", "buyer", "admin"] },
        },
        {
          path: "interests",
          name: "interests",
          component: () => import("../views/interests-view.vue"),
          meta: { requiresAuth: true, title: "对接意向", roles: ["inheritor", "buyer"] },
        },
        {
          path: "notifications",
          name: "notifications",
          component: () => import("../views/notifications-view.vue"),
          meta: { requiresAuth: true, title: "通知中心", roles: ["inheritor", "buyer", "admin"] },
        },
        {
          path: "profile",
          name: "profile",
          component: () => import("../views/profile-view.vue"),
          meta: { requiresAuth: true, title: "个人资料", roles: ["inheritor", "buyer", "admin"] },
        },
        {
          path: "buyer/works",
          name: "buyer-browse",
          component: () => import("../views/buyer-browse-view.vue"),
          meta: { requiresAuth: true, title: "作品浏览与搜索", roles: ["buyer"] },
        },
        {
          path: "buyer/works/:workId(\\d+)",
          name: "buyer-detail",
          component: () => import("../views/buyer-detail-view.vue"),
          meta: { requiresAuth: true, title: "作品详情与对接意向", roles: ["buyer"] },
        },
      ],
    },
    {
      path: "/:pathMatch(.*)*",
      name: "not-found",
      component: () => import("../views/not-found-view.vue"),
      meta: { title: "页面未找到" },
    },
  ],
});

router.beforeEach(async (to) => {
  const auth = useAuthStore();
  await auth.bootstrap();

  if (to.meta.requiresAuth && !auth.isAuthenticated) {
    return { name: "login", query: { redirect: to.fullPath } };
  }
  if (to.name === "login" && auth.isAuthenticated) {
    return { path: auth.homePath };
  }
  const roles = to.meta.roles;
  if (Array.isArray(roles) && auth.user && !roles.includes(auth.user.role)) {
    return { path: auth.homePath };
  }
  return true;
});

router.afterEach((to) => {
  const title = typeof to.meta.title === "string" ? to.meta.title : "";
  document.title = title ? `${title} — 遗脉 HeritageLink` : "遗脉 HeritageLink";
});

export default router;
