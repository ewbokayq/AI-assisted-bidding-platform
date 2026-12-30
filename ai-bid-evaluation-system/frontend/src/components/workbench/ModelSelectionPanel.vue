<template>
  <section class="project-panel model-selection-card" v-loading="loading">
    <header class="project-toolbar">
      <h2><el-icon><Cpu /></el-icon>内网模型</h2>
      <div class="header-actions">
        <el-button link type="primary" :disabled="locked" :loading="rechecking" :icon="Refresh" @click="handleRecheck">重新检测</el-button>
        <el-button link :disabled="locked" @click="handleResetDefaults">恢复默认</el-button>
      </div>
    </header>
    <div v-if="categories.length" class="model-hint">可直接使用默认模型，也可按需切换。</div>
    <div class="categories">
      <div v-for="category in categories" :key="category.key">
        <div class="category-title">
          <strong>{{ labels[category.key] || category.label }}</strong>
          <small v-if="chosen[category.key]" :class="statusClass(chosen[category.key])"
                 :title="chosen[category.key].health_reason">
            {{ statusText(chosen[category.key]) }}
          </small>
          <small v-else>未选择</small>
        </div>
        <el-select :model-value="selected[category.key]" :disabled="locked"
                   :aria-label="labels[category.key] || category.label" placeholder="请选择可用模型"
                   @change="id => handleToggle(category.key, category.models.find(m => m.id === id))">
          <el-option v-for="model in category.models" :key="model.id" :value="model.id"
                     :label="normalizeModelDisplayName(model.display_name)" :disabled="!canSelect(model)"
                     :title="model.health_reason || model.display_name">
            {{ normalizeModelDisplayName(model.display_name) }} · {{ statusText(model) }}
          </el-option>
        </el-select>
      </div>
    </div>
    <p v-if="errorMessage || (!loading && llmUnavailable)" role="alert">
      {{ errorMessage || '大语言模型暂不可用，请重新检测或选择其他可用模型。' }}
    </p>
  </section>
</template>

<script setup>
import { computed, inject, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Cpu, Refresh } from '@element-plus/icons-vue'

import { getModelCatalog, previewModelSelection, recheckModelHealth } from '../../api/models'
import { normalizeModelDisplayName } from '../../utils/modelDisplay'

const wb = inject('wb', null)

const loading = ref(false)
const rechecking = ref(false)
const errorMessage = ref('')
const categories = ref([])
const selected = ref({})
const sources = ref({})
const manualOverrides = ref({})
const healthPollTimer = ref(null)

const labels = { llm: '大语言模型', document_parse: '文档解析', embedding: '向量检索', reranker: '证据精排' }
const updating = ref(false)
const locked = computed(() => loading.value || rechecking.value || updating.value || wb.evaluationStarting)
const chosen = computed(() => Object.fromEntries(categories.value.map(group => [
  group.key, group.models.find(model => model.id === selected.value[group.key])
])))
const llmUnavailable = computed(() => chosen.value.llm?.health_status !== 'healthy')
watch(locked, busy => { wb.evaluationModelCatalog.updating = busy }, { flush: 'sync' })

function canSelect(model) {
  return model.health_status === 'healthy'
}

function statusText(model) {
  const map = {
    healthy: '正常',
    unhealthy: '接口异常',
    checking: '检测中',
    unverified: '未验证',
    unknown: '未验证'
  }
  return map[model.health_status] || model.health_status || '未验证'
}

function statusClass(model) {
  if (model.health_status === 'healthy') return 'status-ok'
  if (model.health_status === 'unhealthy') return 'status-bad'
  return 'status-pending'
}

let catalogVersion = 0
function applyCatalog(payload) {
  catalogVersion++
  categories.value = payload?.categories || []
  const selection = payload?.selection || {}
  selected.value = { ...(selection.selected || {}) }
  sources.value = { ...(selection.sources || {}) }
  manualOverrides.value = { ...(selection.manual_overrides || {}) }
  syncToWorkbench()
}

function syncToWorkbench() {
  if (!wb) return
  wb.evaluationModelSelection = {
    selected: { ...selected.value },
    sources: { ...sources.value },
    manual_overrides: { ...manualOverrides.value }
  }
  wb.evaluationModelCatalog = {
    categories: categories.value,
    updating: locked.value,
    llmUnavailable: llmUnavailable.value
  }
}

async function loadCatalog({ silent = true, preserveManual = true } = {}) {
  if (locked.value) return
  const version = ++catalogVersion
  loading.value = !silent
  try {
    let result
    if (preserveManual && Object.keys(manualOverrides.value || {}).length) {
      result = await previewModelSelection({
        selected: selected.value,
        sources: sources.value,
        manual_overrides: manualOverrides.value
      })
    } else {
      result = await getModelCatalog({ silent })
    }
    if (version !== catalogVersion || (silent && locked.value)) return
    applyCatalog(result.data)
    errorMessage.value = ''
  } catch (error) {
    if (version !== catalogVersion) return
    errorMessage.value = '模型列表加载失败，可点击重新检测'
    if (!silent) {
      ElMessage.warning(errorMessage.value)
    }
  } finally {
    loading.value = false
  }
}

