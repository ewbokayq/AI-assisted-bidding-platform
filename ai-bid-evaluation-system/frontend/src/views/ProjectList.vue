<template>
  <section>
    <header class="list-heading">
      <h1>项目管理</h1>
      <el-button type="primary" :icon="Plus" @click="creating = true">新建{{ isComparison ? '对标' : '评标' }}项目</el-button>
    </header>

    <div class="project-types" role="group" aria-label="项目类型">
      <button v-for="item in types" :key="item.type" type="button" :class="item.type"
        :aria-pressed="projectType === item.type" :aria-label="item.title"
        @click="router.push({ name: 'projects', query: { type: item.type } })">
        <el-icon :size="22"><component :is="item.icon" /></el-icon>
        <span><strong>{{ item.title }}</strong>{{ item.description }}</span>
        <el-icon v-if="projectType === item.type" class="selected" :size="20"><CircleCheckFilled /></el-icon>
      </button>
    </div>

    <section class="project-panel">
      <header class="project-toolbar">
        <h2>{{ activeKeyword ? '搜索结果' : isComparison ? '对标项目' : '评标项目' }}<small v-if="!loading && !failed">{{ projects.length }}</small></h2>
        <form role="search" @submit.prevent="handleSearch">
          <el-input v-model="keyword" :prefix-icon="Search" aria-label="搜索项目" placeholder="项目名称、招标单位或备注" clearable @clear="handleReset" />
          <el-button type="primary" native-type="submit">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </form>
      </header>
      <ProjectTable :projects="projects" :loading="loading" :empty-text="emptyText">
        <template #empty>
          <el-button v-if="failed" @click="fetchProjects">重新加载</el-button>
          <el-button v-else-if="activeKeyword" @click="handleReset">显示全部项目</el-button>
        </template>
        <template #actions="{ project }">
          <el-button type="danger" link :disabled="!!deletingId" @click="confirmDelete(project)">
            {{ deletingId === project.id ? '删除中…' : '删除' }}
          </el-button>
        </template>
      </ProjectTable>
    </section>
    <ProjectCreateDialog :key="projectType" v-model="creating" :project-type="projectType" @created="openCreatedProject" />
  </section>
</template>

<script setup>
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheckFilled, Finished, Plus, Search, Switch } from '@element-plus/icons-vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ProjectCreateDialog from '../components/ProjectCreateDialog.vue'
import ProjectTable from '../components/ProjectTable.vue'
import {
  cleanupOrphanedProjectFiles,
  deleteProject,
  getProjectDeletePreview,
  getProjects
} from '../api/projects'
import { formatApiErrorMessage } from '../api/request'
import { clearLastProjectId, readLastProjectId, newProjectLocation } from '../utils/workbenchNavigation'

const route = useRoute()
const router = useRouter()
const types = [
  { type: 'evaluation', title: 'AI 评标', icon: Finished, description: '按招标规则评审投标文件，生成评分和报告' },
  { type: 'comparison', title: 'AI 对标', icon: Switch, description: '对照我方与中标方的标书，分析差距和改进方向' }
]
const isComparison = computed(() => route.query.type === 'comparison')
const projectType = computed(() => isComparison.value ? 'comparison' : 'evaluation')
const loading = ref(true)
const deletingId = ref(null)
const creating = ref(false)
const projects = ref([])
const keyword = ref('')
const activeKeyword = ref('')
const failed = ref(false)
const emptyText = computed(() => failed.value ? '暂时无法加载项目' : activeKeyword.value ? '没有找到匹配项目' : '暂无项目')

let searchId = 0
const fetchProjects = async () => {
  const current = ++searchId
  loading.value = true
  failed.value = false
  try {
    const result = await getProjects({ project_type: projectType.value, keyword: activeKeyword.value || undefined })
    if (current === searchId) projects.value = result.data || []
  } catch {
    if (current === searchId) {
      failed.value = true
      projects.value = []
    }
  } finally {
    if (current === searchId) loading.value = false
  }
}

const handleSearch = () => {
  activeKeyword.value = keyword.value.trim()
  fetchProjects()
}

const handleReset = () => {
  keyword.value = ''
  handleSearch()
}

function openCreatedProject(id) {
  if (!id) return handleReset()
  router.push(newProjectLocation(id, projectType.value))
}

