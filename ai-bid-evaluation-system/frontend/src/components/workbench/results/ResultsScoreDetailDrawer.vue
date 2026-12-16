<template>
  <el-drawer
    :model-value="visible"
    size="720px"
    direction="rtl"
    :close-on-click-modal="false"
    :lock-scroll="false"
    destroy-on-close
    class="score-detail-drawer"
    :before-close="handleBeforeClose"
    @closed="handleClosed"
  >
    <template #header>
      <div class="drawer-header">
        <div>
          <div class="drawer-title">{{ row?.contentTitle || '评分项详情' }}</div>
          <div class="drawer-sub">
            第 {{ currentIndex + 1 }} / {{ totalCount }} 项
            <span v-if="row?.projectTitle"> · {{ row.projectTitle }}</span>
            <span v-if="row?.factorTitle"> / {{ row.factorTitle }}</span>
          </div>
        </div>
        <div class="nav-actions">
          <el-button :disabled="!hasPrev" @click="$emit('prev')">上一项</el-button>
          <el-button :disabled="!hasNext" @click="$emit('next')">下一项</el-button>
        </div>
      </div>
    </template>

    <div class="drawer-shell">
      <div v-loading="loading" class="drawer-scroll">
        <section class="section">
          <div class="section-title">招标评分规则</div>
          <div class="meta-grid">
            <div><span>项目</span>{{ row?.projectTitle || '—' }}</div>
            <div><span>评审要素</span>{{ row?.factorTitle || '—' }}</div>
            <div class="span-2"><span>评审内容</span>{{ row?.contentTitle || '—' }}</div>
            <div class="span-2"><span>评分范围</span>{{ scoreRangeText }}分</div>
          </div>
          <pre class="rule-text">{{ fullRuleText }}</pre>
        </section>

        <section class="section">
          <div class="ai-title-row">
            <div class="section-title no-margin">AI建议分与评分理由</div>
            <div class="ai-score-box">
              <span class="ai-score-label">AI建议分</span>
              <strong class="ai-score-value">{{ formatScoreWithUnit(aiSuggested) }}</strong>
            </div>
          </div>
          <pre class="reason-text">{{ aiReason || '—' }}</pre>
          <el-alert
            v-if="aiStatusAlert"
            :title="aiStatusAlert"
            type="warning"
            show-icon
            :closable="false"
            class="status-alert"
          />
        </section>

        <ResultsImprovementSuggestion
          v-if="projectId && historyRunId && scoreItemId"
          :project-id="projectId"
          :history-run-id="historyRunId"
          :score-item-id="scoreItemId"
          :default-model-id="defaultImprovementModelId"
          :scoring-model-label="scoringModelLabel"
          @focus-evidence="handleFocusEvidence"
        />

        <ResultsEvidenceList
          ref="evidenceListRef"
          :evidences="evidences"
          @open-source="$emit('open-source', $event)"
        />
      </div>

      <div class="manual-panel">
        <div class="manual-title-row">
          <div class="manual-title-left">
            <div class="manual-title">人工评分</div>
            <span class="manual-ref">AI建议分仅供参考：{{ formatScore(aiSuggested) }}</span>
          </div>
        </div>

        <div class="risk-banner" :class="riskBannerClass">
          <div class="risk-banner-main">
            <el-icon class="risk-banner-icon">
              <WarningFilled v-if="riskBannerTone !== 'success'" />
              <CircleCheckFilled v-else />
            </el-icon>
            <div class="risk-banner-copy">
              <div class="risk-banner-title">{{ riskBannerTitle }}</div>
              <div v-if="riskBannerHint" class="risk-banner-hint">{{ riskBannerHint }}</div>
            </div>
          </div>
          <el-popover
            v-model:visible="riskPanelVisible"
            placement="top-end"
            :width="400"
            trigger="click"
            :teleported="false"
            popper-class="risk-verify-popper"
          >
            <template #reference>
              <el-button
                class="risk-action-btn"
                :class="riskBannerClass"
                :disabled="riskSaving"
              >
                <el-icon class="risk-btn-icon">
                  <WarningFilled v-if="riskBannerTone !== 'success'" />
                  <CircleCheckFilled v-else />
                </el-icon>
                {{ riskButtonLabel }}
              </el-button>
            </template>
            <div class="risk-panel" @click.stop>
              <div class="risk-panel-title">风险提示</div>
              <pre class="risk-panel-text">{{ riskText || '当前评分项没有AI风险提示。' }}</pre>
              <div class="risk-panel-actions">
                <el-button
                  class="risk-decide-btn"
                  :loading="riskSaving"
                  :disabled="!hasRiskSignal || riskSaving"
                  @click.stop="handleRiskAction('ignored')"
                >
                  忽略该风险
                </el-button>
                <el-button
                  class="risk-decide-btn"
                  type="warning"
                  :loading="riskSaving"
                  :disabled="!hasRiskSignal || riskSaving"
                  @click.stop="handleRiskAction('confirmed')"
                >
                  确认风险并回填写至人工复核意见
                </el-button>
              </div>
              <div v-if="!hasRiskSignal" class="risk-panel-hint">无风险提示，无需核实。</div>
              <div v-else-if="form.riskVerifyStatus === 'ignored'" class="risk-panel-hint">
                当前结论：人工已核实并忽略该风险。
              </div>
              <div v-else-if="form.riskVerifyStatus === 'confirmed'" class="risk-panel-hint danger">
                当前结论：人工已确认风险存在。
              </div>
            </div>
          </el-popover>
        </div>

        <div class="score-input-row">
          <span class="input-label">人工评分</span>
          <div class="score-field">
            <input
              v-model="form.finalScoreText"
              class="score-input"
              type="text"
              inputmode="decimal"
              placeholder=""
              autocomplete="off"
            />
            <span class="unit">分</span>
          </div>
          <span class="range-hint">{{ legalScoreHint }}</span>
        </div>

        <el-input
          v-model="form.comment"
          type="textarea"
          :rows="2"
          :autosize="false"
          resize="none"
          placeholder="人工复核意见（可选）"
          class="comment-input"
        />

        <div v-if="diffText" class="diff-text">{{ diffText }}</div>
        <div v-if="validationError" class="validation-error">{{ validationError }}</div>

        <div class="manual-actions">
          <el-button :loading="saving" :disabled="saving || riskSaving" @click="emitSave(false)">
            保存评分
          </el-button>
          <el-button
            type="primary"
            :loading="saving"
            :disabled="saving || riskSaving"
            @click="emitSave(true)"
          >
            保存并下一项
          </el-button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheckFilled, WarningFilled } from '@element-plus/icons-vue'

