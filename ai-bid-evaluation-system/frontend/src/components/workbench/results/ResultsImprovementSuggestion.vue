<template>
  <section class="improvement-section">
    <div class="section-head">
      <div class="section-title-row">
        <el-icon class="title-icon"><Opportunity /></el-icon>
        <div class="section-title">{{ hasRuleSuggestion ? '投标文件补强建议 · 依据评分规则' : 'AI 投标文件补强建议' }}</div>
      </div>
      <div class="head-actions">
        <el-button
          v-if="hasCompletedContent"
          size="small"
          :disabled="isGenerating"
          @click="copySuggestion"
        >
          复制建议
        </el-button>
        <el-button
          v-if="hasCompletedContent || status === 'failed'"
          size="small"
          type="primary"
          plain
          :loading="isGenerating"
          :disabled="isGenerating || !selectedModelId"
          @click="handleGenerate"
        >
          {{ hasRuleSuggestion ? '重试模型' : '重新生成' }}
        </el-button>
      </div>
    </div>

    <div class="meta-row">
      <div class="model-picker">
        <span class="meta-label">生成模型</span>
        <el-select
          v-model="selectedModelId"
          size="small"
          class="model-select"
          :disabled="isGenerating"
          placeholder="选择大模型"
        >
          <el-option
            v-for="item in llmOptions"
            :key="item.model_id"
            :label="item.display_name"
            :value="item.model_id"
          />
        </el-select>
      </div>
      <div v-if="scoringModelLabel" class="meta-chip muted">
        原 AI 评分模型：{{ scoringModelLabel }}
      </div>
      <div v-if="actualModelLabel && !hasRuleSuggestion" class="meta-chip">
        实际调用：{{ actualModelLabel }}
      </div>
      <div v-if="generatedAtText" class="meta-chip muted">
        生成时间：{{ generatedAtText }}
      </div>
    </div>

    <div v-if="analysisBasisText" class="basis-line">
      分析依据：{{ analysisBasisText }}
    </div>

    <div v-if="!payload && loading" class="state-box">正在加载该项补强建议…</div>
    <div v-else-if="!payload" class="state-box">
      暂时无法加载该项建议。<el-button link type="primary" @click="loadSuggestion({ silent: false })">重新加载</el-button>
    </div>
    <div v-else-if="status === 'generating'" class="state-box generating">
      正在使用 {{ selectedModelLabel || '所选模型' }} 分析当前评分项……
      <span v-if="hasCompletedContent">（生成完成前仍显示上一版建议）</span>
    </div>

    <div v-else-if="!hasCompletedContent && status !== 'failed'" class="state-box empty">
      <div>该评分项尚未生成补强建议。可在此单独生成。</div>
      <el-button
        type="primary"
        class="generate-btn"
        :loading="isGenerating"
        :disabled="!selectedModelId"
        @click="handleGenerate"
      >
        生成补强建议
      </el-button>
    </div>

    <div v-else-if="status === 'failed' && !hasCompletedContent" class="state-box failed">
      <div class="fail-title">本评分项AI补强建议生成失败</div>
      <div v-if="retryCountText" class="error-meta">{{ retryCountText }}</div>
      <div v-if="failedAtText" class="error-meta">失败时间：{{ failedAtText }}</div>
      <ImprovementFailureDiagnosisPanel
        :diagnosis="failureDiagnosis"
        :summary="diagnosisSummary"
        :fallback-message="errorMessage"
        :fallback-category-label="errorCategoryLabel"
        :model-label="actualModelLabel || selectedModelLabel"
        :prompt-version="suggestion?.prompt_version || ''"
        :request-id="suggestion?.request_id || ''"
        :item-name="String(scoreItemId || '')"
        :failed-at="suggestion?.update_time || suggestion?.generated_at || ''"
        :default-expanded="true"
      />
      <div class="error-meta muted">AI评分、匹配证据与人工评分不受影响，可单独重试补强建议。</div>
      <el-button
        type="primary"
        class="generate-btn"
        :loading="isGenerating"
        :disabled="!selectedModelId"
        @click="handleGenerate"
      >
        重新生成
      </el-button>
    </div>

    <template v-if="suggestionContent">
      <el-alert
        v-if="status === 'failed' && hasCompletedContent"
        type="warning"
        :closable="false"
        show-icon
        class="keep-alert"
        :title="hasRuleSuggestion
          ? '模型未能生成可用建议。下方是依据评分规则整理的核对清单，可重试模型。'
          : '模型重新生成失败，已保留上一版建议。'"
      />
      <details v-if="status === 'failed' && hasCompletedContent">
        <summary>查看模型失败原因</summary>
        <ImprovementFailureDiagnosisPanel
          :diagnosis="failureDiagnosis"
          :summary="diagnosisSummary"
          :fallback-message="errorMessage"
          :fallback-category-label="errorCategoryLabel"
          :model-label="actualModelLabel || selectedModelLabel"
          :prompt-version="suggestion?.prompt_version || ''"
          :request-id="suggestion?.request_id || ''"
          :item-name="String(scoreItemId || '')"
          :failed-at="suggestion?.update_time || suggestion?.generated_at || ''"
        />
      </details>

      <div class="status-pill" :class="statusClass">
        {{ statusLabel }}
      </div>

      <div v-if="issueTypeLabels.length" class="issue-tags">
        <span v-for="label in issueTypeLabels" :key="label" class="issue-tag">{{ label }}</span>
      </div>

      <div v-if="suggestionContent.review_focus" class="block">
        <div class="block-title">模拟评审关注点</div>
        <div class="block-body">{{ suggestionContent.review_focus }}</div>
      </div>

      <div v-if="suggestionContent.tender_requirement" class="block">
        <div class="block-title">对应招标评分要求</div>
        <div class="block-body">{{ suggestionContent.tender_requirement }}</div>
      </div>

      <div v-if="suggestionContent.satisfied_requirements?.length" class="block">
        <div class="block-title">已有证据能够支持的要求</div>
        <ul class="bullet-list">
          <li v-for="(item, idx) in visibleList(suggestionContent.satisfied_requirements, 'satisfied')" :key="`s-${idx}`">
            {{ item }}
          </li>
        </ul>
        <button
          v-if="suggestionContent.satisfied_requirements.length > 3"
          type="button"
          class="expand-btn"
          @click="toggleExpand('satisfied')"
        >
          {{ expanded.satisfied ? '收起' : `展开全部（${suggestionContent.satisfied_requirements.length}）` }}
        </button>
      </div>

      <div v-if="suggestionContent.possible_score_loss_reasons?.length" class="block">
        <div class="block-title">可能影响模拟评分的失分原因</div>
        <ul class="bullet-list">
          <li
            v-for="(item, idx) in visibleList(suggestionContent.possible_score_loss_reasons, 'lossReasons')"
            :key="`l-${idx}`"
          >
            {{ item }}
          </li>
        </ul>
        <button
          v-if="suggestionContent.possible_score_loss_reasons.length > 3"
          type="button"
          class="expand-btn"
          @click="toggleExpand('lossReasons')"
        >
          {{
            expanded.lossReasons
              ? '收起'
              : `展开全部（${suggestionContent.possible_score_loss_reasons.length}）`
          }}
        </button>
      </div>

      <div v-if="suggestionContent.shortcomings?.length" class="block">
        <div class="block-title">当前存在的不足</div>
        <ul class="bullet-list">
          <li v-for="(item, idx) in visibleList(suggestionContent.shortcomings, 'shortcomings')" :key="`c-${idx}`">
            {{ item }}
          </li>
        </ul>
        <button
          v-if="suggestionContent.shortcomings.length > 3"
          type="button"
          class="expand-btn"
          @click="toggleExpand('shortcomings')"
        >
          {{ expanded.shortcomings ? '收起' : `展开全部（${suggestionContent.shortcomings.length}）` }}
        </button>
      </div>

      <div v-if="suggestionContent.action_items?.length" class="block">
        <div class="block-title">建议采取的具体措施</div>
        <ol class="number-list">
          <li v-for="(item, idx) in visibleList(suggestionContent.action_items, 'actions')" :key="`a-${idx}`">
            {{ item }}
          </li>
        </ol>
        <button
          v-if="suggestionContent.action_items.length > 4"
          type="button"
          class="expand-btn"
          @click="toggleExpand('actions')"
        >
          {{ expanded.actions ? '收起' : `展开全部（${suggestionContent.action_items.length}）` }}
        </button>
      </div>

      <div v-if="suggestionContent.required_materials?.length" class="block">
        <div class="block-title">建议补充或核对的材料</div>
        <ul class="bullet-list">
          <li v-for="(item, idx) in suggestionContent.required_materials" :key="`m-${idx}`">
            {{ item }}
          </li>
        </ul>
      </div>
      <div v-else-if="suggestionContent.improvement_status === 'no_clear_gap'" class="block muted-block">
        <div class="block-title">建议补充或核对的材料</div>
        <div class="block-body">暂无需要补充的材料。</div>
      </div>

      <div v-if="suggestionContent.verification_notes?.length" class="block">
        <div class="block-title">需要人工核实的事项</div>
        <ul class="bullet-list">
          <li v-for="(item, idx) in suggestionContent.verification_notes" :key="`v-${idx}`">
            {{ item }}
          </li>
        </ul>
      </div>

      <div v-if="suggestionContent.evidence_references?.length" class="block">
        <div class="block-title">对应证据</div>
        <div class="evidence-refs">
          <button
            v-for="ref in suggestionContent.evidence_references"
            :key="ref"
            type="button"
            class="ref-chip"
            @click="$emit('focus-evidence', ref)"
          >
            {{ ref }}
          </button>
        </div>
      </div>

      <div v-if="suggestionContent.evidence_limitations" class="block muted-block">
        <div class="block-title">当前分析结论的局限性</div>
        <div class="block-body">{{ suggestionContent.evidence_limitations }}</div>
      </div>

      <div
        v-if="suggestionContent.invalid_evidence_references?.length"
        class="invalid-refs"
      >
        已过滤无效证据引用：{{ suggestionContent.invalid_evidence_references.join('、') }}
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Opportunity } from '@element-plus/icons-vue'

