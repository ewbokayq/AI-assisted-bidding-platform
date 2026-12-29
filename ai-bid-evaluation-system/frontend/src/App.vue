<template>
  <!-- Standalone attachment preview: no top nav / workbench chrome -->
  <router-view v-if="isStandalonePreview" :key="viewKey" />

  <el-container v-else class="app-shell">
    <el-header class="app-header">
      <router-link class="brand" :to="{ name: 'home' }">
        <svg width="35" height="35" viewBox="0 0 36 36" fill="none" aria-hidden="true">
          <rect width="36" height="36" rx="9" fill="#255fc5"/>
          <path d="M20 27H10V9H25V15M14 14H20M14 18H17" stroke="white" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M18 23L22 27L29 19" stroke="#79efdd" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        AI 辅助评标系统
      </router-link>
      <el-menu
        :key="activeMenu"
        mode="horizontal"
        :ellipsis="false"
        :default-active="activeMenu"
        class="nav-menu"
        @select="onNavSelect"
      >
        <el-menu-item index="home"><el-icon><House /></el-icon>首页</el-menu-item>
        <el-menu-item index="project-management"><el-icon><Folder /></el-icon>项目管理</el-menu-item>
        <el-menu-item index="project-workbench"><el-icon><Monitor /></el-icon>项目工作台</el-menu-item>
      </el-menu>
      <span v-if="isProjectWorkbench" class="project-code">XM{{ String(route.params.id).padStart(7, '0') }}</span>
    </el-header>

    <el-main class="app-main" :class="{ 'app-main--full': isProjectWorkbench }">
      <router-view :key="viewKey" />
    </el-main>
  </el-container>
</template>

<script setup>
import { ElMessage } from 'element-plus'
import { Folder, House, Monitor } from '@element-plus/icons-vue'
import { computed } from 'vue'
import './styles/theme.css'
import { useRoute, useRouter } from 'vue-router'

import {
  buildProjectWorkbenchLocation,
  readLastProjectId,
  resolveNavActiveKey
} from './utils/workbenchNavigation'

const route = useRoute()
const router = useRouter()

const activeMenu = computed(() => resolveNavActiveKey(route))

const isStandalonePreview = computed(
  () => route.name === 'file-preview' || route.meta?.standalonePreview === true
)

const isProjectWorkbench = computed(
  () => route.name === 'project-detail' || route.name === 'file-upload'
)

/** Remount workbench only when project identity changes — not when tab query changes. */
const viewKey = computed(() => {
  if (route.name === 'project-detail' || route.name === 'file-upload') {
    return `${route.name}-${route.params.id}`
  }
  if (route.name === 'file-preview') {
    return `${route.name}-${route.params.fileId}`
  }
  return String(route.name || route.path)
})

const goHome = () => {
  router.push({ name: 'home' })
}

const goProjectManagement = () => {
  router.push({ name: 'projects' })
}

const goProjectWorkbench = () => {
  const fromRoute =
    route.name === 'project-detail' || route.name === 'file-upload'
      ? String(route.params.id || '').trim()
      : ''
  const projectId = fromRoute || readLastProjectId()
  if (!projectId) {
    ElMessage.warning('请先在「项目管理」中选择一个项目')
    router.push({ name: 'projects' })
    return
  }
  if (route.name === 'project-detail' && String(route.params.id) === String(projectId)) {
    return
  }
  const tab = route.name === 'project-detail' ? route.query.tab : 'info'
  router.push(buildProjectWorkbenchLocation(projectId, tab))
}

const onNavSelect = (index) => {
  if (index === 'home') {
    goHome()
    return
  }
  if (index === 'project-management') {
    goProjectManagement()
    return
  }
  if (index === 'project-workbench') {
    goProjectWorkbench()
  }
}
</script>

<style scoped>
.app-shell { min-height: 100vh; }
.app-header {
  display: flex;
  align-items: center;
  gap: clamp(24px, 5vw, 90px);
  padding: 0 clamp(16px, 3.5vw, 64px);
  background: white;
  border-bottom: 1px solid var(--wb-border);
  height: auto;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 11px;
  font-size: 19px;
  font-weight: 700;
  color: var(--wb-text);
  text-decoration: none;
  white-space: nowrap;
}
.nav-menu {
  flex: 1;
  border-bottom: none;
  --el-menu-horizontal-height: 64px;
  --el-menu-text-color: var(--wb-muted);
  --el-menu-hover-bg-color: #f6f9fd;
}
.nav-menu :deep(.el-menu-item) { font-size: 15px; padding: 0 18px; }
.nav-menu :deep(.el-menu-item.is-active) { font-weight: 600; }
.project-code { font-size: 13px; color: var(--wb-muted); letter-spacing: .05em; }
.app-main { width: min(100%, 1320px); margin: 0 auto; padding: clamp(14px, 2.4vw, 32px); }
.app-main.app-main--full { width: 100%; padding: 0; }
@media (max-width: 780px) {
  .app-header { flex-wrap: wrap; gap: 0; justify-content: space-between; padding: 12px 14px 0; }
  .brand { font-size: 17px; }
  .brand svg { width: 28px; height: 28px; }
  .nav-menu { order: 1; flex: 0 0 100%; margin-top: 6px; --el-menu-horizontal-height: 42px; }
  .nav-menu :deep(.el-menu-item) { padding: 0; font-size: 14px; flex: 1; }
  .nav-menu :deep(.el-icon) { display: none; }
}
</style>