import { formatScoreDisplay, formatScoreRange } from '../../../utils/scoreListBuilder'
import { extractRiskFact, mergeReviewerComment } from '../../../utils/riskVerify'
import ResultsEvidenceList from './ResultsEvidenceList.vue'
import ResultsImprovementSuggestion from './ResultsImprovementSuggestion.vue'

const props = defineProps({
  visible: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
  riskSaving: { type: Boolean, default: false },
  row: { type: Object, default: null },
  detail: { type: Object, default: null },
  evidences: { type: Array, default: () => [] },
  currentIndex: { type: Number, default: 0 },
  totalCount: { type: Number, default: 0 },
  hasPrev: { type: Boolean, default: false },
  hasNext: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  historyRunId: { type: [Number, String], default: null },
  defaultImprovementModelId: { type: String, default: '' },
  scoringModelLabel: { type: String, default: '' }
})

const emit = defineEmits(['close', 'prev', 'next', 'save', 'save-risk', 'open-source', 'dirty-change'])

const evidenceListRef = ref(null)

const scoreItemId = computed(
  () => props.detail?.score_item_id || props.row?.scoreItemId || null
)

const form = reactive({
  finalScoreText: '',
  comment: '',
  evidenceVerifyStatus: 'unchecked',
  riskVerifyStatus: 'unchecked',
  version: null
})

