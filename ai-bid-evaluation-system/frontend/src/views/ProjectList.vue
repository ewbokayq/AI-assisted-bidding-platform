<template>
  <section>
    <div class="page-header">
      <div>
        <h2>项目管理</h2>
        <p>查看、创建和管理评标项目；进入项目后可在「评标项目」工作台中开展评标。</p>
      </div>
      <el-button type="primary" @click="dialogVisible = true">新增项目</el-button>
    </div>

    <div class="search-bar">
      <el-input
        v-model="keyword"
        placeholder="请输入项目名称、招标单位或备注搜索"
        clearable
        class="search-input"
        @keyup.enter="handleSearch"
        @clear="handleReset"
      />
      <el-button type="primary" @click="handleSearch">搜索</el-button>
      <el-button @click="handleReset">重置</el-button>
    </div>

    <el-card shadow="never">
      <el-table v-loading="loading" :data="projects" empty-text="暂无项目">
        <el-table-column prop="project_name" label="项目名称" min-width="220" />
        <el-table-column prop="tender_unit" label="招标单位" min-width="180" />
        <el-table-column prop="remark" label="备注" min-width="220" show-overflow-tooltip />
        <el-table-column prop="create_time" label="创建时间" width="190" />
        <el-table-column label="操作" width="180" fixed="right">
          <template #default="{ row }">
            <el-button type="primary" link @click="goDetail(row.id)">进入</el-button>
            <el-button type="danger" link :disabled="deletingId === row.id" @click="confirmDelete(row)">
              {{ deletingId === row.id ? '删除中…' : '删除' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="dialogVisible" title="新增评标项目" width="520px">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="92px">
        <el-form-item label="项目名称" prop="project_name">
          <el-input v-model="form.project_name" placeholder="请输入项目名称" />
        </el-form-item>
        <el-form-item label="招标单位" prop="tender_unit">
          <el-input v-model="form.tender_unit" placeholder="请输入招标单位" />
        </el-form-item>
        <el-form-item label="备注" prop="remark">
          <el-input v-model="form.remark" type="textarea" :rows="3" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitProject">保存</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { ElMessage, ElMessageBox } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  cleanupOrphanedProjectFiles,
  createProject,
  deleteProject,
  getProjectDeletePreview,
  getProjects
} from '../api/projects'
import { formatApiErrorMessage } from '../api/request'
import {
  buildProjectWorkbenchLocation,
  clearLastProjectId,
  readLastProjectId,
  rememberLastProjectId
} from '../utils/workbenchNavigation'

const router = useRouter()
const loading = ref(false)
const submitting = ref(false)
const deletingId = ref(null)
const dialogVisible = ref(false)
const formRef = ref()
const projects = ref([])
const keyword = ref('')
const activeKeyword = ref('')

const form = reactive({
  project_name: '',
  tender_unit: '',
  remark: ''
})

const rules = {
  project_name: [{ required: true, message: '请输入项目名称', trigger: 'blur' }],
  tender_unit: [{ required: true, message: '请输入招标单位', trigger: 'blur' }]
}

const fetchProjects = async () => {
  loading.value = true
  try {
    const params = {}
    if (activeKeyword.value) {
      params.keyword = activeKeyword.value
    }
    const result = await getProjects(params)
    projects.value = result.data || []
  } finally {
    loading.value = false
  }
}

const handleSearch = () => {
  activeKeyword.value = keyword.value.trim()
  fetchProjects()
}

const handleReset = () => {
  keyword.value = ''
  activeKeyword.value = ''
  fetchProjects()
}

const resetForm = () => {
  form.project_name = ''
  form.tender_unit = ''
  form.remark = ''
  formRef.value?.clearValidate()
}

const submitProject = async () => {
  await formRef.value.validate()
  submitting.value = true
  try {
    await createProject({ ...form })
    ElMessage.success('项目创建成功')
    dialogVisible.value = false
    resetForm()
    fetchProjects()
  } finally {
    submitting.value = false
  }
}

const goDetail = (id) => {
  rememberLastProjectId(id)
  router.push(buildProjectWorkbenchLocation(id, 'info'))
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
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}

.page-header h2 {
  margin: 0 0 8px;
  color: #111827;
}

.page-header p {
  margin: 0;
  color: #6b7280;
}

.search-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.search-input {
  max-width: 420px;
}
</style>
