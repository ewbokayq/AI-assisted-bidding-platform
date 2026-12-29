<template>
  <section class="workbench" :class="{ comparison: comparing }">
    <el-result v-if="error" icon="warning" :title="error">
      <template #extra>
        <el-button type="primary" @click="router.push({ name: 'projects' })">返回项目管理</el-button>
      </template>
    </el-result>
    <el-skeleton v-else-if="!project" animated :rows="6" />
    <template v-else>
      <header class="project-heading">
        <div class="title">
          <span>{{ comparing ? 'AI 对标' : 'AI 评标' }}</span>
          <h1>{{ project.project_name }}</h1>
        </div>
        <div class="details">
          <span>招标单位　{{ project.tender_unit }}</span>
          <span>创建于 {{ project.create_time?.replace('T', ' ').slice(0, 16) }}</span>
          <span v-if="project.remark">{{ project.remark }}</span>
        </div>
      </header>
      <nav v-if="!archive" class="sections" aria-label="项目功能">
        <router-link v-for="[key, name] in tabs" :key="key" :to="destination(key)"
                     :aria-current="tab === key ? 'page' : undefined">{{ name }}</router-link>
      </nav>
      <el-alert v-else class="archive" :closable="false" show-icon type="info"
                title="旧项目的对标结果仅供查阅和导出。如需再次对标，请在项目管理中新建对标项目。"/>
      <template v-if="tab === route.query.tab">
        <WorkbenchComparison v-if="comparing" :project="project" />
        <EvaluationWorkspace v-else :project-id="project.id" />
      </template>
    </template>
  </section>
</template>

<script setup>
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElSkeleton } from 'element-plus'
import { getProject } from '../api/projects'
import { buildProjectWorkbenchLocation, projectTab, readHistoryRunIdFromQuery } from '../utils/workbenchNavigation'
import '../styles/workbench.css'

const WorkbenchComparison = defineAsyncComponent(() => import('../components/workbench/WorkbenchComparison.vue'))
const EvaluationWorkspace = defineAsyncComponent(() => import('./EvaluationWorkspace.vue'))
const route = useRoute()
const router = useRouter()
const project = ref(null)
const error = ref('')
const tab = computed(() => project.value && projectTab(project.value, route.query.tab))
const comparing = computed(() => ['compare', 'comparison-results'].includes(tab.value))
const archive = computed(() => comparing.value && project.value.project_type !== 'comparison')
const tabs = computed(() => comparing.value
  ? [['compare', 'AI 对标'], ['comparison-results', '对标结果']]
  : [['info', '评标文件'], ['evaluation', 'AI 评标'], ['results', '评分结果'], ['report', '评标报告']])

function destination(key) {
  const runId = comparing.value ? null : readHistoryRunIdFromQuery(route.query)
  return buildProjectWorkbenchLocation(project.value.id, key, runId)
}

onMounted(async () => {
  try {
    project.value = (await getProject(route.params.id)).data
    if (!project.value) error.value = '项目不存在或无权访问'
  } catch (err) {
    error.value = err.response?.data?.message || '项目加载失败'
  }
})

// Correct stale links before mounting either workflow, including after browser back.
watch([tab, () => route.query.tab], ([key, requested]) => {
  if (!key || route.name !== 'project-detail' || Number(route.params.id) !== project.value.id) return
  if (key !== requested) router.replace(buildProjectWorkbenchLocation(project.value.id, key))
})
</script>

<style scoped>
.workbench { max-width: 1600px; margin: 0 auto; padding-top: 24px; }
.workbench.comparison { max-width: 1350px; --wb-primary: #08796f; --wb-primary-soft: #e5f6f3; --el-color-primary: var(--wb-primary); }
.project-heading { overflow-wrap: anywhere; }
.title, .details { display: flex; align-items: center; gap: 12px; }
.title span { flex: none; background: var(--wb-primary-soft); color: var(--wb-primary); font-size: 14px; font-weight: 600; border-radius: 6px; padding: 5px 10px; }
.title h1 { margin: 0; font-size: 22px; }
.details { margin-top: 9px; gap: 6px 24px; flex-wrap: wrap; color: var(--wb-muted); font-size: 13px; }
.sections { display: flex; gap: clamp(16px, 2.5vw, 40px); margin: 7px 0 20px; border-bottom: 1px solid var(--wb-border); }
.sections a { display: inline-flex; align-items: center; height: 50px; font-size: 15px; text-decoration: none; color: var(--wb-muted); border-bottom: 3px solid transparent; }
.sections a[aria-current], .sections a:hover { color: var(--wb-primary); }
.sections a[aria-current] { font-weight: 600; border-color: currentColor; }
.archive { margin: 18px 0; }
@media (max-width: 640px) {
  .title h1 { font-size: 18px; }
  .sections { justify-content: space-between; gap: 5px; }
  .sections a { font-size: 14px; }
  .workbench { padding-top: 16px; }
}
</style>
