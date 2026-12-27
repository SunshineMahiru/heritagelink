<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";

const route = useRoute();
const router = useRouter();

function goHome(): void {
  void router.push("/");
}

function goBack(): void {
  router.back();
}
</script>

<template>
  <div class="page-container not-found-page" data-testid="not-found-root">
    <section class="card not-found-card">
      <p class="not-found-eyebrow">404 · 页面未找到</p>
      <h1 class="not-found-title">页面不存在或链接已失效</h1>
      <p class="not-found-desc">您访问的地址可能已被移动、删除，或链接填写有误。</p>
      <p class="not-found-path">当前地址：{{ route.fullPath }}</p>
      <div class="not-found-actions">
        <button type="button" class="not-found-primary-btn" @click="goHome">返回工作台</button>
        <button type="button" class="not-found-secondary-btn" @click="goBack">返回上一页</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.not-found-page {
  display: flex;
  justify-content: center;
  padding-top: 72px;
}

.not-found-card {
  width: 100%;
  max-width: 560px;
  margin: 0 auto;
  padding: 40px 32px;
  text-align: center;
}

.not-found-eyebrow {
  margin: 0 0 10px;
  color: var(--hl-primary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.12em;
}

.not-found-title {
  margin: 0 0 12px;
  color: var(--hl-text);
  font-family: var(--font-serif);
  font-size: 26px;
  font-weight: 700;
  line-height: 1.35;
}

.not-found-desc {
  margin: 0 0 18px;
  color: var(--hl-text-secondary);
  font-size: 13.5px;
  line-height: 1.7;
}

.not-found-path {
  margin: 0 0 24px;
  padding: 10px 12px;
  color: var(--hl-muted-strong);
  background: var(--hl-paper-soft);
  border: 1px solid var(--hl-border);
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.not-found-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
}

.not-found-primary-btn,
.not-found-secondary-btn {
  height: 40px;
  padding: 0 18px;
  border-radius: 9px;
  outline: 2px solid transparent;
  outline-offset: 2px;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
}

.not-found-primary-btn {
  color: #fff;
  background: var(--hl-primary);
  border: 1px solid var(--hl-primary);
}

.not-found-primary-btn:hover {
  background: var(--hl-primary-hover);
  border-color: var(--hl-primary-hover);
}

.not-found-secondary-btn {
  color: var(--hl-text-secondary);
  background: var(--hl-card-bg);
  border: 1px solid var(--hl-border);
}

.not-found-secondary-btn:hover {
  color: var(--hl-text);
  background: var(--hl-bg);
  border-color: var(--hl-line-strong);
}

.not-found-primary-btn:focus-visible,
.not-found-secondary-btn:focus-visible {
  outline-color: var(--hl-primary);
}
</style>