import {
  generateHistoryImprovementSuggestion,
  getHistoryImprovementSuggestion
} from '../../../api/evaluationHistory'
import { normalizeModelDisplayName } from '../../../utils/modelDisplay'
import ImprovementFailureDiagnosisPanel from './ImprovementFailureDiagnosisPanel.vue'

const wb = inject('wb', null)

const props = defineProps({
  projectId: { type: [Number, String], default: null },
  historyRunId: { type: [Number, String], default: null },
  scoreItemId: { type: [Number, String], default: null },
  defaultModelId: { type: String, default: '' },
  scoringModelLabel: { type: String, default: '' }
})

defineEmits(['focus-evidence'])

const loading = ref(false)
const generating = ref(false)
const payload = ref(null)
const selectedModelId = ref('')
const pollTimer = ref(null)
const activeRequestKey = ref('')
const ISSUE_TYPE_LABELS = {
  missing_content: '内容缺失',
  insufficient_proof: '证明材料不足',
  incomplete_response: '响应不充分',
  tech_param_gap: '技术指标差异',
  needs_verification: '需要进一步核实',
  substantial_noncompliance: '实质性不满足',
  unclear_structure: '表达或结构不清晰',
  retrieval_insufficient: '当前检索不足',
  no_clear_gap: '暂无明显不足'
}

