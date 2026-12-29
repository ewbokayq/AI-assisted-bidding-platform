<template>
  <el-card shadow="never" class="workbench-card model-selection-card" v-loading="loading">
    <template #header>
      <div class="model-selection-header">
        <span>评标模型选择</span>
        <div class="header-actions">
          <el-button link type="primary" :loading="rechecking" @click="handleRecheck">重新检测</el-button>
          <el-button link type="primary" @click="handleResetDefaults">恢复默认</el-button>
        </div>
      </div>
    </template>

    <el-alert
      v-if="errorMessage"
      :title="errorMessage"
      type="warning"
      show-icon
      :closable="false"
      class="model-alert"
    />
    <el-alert
      v-if="llmUnavailable"
      title="当前没有可用的大语言模型，无法执行需要 LLM 的评标任务。"
      type="error"
      show-icon
      :closable="false"
      class="model-alert"
    />

    <div class="categories">
      <div v-for="category in categories" :key="category.key" class="model-category">
        <div class="category-title">{{ category.label }}</div>
        <div class="model-list">
          <label
            v-for="model in category.models"
            :key="model.id"
            class="model-row"
            :class="{
              'is-selected': isSelected(category.key, model.id),
              'is-disabled': !canSelect(model),
              'is-unhealthy': isUnhealthy(model)
            }"
          >
            <input
              class="model-checkbox"
              type="checkbox"
              :checked="isSelected(category.key, model.id)"
              :disabled="!canSelect(model) || locked"
              @change.prevent="handleToggle(category.key, model)"
            />
            <span class="model-name" :class="{ 'text-danger': isUnhealthy(model) }">
              {{ normalizeModelDisplayName(model.display_name) }}
            </span>
            <span class="model-status" :class="statusClass(model)">
              {{ statusText(model) }}
              <template v-if="model.is_default_candidate && isSelected(category.key, model.id) && !manualOverrides[category.key]">
                ｜默认
              </template>
            </span>
            <span v-if="isUnhealthy(model) && model.health_reason" class="model-reason text-danger">
              {{ model.health_reason }}
            </span>
          </label>
        </div>
      </div>
    </div>
  </el-card>
</template>

<script setup>
import { computed, inject, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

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

// Running task keeps its own bound snapshot; page draft may still change for the next run.
const locked = computed(() => false)
const llmUnavailable = computed(() => {
  const llmCategory = categories.value.find((item) => item.key === 'llm')
  if (!llmCategory) return false
  const hasHealthy = (llmCategory.models || []).some((model) => model.health_status === 'healthy')
  return !hasHealthy || !selected.value.llm
})

function canSelect(model) {
  return model.health_status === 'healthy'
}

function isUnhealthy(model) {
  return model.health_status === 'unhealthy'
}

function isSelected(categoryKey, modelId) {
  return selected.value?.[categoryKey] === modelId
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

function applyCatalog(payload) {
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
    llmUnavailable: llmUnavailable.value
  }
}

async function loadCatalog({ silent = true, preserveManual = true } = {}) {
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
    applyCatalog(result.data)
    errorMessage.value = ''
  } catch (error) {
    errorMessage.value = '模型列表加载失败，可点击重新检测'
    if (!silent) {
      ElMessage.warning(errorMessage.value)
    }
  } finally {
    loading.value = false
  }
}

async function handleToggle(categoryKey, model) {
  if (locked.value) {
    ElMessage.warning('评标任务执行中，不能修改模型选择')
    return
  }
  if (!canSelect(model)) {
    ElMessage.warning(model.health_reason || '该模型当前不可选')
    return
  }
  if (isSelected(categoryKey, model.id)) {
    // Keep at least one selection when healthy alternatives exist.
    return
  }

  const nextSelected = { ...selected.value, [categoryKey]: model.id }
  const nextSources = { ...sources.value, [categoryKey]: 'manual' }
  const nextOverrides = { ...manualOverrides.value, [categoryKey]: model.id }

  try {
    const result = await previewModelSelection({
      selected: nextSelected,
      sources: nextSources,
      manual_overrides: nextOverrides
    })
    applyCatalog(result.data)
    // Ensure manual override sticks even if preview rebuilds auto elsewhere.
    selected.value = { ...selected.value, [categoryKey]: model.id }
    sources.value = { ...sources.value, [categoryKey]: 'manual' }
    manualOverrides.value = { ...manualOverrides.value, [categoryKey]: model.id }
    syncToWorkbench()
  } catch (error) {
    selected.value = nextSelected
    sources.value = nextSources
    manualOverrides.value = nextOverrides
    syncToWorkbench()
  }
}

async function handleResetDefaults() {
  if (locked.value) {
    ElMessage.warning('评标任务执行中，不能修改模型选择')
    return
  }
  try {
    const result = await previewModelSelection({ reset_to_default: true })
    applyCatalog(result.data)
    ElMessage.success('已恢复默认模型选择')
  } catch (error) {
    await loadCatalog({ silent: false })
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
  startHealthPolling()
})

onUnmounted(() => {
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
.model-selection-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.model-alert {
  margin-bottom: 12px;
}

.categories {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 255px), 1fr));
  gap: 16px;
}

.category-title {
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
  margin-bottom: 8px;
}

.model-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.model-row {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  padding: 8px;
  overflow-wrap: anywhere;
  border-radius: 8px;
  border: 1px solid transparent;
  cursor: pointer;
}

.model-row.is-selected {
  background: #f2f7ff;
  border-color: #d6e4ff;
}

.model-row.is-disabled {
  cursor: not-allowed;
  opacity: 0.85;
}

.model-row.is-unhealthy {
  background: #fff5f5;
}

.model-checkbox {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--wb-primary);
}

.model-name {
  font-size: 14px;
  color: #1d1d1f;
}

.model-status {
  font-size: 13px;
}

.model-reason {
  grid-column: 2 / -1;
  font-size: 12px;
}

.status-ok {
  color: #067d3f;
}

.status-bad,
.text-danger {
  color: #d70015;
}

.status-pending {
  color: #86868b;
}

@media (max-width: 768px) {
  .model-row {
    grid-template-columns: 20px minmax(0, 1fr);
    grid-auto-rows: auto;
  }

  .model-status,
  .model-reason {
    grid-column: 2;
  }
}
</style>