const baseline = reactive({
  finalScoreText: '',
  comment: '',
  evidenceVerifyStatus: 'unchecked',
  riskVerifyStatus: 'unchecked'
})

const validationError = ref('')
const riskPanelVisible = ref(false)

const scoringMeta = computed(() => props.detail?.scoring_meta || {})
const node = computed(() => props.detail?.node || props.row?.node || {})
const scoreResult = computed(
  () => props.detail?.score_result || props.row?.node?.ai_score_result || {}
)
const manualScore = computed(() => props.detail?.manual_score || null)

const minScore = computed(() => {
  const value = scoringMeta.value.min_score ?? props.row?.minScore ?? node.value.min_score
  const number = Number(value)
  return Number.isFinite(number) ? number : 0
})
const maxScore = computed(() => {
  const value = scoringMeta.value.max_score ?? props.row?.maxScore ?? node.value.max_score
  const number = Number(value)
  return Number.isFinite(number) ? number : 100
})
const allowedScores = computed(() => {
  const values = scoringMeta.value.allowed_scores
  return Array.isArray(values) ? values.map((item) => Number(item)).filter((item) => Number.isFinite(item)) : []
})
const scoreStep = computed(() => {
  const step = Number(scoringMeta.value.score_step)
  return Number.isFinite(step) && step > 0 ? step : null
})

const fullRuleText = computed(
  () =>
    scoringMeta.value.score_rule
    || node.value.score_rule
    || node.value.source_text
    || props.row?.ruleText
    || '—'
)
const scoreRangeText = computed(() => formatScoreRange(minScore.value, maxScore.value))
const legalScoreHint = computed(() => {
  if (allowedScores.value.length && allowedScores.value.length <= 8) {
    return `合法分值：${allowedScores.value.map((item) => formatScoreDisplay(item)).join('、')}分`
  }
  if (scoreStep.value) {
    return `合法范围：${scoreRangeText.value}分（步长 ${formatScoreDisplay(scoreStep.value)}）`
  }
  return `合法范围：${scoreRangeText.value}分`
})

const aiSuggested = computed(() => scoreResult.value.suggested_score ?? props.row?.suggestedScore)
const aiReason = computed(() => scoreResult.value.score_reason || props.row?.scoreReason || '')
const riskText = computed(() => scoreResult.value.risk_warning || props.row?.riskWarning || '')
const hasRiskSignal = computed(() => {
  if (props.row?.hasRiskSignal) return true
  if (riskText.value) return true
  const status = scoreResult.value.score_status || props.row?.scoreStatus
  return ['success_no_evidence', 'parse_failed', 'need_review', 'model_failed'].includes(status)
})

const aiAnomaly = computed(() => {
  const suggested = Number(aiSuggested.value)
  if (!Number.isFinite(suggested)) return false
  if (Number.isFinite(minScore.value) && suggested < minScore.value) return true
  if (Number.isFinite(maxScore.value) && suggested > maxScore.value) return true
  return false
})
const aiStatusAlert = computed(() => {
  const status = scoreResult.value.score_status || props.row?.scoreStatus
  if (status === 'success_no_evidence') return '未找到有效证据，建议人工复核'
  if (status === 'parse_failed') return 'AI返回格式异常，建议人工复核'
  if (status === 'model_failed') return '模型调用失败，建议人工复核'
  if (aiAnomaly.value) return 'AI建议分超出合法范围，请人工按规则复核（不修改原始AI分数）'
  return ''
})

const currentScoreNumber = computed(() => normalizeScore(form.finalScoreText))
const diffText = computed(() => {
  if (currentScoreNumber.value == null || aiSuggested.value == null || aiSuggested.value === '') return ''
  const diff = currentScoreNumber.value - Number(aiSuggested.value)
  if (!Number.isFinite(diff) || diff === 0) return ''
  const sign = diff > 0 ? '+' : ''
  return `与AI建议分差异：${sign}${formatScoreDisplay(diff)}`
})