const expanded = reactive({
  satisfied: false,
  shortcomings: false,
  actions: false,
  lossReasons: false
})

const suggestion = computed(() => payload.value?.suggestion || null)
const suggestionContent = computed(() => suggestion.value?.suggestion || null)
const hasRuleSuggestion = computed(() =>
  (suggestion.value?.generation_source || suggestionContent.value?.generation_source) === 'rule_fallback'
)
const status = computed(() => suggestion.value?.status || 'idle')
const isGenerating = computed(() => generating.value || status.value === 'generating')
const hasCompletedContent = computed(() => Boolean(suggestion.value?.has_completed_content))
const errorMessage = computed(() => suggestion.value?.error_message || '')
const errorCategoryLabel = computed(() => suggestion.value?.error_category_label || '')
const failureDiagnosis = computed(() => suggestion.value?.failure_diagnosis || null)
const diagnosisSummary = computed(
  () =>
    suggestion.value?.diagnosis_summary ||
    failureDiagnosis.value ||
    null
)
const retryCountText = computed(() => {
  const count = Number(suggestion.value?.retry_count || 0)
  const internalAttempts = Number(
    diagnosisSummary.value?.attempt_count || failureDiagnosis.value?.attempt_count || 0
  )
  if (!count && !internalAttempts) return ''
  if (count && internalAttempts) {
    return `外部重试次数：${count}；最近一次内部尝试：${internalAttempts} 次`
  }
  if (count) return `已重试次数：${count}`
  return `内部尝试次数：${internalAttempts}`
})
const failedAtText = computed(() => {
  const raw =
    failureDiagnosis.value?.failed_at ||
    (status.value === 'failed' ? suggestion.value?.update_time : '')
  if (!raw || status.value !== 'failed') return ''
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  return date.toLocaleString()
})
const llmOptions = computed(() => payload.value?.llm_options || [])

