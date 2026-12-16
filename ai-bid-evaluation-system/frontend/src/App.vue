<template>
  <!-- Standalone attachment preview: no top nav / workbench chrome -->
  <router-view v-if="isStandalonePreview" :key="viewKey" />

  <el-container v-else class="app-shell">
    <el-header class="app-header">
      <div class="brand" @click="goHome">AI辅助评标系统</div>
      <el-menu
        :key="activeMenu"
        mode="horizontal"
        :ellipsis="false"
        :default-active="activeMenu"
        class="nav-menu"
        @select="onNavSelect"
      >
        <el-menu-item index="home">首页</el-menu-item>
        <el-menu-item index="project-management">项目管理</el-menu-item>
        <el-menu-item index="project-workbench">评标项目</el-menu-item>
      </el-menu>
    </el-header>

    <el-main class="app-main" :class="{ 'app-main--full': isProjectWorkbench }">
      <router-view :key="viewKey" />
    </el-main>
  </el-container>
</template>

<script setup>
import { ElMessage } from 'element-plus'
import { computed } from 'vue'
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
.app-shell {
  min-height: 100vh;
  background: #f5f7fb;
}

.app-header {
  display: flex;
  align-items: center;
  gap: 32px;
  background: #ffffff;
  border-bottom: 1px solid #e5e7eb;
}

.brand {
  font-size: 20px;
  font-weight: 700;
  color: #1f2937;
  cursor: pointer;
  white-space: nowrap;
}

.nav-menu {
  flex: 1;
  border-bottom: none;
}

.app-main {
  max-width: 1180px;
  width: 100%;
  margin: 0 auto;
  padding: 28px;
}

.app-main.app-main--full {
  max-width: none;
  width: 100%;
  margin: 0;
  padding: 0;
}
</style>