const riskBannerTone = computed(() => {
  if (!hasRiskSignal.value) return 'neutral'
  if (form.riskVerifyStatus === 'ignored') return 'success'
  if (form.riskVerifyStatus === 'confirmed') return 'danger'
  return 'warning'
})

const riskBannerClass = computed(() => `tone-${riskBannerTone.value}`)

const riskBannerTitle = computed(() => {
  if (!hasRiskSignal.value) return '无风险提示'
  if (form.riskVerifyStatus === 'ignored') return '风险已核实'
  if (form.riskVerifyStatus === 'confirmed') return '已确认风险存在'
  return '风险待核实'
})

const riskBannerHint = computed(() => {
  if (!hasRiskSignal.value) return '当前评分项没有AI风险提示。'
  if (form.riskVerifyStatus === 'ignored') return '人工已核实并忽略该风险，仍可再次打开查看。'
  if (form.riskVerifyStatus === 'confirmed') return '人工已确认风险存在，相关描述已写入意见时可继续修改。'
  return '本评分项存在风险提示，请核实后再确认评分。'
})

const riskButtonLabel = computed(() => {
  if (!hasRiskSignal.value) return '无风险提示'
  if (form.riskVerifyStatus === 'ignored') return '风险已核实'
  if (form.riskVerifyStatus === 'confirmed') return '已确认风险 · 查看'
  return '风险待核实 · 点击核实'
})

const isDirty = computed(() => {
  const scoreChanged = String(form.finalScoreText || '') !== String(baseline.finalScoreText || '')
  const commentChanged = String(form.comment || '') !== String(baseline.comment || '')
  const riskChanged = form.riskVerifyStatus !== baseline.riskVerifyStatus
  return scoreChanged || commentChanged || riskChanged
})

watch(
  // Re-sync when opening, switching items, or finishing the initial detail load.
  // Do NOT deep-watch detail: risk/manual save updates would overwrite unsaved inputs
  // and can close/reset the open drawer session.
  () => [props.visible, props.row?.scoreItemId, props.loading],
  ([visible, scoreItemId, loading], previous) => {
    if (!visible || loading) return
    const prevVisible = previous?.[0]
    const prevScoreItemId = previous?.[1]
    const prevLoading = previous?.[2]
    const switchedItem = scoreItemId !== prevScoreItemId
    const justOpened = visible && !prevVisible
    const finishedLoading = prevLoading === true && loading === false
    if (!previous || justOpened || switchedItem || finishedLoading) {
      syncFormFromDetail()
      validationError.value = ''
      riskPanelVisible.value = false
    }
  },
  { immediate: true }
)

watch(isDirty, (value) => emit('dirty-change', value))
watch(
  () => form.finalScoreText,
  () => {
    validationError.value = ''
  }
)

onBeforeUnmount(() => {
  releaseBodyScrollLock()
})

function normalizeScore(value) {
  if (value == null || value === '') return null
  const text = String(value).trim()
  if (!text) return null
  const number = Number(text)
  return Number.isFinite(number) ? number : NaN
}

function syncFormFromDetail() {
  const manual = manualScore.value
  const scored = Boolean(manual?.is_manual_scored) || Boolean(props.row?.isManualScored)
  const nextScore = scored
    ? (manual?.final_score ?? props.row?.finalScore)
    : null
  form.finalScoreText = nextScore == null || nextScore === '' ? '' : String(nextScore)
  form.comment =
    manual?.reviewer_comment
    || props.row?.reviewerComment
    || scoreResult.value.reviewer_comment
    || ''
  form.evidenceVerifyStatus = manual?.evidence_verify_status || props.row?.evidenceVerifyStatus || 'unchecked'
  form.riskVerifyStatus = manual?.risk_verify_status || props.row?.riskVerifyStatus || 'unchecked'
  form.version = manual?.version ?? props.row?.manualScoreVersion ?? null
  baseline.finalScoreText = form.finalScoreText
  baseline.comment = form.comment
  baseline.evidenceVerifyStatus = form.evidenceVerifyStatus
  baseline.riskVerifyStatus = form.riskVerifyStatus
}