const selectedModelLabel = computed(() => {
  const found = llmOptions.value.find((item) => item.model_id === selectedModelId.value)
  return normalizeModelDisplayName(found?.display_name || selectedModelId.value)
})

const actualModelLabel = computed(() =>
  normalizeModelDisplayName(suggestion.value?.actual_model_label || '')
)

const scoringModelLabel = computed(() =>
  normalizeModelDisplayName(
    props.scoringModelLabel ||
      payload.value?.scoring_model?.display_name ||
      suggestion.value?.scoring_model_label ||
      ''
  )
)

const generatedAtText = computed(() => {
  const raw = suggestion.value?.generated_at
  if (!raw) return ''
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  return date.toLocaleString()
})

const analysisBasisText = computed(() => {
  if (hasRuleSuggestion.value) return '招标评分规则与本项评审记录'
  const basis = suggestion.value?.analysis_basis
  if (!basis || typeof basis !== 'object') return ''
  const parts = []
  if (basis.uses_score_rule) parts.push('招标评分规则')
  if (basis.evidence_count > 0) {
    parts.push(`投标文件匹配证据 ${basis.evidence_count} 条`)
    if (Array.isArray(basis.evidence_sources) && basis.evidence_sources.length) {
      parts.push(`来源：${basis.evidence_sources.slice(0, 3).join('、')}`)
    }
  } else {
    parts.push('当前无匹配证据原文')
  }
  if (basis.uses_ai_score || basis.uses_ai_reason) parts.push('AI评分结果')
  if (basis.uses_risk_warning) parts.push('风险提示')
  return parts.join(' + ')
})

const statusLabel = computed(() => {
  const value = suggestionContent.value?.improvement_status
  if (value === 'no_clear_gap') return '根据当前已检索材料，暂未发现明确的补强事项'
  if (value === 'insufficient_evidence') return '当前材料不足以确定该项是否完全满足要求'
  return '需要补强完善'
})

const statusClass = computed(() => {
  const value = suggestionContent.value?.improvement_status
  if (value === 'no_clear_gap') return 'ok'
  if (value === 'insufficient_evidence') return 'warn'
  return 'need'
})

const issueTypeLabels = computed(() => {
  const types = suggestionContent.value?.issue_type
  if (!Array.isArray(types)) return []
  const labels = []
  for (const item of types) {
    const key = String(item || '').trim()
    if (!key || key === 'no_clear_gap') continue
    const label = ISSUE_TYPE_LABELS[key] || (/[\u4e00-\u9fff]/.test(key) ? key : '')
    if (label && !labels.includes(label)) labels.push(label)
  }
  return labels
})

function requestKey() {
  return `${props.projectId}:${props.historyRunId}:${props.scoreItemId}`
}

function stopPolling() {
  if (pollTimer.value) {
    clearInterval(pollTimer.value)
    pollTimer.value = null
  }
}

function visibleList(list, key) {
  const items = Array.isArray(list) ? list : []
  const limit = key === 'actions' ? 4 : 3
  if (expanded[key] || items.length <= limit) return items
  return items.slice(0, limit)
}

function toggleExpand(key) {
  expanded[key] = !expanded[key]
}

function applyPayload(data) {
  payload.value = data || null
  const options = data?.llm_options || []
  const preferred =
    selectedModelId.value ||
    data?.suggestion?.selected_model_id ||
    props.defaultModelId ||
    data?.scoring_model?.model_id ||
    options[0]?.model_id ||
    ''
  if (preferred && options.some((item) => item.model_id === preferred)) {
    selectedModelId.value = preferred
  } else if (options[0]?.model_id) {
    selectedModelId.value = options[0].model_id
  }
}

