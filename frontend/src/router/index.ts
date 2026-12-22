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
          meta: { requiresAuth: true, title: "作品管理" },
        },
        {
          path: "works/upload",
          name: "work-upload",
          component: () => import("../views/work-upload-view.vue"),
          meta: { requiresAuth: true, title: "上传作品" },
        },
        {
          path: "works/:workId(\\d+)/report",
          name: "analysis-report",
          component: () => import("../views/analysis-report-view.vue"),
          meta: { requiresAuth: true, title: "分析报告" },
        },
      ],
    },
    { path: "/:pathMatch(.*)*", redirect: "/" },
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
  return true;
});

router.afterEach((to) => {
  const title = typeof to.meta.title === "string" ? to.meta.title : "";
  document.title = title ? `${title} — 遗脉 HeritageLink` : "遗脉 HeritageLink";
});

export default router;