function formatScore(value) {
  return formatScoreDisplay(value)
}

function formatScoreWithUnit(value) {
  const text = formatScoreDisplay(value)
  return text === '—' ? '—' : `${text}分`
}

function validateManualScore() {
  const raw = String(form.finalScoreText ?? '').trim()
  if (!raw) {
    return { ok: false, message: '请先输入人工评分' }
  }
  const value = Number(raw)
  if (!Number.isFinite(value)) {
    return { ok: false, message: '人工评分必须是有效数字' }
  }
  if (value < minScore.value || value > maxScore.value) {
    return {
      ok: false,
      message: `该评分项允许范围为 ${formatScoreDisplay(minScore.value)}–${formatScoreDisplay(maxScore.value)} 分`
    }
  }
  if (allowedScores.value.length) {
    const matched = allowedScores.value.some((item) => Math.abs(item - value) < 1e-9)
    if (!matched) {
      return {
        ok: false,
        message: `该评分项允许 ${allowedScores.value.map((item) => formatScoreDisplay(item)).join('、')} 分，请重新输入`
      }
    }
  } else if (scoreStep.value) {
    const steps = Math.round((value - minScore.value) / scoreStep.value)
    const snapped = minScore.value + steps * scoreStep.value
    if (Math.abs(snapped - value) > 1e-6) {
      return {
        ok: false,
        message: `该评分项请按 ${formatScoreDisplay(scoreStep.value)} 分步长填写`
      }
    }
  }
  return { ok: true, value }
}

function releaseBodyScrollLock() {
  const hasOpenOverlay = Boolean(
    document.querySelector('.el-overlay:not([style*="display: none"])')
    || document.querySelector('.el-drawer.rtl')
    || document.querySelector('.el-dialog__wrapper')
    || document.querySelector('.el-message-box')
  )
  if (hasOpenOverlay) return
  document.body.classList.remove('el-popup-parent--hidden')
  if (document.body.style.overflow === 'hidden') {
    document.body.style.overflow = ''
  }
  if (document.body.style.paddingRight) {
    document.body.style.paddingRight = ''
  }
  if (document.documentElement.style.overflow === 'hidden') {
    document.documentElement.style.overflow = ''
  }
}

async function handleBeforeClose(done) {
  if (isDirty.value) {
    try {
      await ElMessageBox.confirm('当前人工评分尚未保存，关闭将丢失未保存修改。是否继续？', '未保存修改', {
        type: 'warning',
        confirmButtonText: '放弃修改',
        cancelButtonText: '继续编辑'
      })
    } catch {
      return
    }
  }
  emit('close')
  done()
}

function handleClosed() {
  riskPanelVisible.value = false
  releaseBodyScrollLock()
}

function emitSave(goNext) {
  const result = validateManualScore()
  if (!result.ok) {
    validationError.value = result.message
    return emit('save', {
      goNext,
      invalid: true,
      message: result.message
    })
  }
  validationError.value = ''
  emit('save', {
    goNext,
    payload: {
      final_score: result.value,
      review_status: 'confirmed',
      reviewer_comment: form.comment || null,
      evidence_verify_status: form.evidenceVerifyStatus || 'unchecked',
      risk_verify_status: form.riskVerifyStatus || 'unchecked',
      expected_version: form.version
    }
  })
}