async function loadSuggestion({ silent = true } = {}) {
  if (!props.projectId || !props.historyRunId || !props.scoreItemId) {
    payload.value = null
    return
  }
  const key = requestKey()
  activeRequestKey.value = key
  loading.value = true
  try {
    const result = await getHistoryImprovementSuggestion(
      props.projectId,
      props.historyRunId,
      props.scoreItemId,
      { silent }
    )
    if (activeRequestKey.value !== key) return
    applyPayload(result?.data || result)
    const nextStatus = (result?.data || result)?.suggestion?.status
    if (nextStatus === 'generating') {
      startPolling()
    } else {
      stopPolling()
      generating.value = false
      if (nextStatus === 'completed' || nextStatus === 'failed') {
        wb?.loadImprovementFailureMap?.(props.historyRunId, { silent: true })
      }
    }
  } catch (error) {
    if (activeRequestKey.value !== key) return
    if (!silent) {
      ElMessage.error(error?.response?.data?.message || error?.message || '加载补强建议失败')
    }
  } finally {
    if (activeRequestKey.value === key) loading.value = false
  }
}

function startPolling() {
  stopPolling()
  pollTimer.value = setInterval(() => {
    loadSuggestion({ silent: true })
  }, 2500)
}

async function handleGenerate() {
  if (!props.projectId || !props.historyRunId || !props.scoreItemId) return
  if (!selectedModelId.value) {
    ElMessage.warning('请先选择生成补强建议使用的大模型')
    return
  }
  const key = requestKey()
  activeRequestKey.value = key
  generating.value = true
  try {
    const result = await generateHistoryImprovementSuggestion(
      props.projectId,
      props.historyRunId,
      props.scoreItemId,
      { model_id: selectedModelId.value }
    )
    if (activeRequestKey.value !== key) return
    applyPayload(result?.data || result)
    startPolling()
    ElMessage.success(`已开始使用 ${selectedModelLabel.value} 生成补强建议`)
  } catch (error) {
    generating.value = false
    ElMessage.error(error?.response?.data?.message || error?.message || '启动生成失败')
  }
}

function buildCopyText() {
  const content = suggestionContent.value
  if (!content) return ''
  const lines = [
    hasRuleSuggestion.value ? '投标文件补强建议（依据评分规则整理，模型未生成可用建议）' : 'AI 投标文件补强建议',
    hasRuleSuggestion.value ? '' : `生成模型：${actualModelLabel.value || selectedModelLabel.value}`,
    generatedAtText.value ? `生成时间：${generatedAtText.value}` : '',
    analysisBasisText.value ? `分析依据：${analysisBasisText.value}` : '',
    statusLabel.value ? `结论：${statusLabel.value}` : '',
    issueTypeLabels.value.length ? `不足类型：${issueTypeLabels.value.join('、')}` : '',
    '',
    content.review_focus ? `模拟评审关注点：\n${content.review_focus}` : '',
    content.tender_requirement ? `对应招标评分要求：\n${content.tender_requirement}` : '',
    content.satisfied_requirements?.length
      ? `已有证据能够支持的要求：\n${content.satisfied_requirements.map((item) => `- ${item}`).join('\n')}`
      : '',
    content.possible_score_loss_reasons?.length
      ? `可能影响模拟评分的失分原因：\n${content.possible_score_loss_reasons.map((item) => `- ${item}`).join('\n')}`
      : '',
    content.shortcomings?.length
      ? `当前存在的不足：\n${content.shortcomings.map((item) => `- ${item}`).join('\n')}`
      : '',
    content.action_items?.length
      ? `建议采取的具体措施：\n${content.action_items.map((item, idx) => `${idx + 1}. ${item}`).join('\n')}`
      : '',
    content.required_materials?.length
      ? `建议补充或核对的材料：\n${content.required_materials.map((item) => `- ${item}`).join('\n')}`
      : '',
    content.verification_notes?.length
      ? `需要人工核实的事项：\n${content.verification_notes.map((item) => `- ${item}`).join('\n')}`
      : '',
    content.evidence_references?.length
      ? `对应证据：${content.evidence_references.join('、')}`
      : '',
    content.evidence_limitations ? `当前分析结论的局限性：${content.evidence_limitations}` : ''
  ]
  return lines.filter(Boolean).join('\n\n')
}

async function copySuggestion() {
  const text = buildCopyText()
  if (!text) {
    ElMessage.warning('暂无可复制的建议内容')
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('补强建议已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择文本')
  }
}

