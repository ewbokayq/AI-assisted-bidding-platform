<template>
  <div class="setup">
    <header class="bar">
      <h2>对标文件</h2>
      <small>仅用于当前对标项目，支持 Word、PDF、Excel，每组可选多份。</small>
    </header>
    <el-alert v-if="fileError" type="error" :title="fileError" :closable="false" show-icon>
      <el-button link type="primary" :disabled="busy" @click="loadFiles">刷新文件</el-button>
    </el-alert>
    <div class="groups">
      <section v-for="(label, role, index) in roles" :key="role" class="project-panel role">
        <div class="bar">
          <h3><span class="number">0{{ index + 1 }}</span>{{ label }}</h3>
          <small>已选 {{ draft[role].length }} / {{ options(role).length }}</small>
        </div>
        <p>{{ hints[role] }}</p>
        <button class="upload" :disabled="busy" @click="inputs[role].click()">
          <el-icon :size="18"><Upload /></el-icon>
          {{ uploading === role ? '上传中…' : '上传' + label }}
        </button>
        <input hidden multiple type="file" :ref="el => inputs[role] = el" :accept="TENDER_UPLOAD_ACCEPT"
               :aria-label="'上传' + label" @change="upload(role, $event.target)" />
        <div class="files" v-if="options(role).length">
          <div class="file" v-for="f in options(role)" :key="f.id">
            <input type="checkbox" :value="f.id" v-model="draft[role]" :disabled="busy"
                   :aria-label="'选择' + f.original_filename + ' #' + f.id" />
            <a :href="buildFilePreviewPath({ id: f.id, project_id: projectId })"
               :title="f.original_filename" target="_blank" rel="noopener">{{ f.original_filename }}</a>
            <small>#{{ f.id }}</small>
            <el-button link :icon="Delete" :aria-label="'删除' + f.original_filename" title="删除"
                       :disabled="busy" @click="remove(role, f)" />
          </div>
        </div>
      </section>
    </div>

    <section class="project-panel">
      <div class="project-toolbar">
        <h2>内网模型</h2>
        <div>
          <el-button type="primary" link :disabled="locked" @click="loadModels('recheck')">重新检测</el-button>
          <el-button link :disabled="locked" @click="loadModels('reset')">恢复默认</el-button>
        </div>
      </div>
      <div class="model-list" v-loading="checking">
        <div v-for="group in categories" :key="group.key" class="model">
          <div class="bar">
            <h4>{{ modelLabels[group.key] || group.label }}</h4>
            <small :class="{ good: health(group) === 'healthy' }">{{ healthLabel(health(group)) }}</small>
          </div>
          <el-select :model-value="selection.selected[group.key]" :disabled="locked" :aria-label="group.label"
                     placeholder="暂无可用模型" @change="id => choose(group.key, id)">
            <el-option v-for="model in group.models" :key="model.id" :value="model.id"
                       :label="normalizeModelDisplayName(model.display_name)" :disabled="model.health_status !== 'healthy'">
              {{ normalizeModelDisplayName(model.display_name) }} · {{ healthLabel(model.health_status) }}
            </el-option>
          </el-select>
        </div>
      </div>
      <el-alert v-if="modelError || (!checking && !selection.selected.llm)"
                :title="modelError || '暂无可用的大语言模型，请重新检测或检查内网服务。'"
                type="warning" :closable="false" show-icon />
      <footer class="bar">
        <small aria-live="polite">{{ missing.length ? '还需选择' + missing.join('、') : '将以同一套招标规则核对双方原文，生成差距分析和改进建议。' }}</small>
        <el-button type="primary" size="large" :disabled="!ready" :loading="starting" @click="start">开始 AI 对标</el-button>
      </footer>
    </section>
    <el-alert v-if="startError" type="error" :title="startError" :closable="false" show-icon />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Upload } from '@element-plus/icons-vue'
import request from '../../api/request'
import { deleteFile, getProjectFiles, uploadProjectFile } from '../../api/files'
import { getModelCatalog, previewModelSelection, recheckModelHealth } from '../../api/models'
import { normalizeModelDisplayName } from '../../utils/modelDisplay'
import { TENDER_UPLOAD_ACCEPT, validateUploadFile } from '../../utils/fileUploadPolicy'
import { buildFilePreviewPath } from '../../utils/filePreviewWindow'

const props = defineProps({
  projectId: { type: Number, required: true },
  roles: { type: Object, required: true },
  reuse: Object
})
const emit = defineEmits(['started'])
const projectType = 'comparison'
const hints = { tender: '提取评分项、分值和证明要求', ours: '上传我方的投标文件和证明附件', winner: '上传中标方的投标文件和证明附件' }
const inputs = {}
const files = ref([])
const draft = reactive({ tender: [], ours: [], winner: [] })
const busy = ref(false)
const uploading = ref('')
const fileError = ref('')
const starting = ref(false)
const startError = ref('')
const options = role => files.value.filter(f => f.comparison_role === role)
const missing = computed(() => Object.keys(draft).filter(role => !draft[role].length).map(role => props.roles[role]))
const locked = computed(() => starting.value || checking.value)
const ready = computed(() => !busy.value && !locked.value && !fileError.value && !modelError.value &&
  !missing.value.length && !!selection.value.selected.llm)

async function loadFiles() {
  if (busy.value) return
  busy.value = true
  try {
    files.value = (await getProjectFiles(props.projectId, { projectType })).data
    for (const role in draft) {
      const group = options(role)
      draft[role] = draft[role].filter(id => group.some(f => f.id === id))
    }
    fileError.value = ''
  } catch {
    fileError.value = '对标文件加载失败，请刷新文件。'
  } finally {
    busy.value = false
  }
}