function handleRiskAction(decision) {
  if (!hasRiskSignal.value) {
    ElMessage.info('当前评分项没有需要核实的风险提示')
    return
  }

  let nextComment = form.comment
  if (decision === 'confirmed') {
    const fact = extractRiskFact(riskText.value)
    if (!fact) {
      ElMessage.warning('未能可靠提取风险事实内容，请自行填写人工复核意见')
    } else {
      nextComment = mergeReviewerComment(form.comment, fact)
      form.comment = nextComment
    }
  }

  const scored = Boolean(manualScore.value?.is_manual_scored) || Boolean(props.row?.isManualScored)
  const scoreValue = normalizeScore(form.finalScoreText)
  const payload = {
    reviewer_comment: nextComment || null,
    evidence_verify_status: form.evidenceVerifyStatus || 'unchecked',
    risk_verify_status: decision,
    expected_version: form.version
  }
  if (scored && scoreValue != null && !Number.isNaN(scoreValue)) {
    payload.final_score = scoreValue
    payload.review_status = 'confirmed'
  } else {
    payload.review_status = 'pending'
    payload.final_score = null
  }

  emit('save-risk', {
    decision,
    payload,
    onSuccess: (saved) => {
      form.riskVerifyStatus = saved?.risk_verify_status || decision
      if (saved?.reviewer_comment != null) {
        form.comment = saved.reviewer_comment
      }
      form.version = saved?.version ?? form.version
      baseline.riskVerifyStatus = form.riskVerifyStatus
      baseline.comment = form.comment
      riskPanelVisible.value = false
    }
  })
}

function handleFocusEvidence(refToken) {
  evidenceListRef.value?.focusByRef?.(refToken)
}

defineExpose({
  isDirty,
  syncFormFromDetail,
  releaseBodyScrollLock,
  getForm: () => ({ ...form })
})
</script>

<style scoped>
.drawer-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  padding-right: 24px;
}

.drawer-title {
  font-size: 16px;
  font-weight: 650;
  color: #1d1d1f;
}

.drawer-sub {
  margin-top: 4px;
  font-size: 12px;
  color: #6e6e73;
}

.nav-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.drawer-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.drawer-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 0 4px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.section {
  border: 1px solid #ececf0;
  border-radius: 8px;
  padding: 10px 12px;
  background: #fff;
}

.section-title {
  font-size: 14px;
  font-weight: 650;
  margin-bottom: 8px;
}

.section-title.no-margin {
  margin-bottom: 0;
}

.meta-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px 12px;
  margin-bottom: 8px;
  font-size: 13px;
}

.meta-grid .span-2 {
  grid-column: 1 / -1;
}

.meta-grid span {
  color: #86868b;
  margin-right: 8px;
}

.rule-text,
.reason-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.65;
  background: #fafafa;
  border-radius: 6px;
  padding: 8px 10px;
}

.ai-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.ai-score-box {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  flex-shrink: 0;
  border: 1px solid #b7d4f8;
  background: #eef5ff;
  border-radius: 8px;
  padding: 4px 10px;
}

.ai-score-label {
  font-size: 12px;
  color: #5b7fa8;
}

.ai-score-value {
  font-size: 18px;
  font-weight: 700;
  color: #0071e3;
  line-height: 1.2;
}

.status-alert {
  margin-top: 8px;
}

.manual-panel {
  flex: 0 0 auto;
  margin: 0 -20px 0;
  padding: 12px 20px 16px;
  background: #fff;
  border-top: 1px solid #e5e5ea;
  box-shadow: 0 -6px 16px rgba(0, 0, 0, 0.03);
}

.manual-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.manual-title-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.manual-title {
  font-size: 14px;
  font-weight: 650;
}

.manual-ref {
  font-size: 12px;
  color: #6e6e73;
}

.risk-banner {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  border: 1px solid #e5e5ea;
  border-radius: 10px;
  padding: 8px 10px;
  background: #f7f8fa;
}

.risk-banner.tone-warning {
  border-color: #f0c36d;
  background: #fff7e8;
}

.risk-banner.tone-success {
  border-color: #a8d5b5;
  background: #eaf6ee;
}

.risk-banner.tone-danger {
  border-color: #f0b090;
  background: #fff1eb;
}

.risk-banner.tone-neutral {
  border-color: #d9dee5;
  background: #f6f7f9;
}

.risk-banner-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  flex: 1 1 220px;
}