const buildDeleteConfirmMessage = (row, preview) => {
  const lines = [
    `确定删除项目「${row.project_name}」吗？`,
    '',
    row.project_type === 'comparison'
      ? '将永久删除招标文件、双方标书、对标任务、历史结果和报告。此操作不可撤销。'
      : '将永久删除招投标文件、评标任务、历史记录、人工评分、补强建议和报告。此操作不可撤销。'
  ]
  if (row.has_comparison_history && row.project_type !== 'comparison') {
    lines.push('该项目的旧对标记录也会一并删除。')
  }
  if (preview?.has_active_evaluation) {
    lines.push(
      '',
      `该项目仍有正在执行或等待中的任务（任务 ${preview.active_task_count || 0} 个，历史执行 ${preview.active_history_run_count || 0} 个）。确认删除将先停止这些任务，再删除项目及其相关数据。`
    )
  } else if ((preview?.failed_task_count || 0) > 0 || (preview?.failed_history_run_count || 0) > 0) {
    lines.push(
      '',
      '该项目存在失败或异常的执行记录，删除不要求重置流程状态，将直接清理全部项目数据。'
    )
  }
  return lines.join('\n')
}

const confirmDelete = async (row) => {
  let preview = null
  try {
    const result = await getProjectDeletePreview(row.id)
    preview = result.data || null
  } catch {
    preview = null
  }

  try {
    await ElMessageBox.confirm(buildDeleteConfirmMessage(row, preview), '删除项目', {
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
      dangerouslyUseHTMLString: false
    })
  } catch {
    return
  }

  deletingId.value = row.id
  loading.value = true
  try {
    const result = await deleteProject(row.id)
    const data = result.data || {}
    if (data.phase === 'completed_with_file_warnings' || (data.file_cleanup_errors || []).length) {
      ElMessage.warning(data.message || '项目已删除，但部分文件清理未完成，正在重试…')
      try {
        await cleanupOrphanedProjectFiles(row.id)
        ElMessage.success('项目已删除，残留文件已清理')
      } catch {
        ElMessage.warning('项目数据库记录已删除；部分磁盘文件可稍后再次清理')
      }
    } else {
      ElMessage.success(result.message || '项目已删除')
    }
    if (String(readLastProjectId() || '') === String(row.id)) {
      clearLastProjectId()
    }
    await fetchProjects()
  } catch (error) {
    const status = error?.response?.status
    const message =
      error?.response?.data?.message ||
      formatApiErrorMessage(error) ||
      error?.message ||
      '项目删除失败'
    if (status === 409) {
      ElMessage.warning(message)
    } else {
      ElMessage.error(message)
    }
  } finally {
    deletingId.value = null
    loading.value = false
  }
}

watch(projectType, () => {
  creating.value = false
  projects.value = []
  handleReset()
}, { immediate: true })
</script>

<style scoped>
.list-heading { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.list-heading h1 { font-size: 24px; margin: 0; }
.project-types { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-bottom: 20px; }
.project-types button {
  --accent: var(--wb-primary);
  --accent-bg: var(--wb-primary-soft);
  display: flex;
  align-items: center;
  gap: 14px;
  text-align: left;
  cursor: pointer;
  padding: 18px 20px;
  color: var(--wb-muted);
  border: 1px solid var(--wb-border);
  border-radius: var(--wb-radius);
  background: var(--wb-card);
  font-size: 13px;
  line-height: 1.6;
}
.project-types .comparison { --accent: #08766f; --accent-bg: #e5f7f1; }
.project-types strong { display: block; color: var(--wb-text); font-size: 17px; margin-bottom: 2px; }
.project-types button:hover, .project-types [aria-pressed="true"] { border-color: var(--accent); }
.project-types [aria-pressed="true"] { box-shadow: inset 0 0 0 1px var(--accent); }
.project-types .el-icon { flex: none; padding: 12px; background: var(--accent-bg); color: var(--accent); border-radius: 10px; }
.project-types .selected { background: transparent; margin-left: auto; padding: 0; }
small { padding: 2px 8px; margin-left: 10px; color: var(--wb-primary); background: var(--wb-primary-soft); border-radius: 12px; font-size: 13px; }
form { width: min(460px, 100%); display: flex; gap: 8px; }
form .el-button { margin: 0; }
@media (max-width: 700px) {
  .project-types { gap: 10px; margin-bottom: 14px; }
  .project-types button { padding: 12px; gap: 8px; justify-content: center; font-size: 0; }
  .project-types strong { margin: 0; font-size: 15px; }
  .project-types .el-icon { padding: 5px; }
  .project-types .selected { display: none; }
  form { width: 100%; flex-wrap: wrap; }
  form .el-input { flex: 1 1 150px; }
}
</style>