function restore() {
  for (const role in draft) {
    draft[role] = options(role).filter(f => props.reuse[role].some(old => old.id === f.id)).map(f => f.id)
  }
}
watch(() => props.reuse, restore)

async function upload(role, input) {
  const batch = Array.from(input.files)
  input.value = ''
  if (busy.value) return
  const fileType = role === 'tender' ? 'tender' : 'bid'
  busy.value = true
  uploading.value = role
  try {
    for (const file of batch) {
      const reason = validateUploadFile('tender', file.name)
      if (reason) { ElMessage.warning('请上传 Word、Excel 或 PDF 文件'); continue }
      const { data } = await uploadProjectFile({
        projectId: props.projectId, fileType, file, projectType, comparisonRole: role
      })
      files.value.unshift(data)
      if (data.comparison_role === role) draft[role].push(data.id)
    }
  } catch {
    fileError.value = '上传未全部完成，请检查已选文件后补传。'
  } finally {
    uploading.value = ''
    busy.value = false
  }
}

async function remove(role, file) {
  if (busy.value) return
  const confirmed = await ElMessageBox.confirm(
    '确定从本项目删除「' + file.original_filename + '」吗？删除后无法恢复。',
    '删除对标文件', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
  ).catch(() => false)
  if (!confirmed) return
  busy.value = true
  try {
    await deleteFile(file.id, { projectId: props.projectId, projectType })
    files.value = files.value.filter(f => f.id !== file.id)
    draft[role] = draft[role].filter(id => id !== file.id)
    ElMessage.success('已删除对标文件')
  } catch {
    // The shared HTTP client displays the server's reason, including history protection.
  } finally {
    busy.value = false
  }
}

const modelLabels = { llm: '大语言模型', document_parse: '文档解析', embedding: '向量检索', reranker: '证据精排' }
const healthLabel = state => ({ healthy: '正常', unhealthy: '异常', checking: '检测中', none: '不可用' }[state] || '未验证')
const categories = ref([])
const selection = ref({ selected: {}, manual_overrides: {} })
const checking = ref(false)
const modelError = ref('')
const health = group => group.models.find(m => m.id === selection.value.selected[group.key])?.health_status || 'none'

function choose(key, id) {
  loadModels('choose', { ...selection.value.manual_overrides, [key]: id })
}

async function loadModels(action, overrides = selection.value.manual_overrides) {
  if (locked.value) return
  checking.value = true
  try {
    if (action === 'recheck') await recheckModelHealth()
    const { data } = action === 'load'
      ? await getModelCatalog({ silent: true })
      : await previewModelSelection(action === 'reset' ? { reset_to_default: true } : { manual_overrides: overrides })
    categories.value = data.categories
    const { selected, sources, manual_overrides } = data.selection
    selection.value = { selected, sources, manual_overrides }
    modelError.value = ''
  } catch {
    modelError.value = '模型信息更新失败，请重新检测。'
  } finally {
    checking.value = false
  }
}

async function start() {
  if (!ready.value) return
  busy.value = starting.value = true
  startError.value = ''
  try {
    const { data } = await request.post('/api/projects/' + props.projectId + '/comparisons',
      { ...draft, model_selection: selection.value }, { silent: true })
    emit('started', data.id)
  } catch (err) {
    const data = err.response?.data
    startError.value = data?.message || (typeof data?.detail === 'string' && data.detail) || '启动结果未知，请先查看对标结果。'
  } finally {
    busy.value = starting.value = false
  }
}

onMounted(async () => {
  loadModels('load')
  await loadFiles()
  if (props.reuse) restore()
})
</script>

<style scoped>
.setup { display: grid; grid-template-columns: minmax(0, 1fr); gap: 18px; font-size: 14px; color: var(--wb-text); }
.bar { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
h2, h3, h4 { margin: 0; }
h2 { font-size: 17px; }
h3 { font-size: 16px; }
h4 { font-size: 14px; }
small, p { color: var(--wb-muted); line-height: 1.65; font-size: 13px; }
.groups, .model-list { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.role { padding: 20px; }
.number { font-size: 13px; color: var(--wb-primary); margin-right: 9px; }
.role p { margin: 8px 0 16px; }
.upload { display: flex; align-items: center; justify-content: center; gap: 8px; width: 100%; height: 76px; font-size: 14px;
  font-weight: 500; background: #f7faff; color: var(--wb-primary); border: 1px dashed #a8c2e8; border-radius: 8px; cursor: pointer; }
.upload:not(:disabled):hover { border-color: var(--wb-primary); background: var(--wb-primary-soft); }
.upload:disabled { cursor: default; opacity: .7; }
.files { margin-top: 14px; max-height: 228px; overflow-y: auto; }
.file { display: grid; align-items: center; grid-template-columns: auto minmax(0, 1fr) auto auto; gap: 8px; min-height: 38px; }
.file input { width: 16px; height: 16px; margin: 0; accent-color: var(--wb-primary); cursor: pointer; }
.file a { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--wb-primary); text-decoration: none; }
.file a:hover { text-decoration: underline; }
.file .el-button:not(:disabled):hover { color: var(--el-color-danger); }
.model-list { grid-template-columns: repeat(auto-fit, minmax(min(100%, 212px), 1fr)); padding: 0 20px 22px; min-height: 48px; }
.model .bar { margin-bottom: 9px; }
.good { color: #087f78; }
.good::before { content: ''; display: inline-block; width: 6px; height: 6px; background: currentColor; border-radius: 50%; margin: 0 6px 2px; }
footer { padding: 16px 20px; border-top: 1px solid var(--wb-border); }
@media (max-width: 880px) {
  .groups { grid-template-columns: minmax(0, 1fr); }
  .role { padding: 16px; }
  .upload { height: 52px; }
}
</style>
