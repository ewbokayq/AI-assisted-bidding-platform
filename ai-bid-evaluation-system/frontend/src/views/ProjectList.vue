<template>
  <section>
    <header class="list-heading">
      <h1>项目管理</h1>
      <el-button type="primary" :icon="Plus" @click="creating = true">新建项目</el-button>
    </header>
    <section class="project-panel">
      <header class="project-toolbar">
        <h2>{{ activeKeyword ? '搜索结果' : '全部项目' }}<small v-if="!loading && !failed">{{ projects.length }}</small></h2>
        <form role="search" @submit.prevent="handleSearch">
          <el-input v-model="keyword" :prefix-icon="Search" placeholder="项目名称、招标单位或备注" clearable @clear="handleReset" />
          <el-button type="primary" native-type="submit">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </form>
      </header>
      <ProjectTable :projects="projects" :loading="loading" :empty-text="emptyText">
        <template #empty>
          <el-button v-if="failed" @click="fetchProjects">重新加载</el-button>
          <el-button v-else-if="activeKeyword" @click="handleReset">显示全部项目</el-button>
          <el-button v-else type="primary" @click="creating = true">新建项目</el-button>
        </template>
        <template #actions="{ project }">
          <el-button type="danger" link :disabled="deletingId === project.id" @click="confirmDelete(project)">
            {{ deletingId === project.id ? '删除中…' : '删除' }}
          </el-button>
        </template>
      </ProjectTable>
    </section>
    <ProjectCreateDialog v-model="creating" @created="handleReset" />
  </section>
</template>

<script setup>
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Search } from '@element-plus/icons-vue'
import { computed, onMounted, ref } from 'vue'
import ProjectCreateDialog from '../components/ProjectCreateDialog.vue'
import ProjectTable from '../components/ProjectTable.vue'
import {
  cleanupOrphanedProjectFiles,
  deleteProject,
  getProjectDeletePreview,
  getProjects
} from '../api/projects'
import { formatApiErrorMessage } from '../api/request'
import { clearLastProjectId, readLastProjectId } from '../utils/workbenchNavigation'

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
    const result = await getProjects({ keyword: activeKeyword.value || undefined })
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

const buildDeleteConfirmMessage = (row, preview) => {
  const lines = [
    `确定删除项目「${row.project_name}」吗？`,
    '',
    '删除后将同时清除该项目的招投标文件、解析与切片、评分规则、AI评标任务、历史记录、补强建议、人工评分、报告及其他相关数据。此操作不可撤销。'
  ]
  if (preview?.has_active_evaluation) {
    lines.push(
      '',
      `该项目仍有正在执行或等待中的评标任务（任务 ${preview.active_task_count || 0} 个，历史执行 ${preview.active_history_run_count || 0} 个）。确认删除将先停止这些任务，再删除项目及其相关数据。`
    )
  } else if ((preview?.failed_task_count || 0) > 0 || (preview?.failed_history_run_count || 0) > 0) {
    lines.push(
      '',
      '该项目存在失败或异常的评标记录，删除不要求重置流程状态，将直接清理全部项目数据。'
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

onMounted(fetchProjects)
</script>

<style scoped>
.list-heading { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.list-heading h1 { font-size: 24px; margin: 0; }
small { padding: 2px 8px; margin-left: 10px; color: var(--wb-primary); background: var(--wb-primary-soft); border-radius: 12px; font-size: 13px; }
form { width: min(460px, 100%); display: flex; gap: 8px; }
form .el-button { margin: 0; }
</style>