.risk-banner-icon {
  margin-top: 1px;
  font-size: 18px;
  flex-shrink: 0;
}

.tone-warning .risk-banner-icon {
  color: #c47b00;
}

.tone-success .risk-banner-icon {
  color: #248a3d;
}

.tone-danger .risk-banner-icon {
  color: #c93400;
}

.tone-neutral .risk-banner-icon {
  color: #6e6e73;
}

.risk-banner-title {
  font-size: 14px;
  font-weight: 650;
  color: #1d1d1f;
  line-height: 1.3;
}

.risk-banner-hint {
  margin-top: 2px;
  font-size: 12px;
  color: #5c5c62;
  line-height: 1.4;
}

.risk-action-btn {
  height: 36px !important;
  padding: 0 14px !important;
  font-weight: 650 !important;
  border-width: 1px !important;
}

.risk-action-btn.tone-warning {
  color: #9a5b00 !important;
  border-color: #e0a84a !important;
  background: #ffe9c2 !important;
}

.risk-action-btn.tone-success {
  color: #1f7a3a !important;
  border-color: #7fc392 !important;
  background: #d9f0e0 !important;
}

.risk-action-btn.tone-danger {
  color: #a33b00 !important;
  border-color: #e08a5a !important;
  background: #ffd8c8 !important;
}

.risk-action-btn.tone-neutral {
  color: #4d4d4f !important;
  border-color: #c7c7cc !important;
  background: #ffffff !important;
}

.risk-btn-icon {
  margin-right: 4px;
}

.score-input-row {
  margin-top: 8px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.input-label {
  font-size: 13px;
  color: #1d1d1f;
}

.score-field {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid #d2d2d7;
  border-radius: 8px;
  padding: 0 8px;
  background: #fff;
  height: 34px;
}

.score-input {
  width: 88px;
  border: 0;
  outline: none;
  text-align: right;
  font-size: 15px;
  font-weight: 600;
  color: #1d1d1f;
  background: transparent;
}

.unit {
  font-size: 13px;
  color: #6e6e73;
}

.range-hint,
.diff-text {
  font-size: 12px;
  color: #6e6e73;
}

.range-hint {
  flex: 1 1 180px;
  min-width: 0;
}

.comment-input {
  margin-top: 8px;
}

.comment-input :deep(textarea) {
  height: 52px !important;
  min-height: 52px !important;
  max-height: 52px !important;
  line-height: 1.45;
  overflow-y: auto !important;
  resize: none;
}

.diff-text {
  margin-top: 6px;
}

.validation-error {
  margin-top: 6px;
  font-size: 12px;
  color: #c93400;
}

.manual-actions {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.risk-panel-title {
  font-size: 13px;
  font-weight: 650;
  margin-bottom: 6px;
}

.risk-panel-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.55;
  background: #fff8f1;
  border-radius: 6px;
  padding: 8px 10px;
  max-height: 180px;
  overflow: auto;
}

.risk-panel-actions {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
  width: 100%;
}

.risk-decide-btn {
  width: 100% !important;
  margin: 0 !important;
  min-height: 40px;
  height: 40px;
  display: inline-flex !important;
  align-items: center;
  justify-content: center;
  text-align: center;
  white-space: normal;
  line-height: 1.3;
  padding: 6px 12px;
  box-sizing: border-box;
}

.risk-panel-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #6e6e73;
}

.risk-panel-hint.danger {
  color: #c93400;
}
</style>

<style>
/* Flush drawer body so footer can sit on the bottom edge. */
.score-detail-drawer.el-drawer {
  display: flex;
  flex-direction: column;
}

.score-detail-drawer.el-drawer .el-drawer__body {
  padding: 12px 20px 0 !important;
  margin-bottom: 0 !important;
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  height: auto;
  overflow: hidden;
  box-sizing: border-box;
}

.score-detail-drawer.el-drawer .el-drawer__header {
  margin-bottom: 8px;
  flex-shrink: 0;
}
</style>