watch(
  () => [props.projectId, props.historyRunId, props.scoreItemId],
  () => {
    stopPolling()
    generating.value = false
    payload.value = null
    expanded.satisfied = false
    expanded.shortcomings = false
    expanded.actions = false
    expanded.lossReasons = false
    loadSuggestion({ silent: true })
  },
  { immediate: true }
)

watch(
  () => props.defaultModelId,
  (value) => {
    if (!selectedModelId.value && value) selectedModelId.value = value
  }
)

onBeforeUnmount(() => {
  activeRequestKey.value = ''
  stopPolling()
})
</script>

<style scoped>
summary { cursor: pointer; color: var(--wb-muted); font-size: 13px; margin-block: 8px; }
.improvement-section {
  margin-bottom: 18px;
  padding: 14px 14px 12px;
  border: 1px solid #c9def8;
  border-radius: 12px;
  background: linear-gradient(180deg, #f7fbff 0%, #ffffff 56%);
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.section-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.title-icon {
  color: #0071e3;
  font-size: 18px;
}

.section-title {
  font-size: 15px;
  font-weight: 700;
  color: #1d1d1f;
}

.head-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  margin-bottom: 8px;
}

.model-picker {
  display: flex;
  align-items: center;
  gap: 8px;
}

.meta-label {
  color: #6e6e73;
  font-size: 12px;
}

.model-select {
  width: 180px;
}

.meta-chip {
  font-size: 12px;
  color: #1d1d1f;
  background: #eef5ff;
  border: 1px solid #d6e6fb;
  border-radius: 999px;
  padding: 3px 10px;
}

.meta-chip.muted {
  background: #f5f5f7;
  border-color: #e5e5ea;
  color: #6e6e73;
}

.basis-line {
  margin-bottom: 10px;
  font-size: 12px;
  color: #3a3a3c;
  line-height: 1.5;
}

.state-box {
  padding: 14px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
}

.state-box.empty,
.fail-title {
  font-weight: 600;
  color: #b42318;
  margin-bottom: 6px;
}

.error-meta {
  font-size: 13px;
  color: #667085;
  margin-top: 4px;
}

.error-meta.muted {
  color: #98a2b3;
  margin-top: 8px;
}

.state-box.failed {
  background: #f8fafc;
  border: 1px dashed #d2d2d7;
  color: #3a3a3c;
}

.state-box.generating {
  background: #eef5ff;
  border: 1px solid #c9def8;
  color: #0071e3;
  font-weight: 600;
}

.generate-btn {
  margin-top: 10px;
}

.error-text {
  margin-top: 6px;
  color: #b54708;
  font-size: 12px;
}

.keep-alert {
  margin-bottom: 10px;
}

.status-pill {
  display: inline-block;
  margin-bottom: 10px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 650;
}

.status-pill.need {
  background: #fff1eb;
  color: #b54708;
  border: 1px solid #f0c2a8;
}

.status-pill.warn {
  background: #fff8eb;
  color: #9a6700;
  border: 1px solid #f0d9a8;
}

.status-pill.ok {
  background: #eef8f0;
  color: #1f7a3a;
  border: 1px solid #b7dfc2;
}

.issue-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: -2px 0 10px;
}

.issue-tag {
  font-size: 12px;
  color: #9a6700;
  background: #fff8eb;
  border: 1px solid #f0d9a8;
  border-radius: 999px;
  padding: 2px 8px;
}

.block {
  margin-top: 10px;
}

.block-title {
  font-size: 13px;
  font-weight: 700;
  color: #1d1d1f;
  margin-bottom: 4px;
}

.block-body,
.bullet-list,
.number-list {
  font-size: 13px;
  color: #3a3a3c;
  line-height: 1.65;
}

.bullet-list,
.number-list {
  margin: 0;
  padding-left: 18px;
}

.muted-block .block-body {
  color: #6e6e73;
}

.expand-btn {
  margin-top: 4px;
  border: none;
  background: transparent;
  color: #0071e3;
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.evidence-refs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.ref-chip {
  border: 1px solid #c9def8;
  background: #eef5ff;
  color: #0071e3;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
}

.invalid-refs {
  margin-top: 8px;
  font-size: 12px;
  color: #86868b;
}
</style>