async function handleToggle(key, model) {
  if (locked.value || !model || !canSelect(model) || selected.value[key] === model.id) return
  updating.value = true
  try {
    const result = await previewModelSelection({
      manual_overrides: { ...manualOverrides.value, [key]: model.id }
    })
    applyCatalog(result.data)
    errorMessage.value = ''
  } catch {
    ElMessage.warning('模型切换失败，已保留原选择')
  } finally {
    updating.value = false
  }
}

async function handleResetDefaults() {
  if (locked.value) return
  updating.value = true
  try {
    const result = await previewModelSelection({ reset_to_default: true })
    applyCatalog(result.data)
    errorMessage.value = ''
    ElMessage.success('已恢复默认模型选择')
  } catch {
    ElMessage.warning('恢复默认模型失败，已保留原选择')
  } finally {
    updating.value = false
  }
}

async function handleRecheck() {
  rechecking.value = true
  try {
    const result = await recheckModelHealth()
    // Keep manual overrides after recheck.
    const result2 = await previewModelSelection({
      selected: selected.value,
      sources: sources.value,
      manual_overrides: manualOverrides.value
    })
    applyCatalog(result2.data || result.data)
    errorMessage.value = ''
    ElMessage.success('健康检测已完成')
  } catch (error) {
    errorMessage.value = '重新检测失败'
    ElMessage.warning(errorMessage.value)
  } finally {
    rechecking.value = false
  }
}

function startHealthPolling() {
  if (healthPollTimer.value) return
  healthPollTimer.value = window.setInterval(() => {
    loadCatalog({ silent: true })
  }, 60000)
}

function stopHealthPolling() {
  if (!healthPollTimer.value) return
  window.clearInterval(healthPollTimer.value)
  healthPollTimer.value = null
}

function applyExternalSelection(selection, { source = 'history' } = {}) {
  const effective = {
    ...((selection && (selection.effective || selection.selected)) || {})
  }
  if (!Object.keys(effective).length) return
  if (!loading.value) catalogVersion++
  selected.value = { ...effective }
  const nextSources = { ...(selection?.sources || {}) }
  const nextOverrides = { ...(selection?.manual_overrides || {}) }
  for (const key of Object.keys(effective)) {
    nextSources[key] = source
    // Keep sticky so health polling / catalog refresh does not wipe history draft.
    nextOverrides[key] = effective[key]
  }
  sources.value = nextSources
  manualOverrides.value = nextOverrides
  syncToWorkbench()
}

watch(
  () => wb?.evaluationTask?.model_selection,
  (bound) => {
    if (!bound?.selected || wb?.isEvaluationRunning) return
    if (wb?.isViewingHistory) return
    // Do not overwrite an explicit manual draft with a previously completed task's models.
    if (Object.keys(manualOverrides.value || {}).length) return
    if (wb?.evaluationTask?.config_mismatch || wb?.evaluationTask?.is_draft_pending) return
    selected.value = { ...bound.selected }
    sources.value = { ...(bound.sources || {}) }
    manualOverrides.value = { ...(bound.manual_overrides || {}) }
    syncToWorkbench()
  }
)

watch(
  () => wb?.historyModelApplyRequest,
  (request) => {
    if (!request?.selection || !request?.seq) return
    applyExternalSelection(request.selection, { source: request.source || 'history' })
  }
)

onMounted(async () => {
  await loadCatalog({ silent: false, preserveManual: false })
  if (wb?.historyModelApplyRequest?.selection) {
    applyExternalSelection(wb.historyModelApplyRequest.selection, {
      source: wb.historyModelApplyRequest.source || 'history'
    })
  }
  if (!disposed) startHealthPolling()
})

let disposed = false
onUnmounted(() => {
  disposed = true
  stopHealthPolling()
})

defineExpose({
  loadCatalog,
  applyExternalSelection,
  getSelection: () => ({
    selected: { ...selected.value },
    sources: { ...sources.value },
    manual_overrides: { ...manualOverrides.value }
  }),
  llmUnavailable
})
</script>

<style scoped>
.model-hint { margin: -7px 22px 17px; color: var(--wb-muted); font-size: 13px; }
.categories { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px 22px; padding: 2px 22px 22px; }
.category-title { display: flex; align-items: center; justify-content: space-between; margin-bottom: 9px; font-size: 14px; }
.category-title strong { font-weight: 500; }
small { color: var(--wb-muted); font-size: 12px; }
small::before { display: inline-block; vertical-align: 2px; width: 6px; height: 6px; margin-right: 6px; border-radius: 50%; content: ''; background: currentColor; }
.status-ok { color: #107964; }
.status-bad, p { color: #a73b33; }
p { margin: 0 22px 20px; font-size: 13px; }
.el-select :deep(.el-select__wrapper) { min-height: 38px; }
@media(max-width: 620px) {
  .model-hint { margin-inline: 16px; }
  .categories { grid-template-columns: minmax(0,1fr); padding: 0 16px 16px; }
}
</style>
