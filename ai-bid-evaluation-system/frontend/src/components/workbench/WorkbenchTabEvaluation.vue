<template>
  <div class="tab-evaluation">
    <div class="evaluation-layout">
      <div class="configuration" :inert="awaitingReceipt">
        <EvaluationFilePicker />
        <ModelSelectionPanel />
      </div>

      <aside class="project-panel overview" :class="{ 'show-first': started || wb.hasEvaluationFiles }" aria-label="评标状态">
        <header>
          <svg viewBox="0 0 160 110" fill="none" stroke="currentColor" aria-hidden="true">
            <path v-for="i in 10" :key="i" :d="'M' + (i * 9) + ' 120 L95 ' + (96 - i * 5) + ' L175 ' + (63 - i * 8)" />
          </svg>
          <h2>{{ viewingArchive && !launch ? '历史评标' : '本次评标' }}</h2>
          <strong role="status" aria-atomic="true">{{ summaryTitle }}</strong>
          <div v-if="launch && !uncertain" class="waiting-line" aria-hidden="true"></div>
          <div v-else-if="started && !launch && !checking" class="progress-wrap">
            <el-progress :percentage="progress" :stroke-width="6" :show-text="false" color="#75ecdb" />
            <b>{{ progress }}%</b>
          </div>
        </header>
        <div class="review">
          <dl>
            <div v-for="item in checklist" :key="item.title">
              <dt>
                <el-icon v-if="item.ready" class="ready"><CircleCheckFilled /></el-icon>
                <i v-else aria-hidden="true"></i>
                {{ item.title }}
              </dt>
              <dd :class="{ missing: !item.ready }">{{ item.value }}</dd>
            </div>
          </dl>
          <p v-if="message" class="guidance" :class="{ caution: uncertain }">{{ message }}</p>
          <div v-if="preflightProblem" class="error" role="alert">
            {{ wb.evaluationPreflightError }}
            <el-button link type="primary" @click="wb.fetchEvaluationPreflight()">重新检查</el-button>
          </div>
          <p v-if="wb.evaluationStuckWarning && !viewingArchive && !launch" class="error">
            任务长时间未更新，可重置流程后重新评标。
          </p>
          <p v-if="status === 'failed' && !viewingArchive && !launch && !checking" class="error" role="alert">
            {{ evaluationErrorFriendly || '评标未完成，请查看下方的步骤详情。' }}
          </p>
          <div v-if="uncertain" class="actions">
            <el-button type="primary" size="large" :icon="RefreshRight" :disabled="wb.evaluationStarting"
                       @click="wb.checkSubmittedEvaluation()">查询提交状态</el-button>
          </div>
          <div v-else-if="!launch" class="actions">
            <el-button v-if="wb.canConfirmEvaluation" type="primary" size="large" :loading="wb.evaluationStarting"
                       :disabled="busy" @click="wb.handleResumeEvaluation">继续评标</el-button>
            <el-button v-if="hasScores" type="primary" size="large" :icon="DataAnalysis"
                       @click="wb.openScorePreviewFromEvaluation()">查看评分结果</el-button>
            <el-button v-if="!wb.canConfirmEvaluation" :type="hasScores ? 'default' : 'primary'" size="large"
                       :icon="VideoPlay"
                       :disabled="!wb.canStartOneClickEvaluation || !ready || busy"
                       @click="wb.handleStartEvaluation(false)">
              {{ wb.isLiveEvaluationRunning ? '评标进行中' : '一键AI评标' }}
            </el-button>
          </div>
          <div v-if="!launch && (started || wb.hasPreviousEvaluation)" class="other-actions">
            <el-button v-if="!wb.isLiveEvaluationRunning" link type="primary" :icon="RefreshRight"
                       :disabled="!wb.canRerunAllEvaluation || !ready || busy"
                       @click="wb.handleStartEvaluation(true)">重新全部执行</el-button>
            <el-button v-if="started && !viewingArchive && !wb.isEvaluationCompleted" link :loading="wb.evaluationResetting"
                       :disabled="!wb.canStartEvaluation || busy" @click="wb.handleResetEvaluation">
              重置流程状态
            </el-button>
          </div>
          <p class="disclaimer"><el-icon><InfoFilled /></el-icon>AI 评分仅供参考，最终得分由专家确认。</p>
        </div>
      </aside>
    </div>

    <el-card v-if="started && !launch && wb.evaluationStepsDisplay.length" shadow="never" class="workbench-card">
      <template #header>
        <div class="section-header">
          <span>步骤详情</span>
          <small v-if="viewingArchive">历史记录 · 只读</small>
        </div>
      </template>
      <el-table :data="wb.evaluationStepsDisplay" empty-text="暂无流程步骤" class="steps-table">
        <el-table-column prop="name" label="步骤" min-width="120" />
        <el-table-column prop="description" label="说明" min-width="220" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <span :class="wb.stepStatusClass(row)">{{ wb.stepStatusText(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="执行结果" min-width="280">
          <template #default="{ row }">
            <div v-if="row.key === 'ai_score' && scoring" class="ai-score-progress">
              <div class="ai-score-title">已处理 {{ scoring.completed ?? 0 }} / {{ scoring.total }} 项</div>
              <el-progress :percentage="Number(scoring.percent || 0)" :stroke-width="9"
                           :status="progressStatus(scoring, scoring.incomplete)" />
              <div class="ai-score-meta">
                <template v-if="scoring.modelCount != null">
                  模型计分 {{ scoring.modelCount }} 项 · 无有效证据计 0 分 {{ scoring.no_evidence_count }} 项
                </template>
                <template v-else-if="scoring.success_count != null">已计分 {{ scoring.success_count }} 项</template>
              </div>
              <div v-if="scoring.incomplete" class="ai-score-meta caution">
                <span v-if="scoring.pending">待补评 {{ scoring.pending }} 项</span>
                <span v-if="scoring.failed">评分失败 {{ scoring.failed }} 项</span>
                <span>请在「评分结果」核对原因</span>
              </div>
              <div v-if="scoring.current_index && row.status === 'running'" class="ai-score-meta">
                正在处理第 {{ scoring.current_index }} 项 {{ scoring.current_item_name }}
                <template v-if="scoring.waiting_model"> · 等待模型响应</template>
              </div>
              <div class="ai-score-meta">
                评分模型 {{ normalizeModelDisplayName(scoring.current_llm || row.result?.llm_model || '—') }}
              </div>
            </div>
            <div v-else-if="row.key === 'improvement_suggestions' && suggestions" class="ai-score-progress">
              <div v-if="!suggestions.total && row.status === 'running'" class="ai-score-title">正在准备补强分析</div>
              <template v-else>
                <div class="ai-score-title">
                  已处理 {{ suggestions.processed }} / {{ suggestions.total }} 项
                  <template v-if="suggestions.covered_count != null"> · 已有建议 {{ suggestions.covered_count }} 项</template>
                </div>
                <el-progress :percentage="suggestions.percent" :stroke-width="9"
                             :status="progressStatus(suggestions, suggestions.failed_count || suggestions.status === 'incomplete')" />
                <div class="ai-score-meta">
                  模型生成 {{ suggestions.success_count }} 项
                  <template v-if="suggestions.fallback_count"> · 已提供规则建议 {{ suggestions.fallback_count }} 项</template>
                  <template v-if="suggestions.remaining"> · 剩余 {{ suggestions.remaining }} 项</template>
                </div>
                <div v-if="suggestions.status === 'incomplete'" class="ai-score-meta caution">
                  历史建议未覆盖全部评分项，可在「评分结果」中逐项生成。
                </div>
                <div v-if="suggestions.failed_count" class="ai-score-meta caution">
                  模型生成失败 {{ suggestions.failed_count }} 项，可重试
                </div>
              </template>
              <div class="ai-score-meta">
                补强模型 {{ normalizeModelDisplayName(suggestions.current_llm || row.result?.llm_model || '—') }}
              </div>
            </div>
            <span v-else>{{ row.message || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" min-width="180">
          <template #default="{ row }">
            <EvaluationStepActions :step="row" />
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <EvaluationHistoryPanel v-if="wb.evaluationHistoryGroups.length || wb.evaluationHistoryError" :inert="awaitingReceipt" />
  </div>
</template>

<script setup>
import { computed, inject } from 'vue'
import { CircleCheckFilled, DataAnalysis, InfoFilled, RefreshRight, VideoPlay } from '@element-plus/icons-vue'

import { toFriendlyError } from '../../utils/friendlyError'
import { normalizeModelDisplayName } from '../../utils/modelDisplay'
import {
  extractAiScoreProgress,
  extractImprovementProgress,
  summarizeScoring,
  normalizeImprovementProgress
} from '../../utils/evaluationProgress'

import EvaluationFilePicker from './EvaluationFilePicker.vue'
import EvaluationHistoryPanel from './EvaluationHistoryPanel.vue'
import EvaluationStepActions from './EvaluationStepActions.vue'
import ModelSelectionPanel from './ModelSelectionPanel.vue'

const wb = inject('wb', null)

// The previous run remains selected until the server acknowledges this submission.
// Keep its scores, progress and actions out of the active status card in the meantime.
const launchStates = {
  submitting: { title: '正在提交评标任务', hint: '正在核对所选文件和模型，请稍候。' },
  slow: { title: '服务器响应较慢', hint: '仍在等待提交结果，无需重复点击。' },
  recovering: { title: '正在确认提交状态', hint: '正在查询本轮评标是否已受理，无需再次提交。' },
  uncertain: { title: '提交状态待确认', hint: '暂时无法确认任务是否已受理。查询状态不会重复提交任务。' },
  queued: { title: '已提交，等待执行', hint: '本轮评标已进入队列，系统会自动开始并更新进度。' }
}
const viewingArchive = computed(() => wb?.isViewingHistory && !wb?.isViewingLiveBoundHistoryRun)
const awaitingReceipt = computed(() => !!launchStates[wb.launchPhase])
const uncertain = computed(() => wb.launchPhase === 'uncertain')
const launch = computed(() => launchStates[wb.launchPhase] ||
  (wb.isEvaluationQueued && !viewingArchive.value ? launchStates.queued : null))
const displayedTask = computed(() => wb.displayedEvaluationTask || wb.evaluationTask)
const status = computed(() => wb.effectiveEvaluationStatus)
const started = computed(() => !['not_started', 'pending', 'cancelled', undefined].includes(status.value))
const progress = computed(() => Math.max(0, Math.min(100, Number(displayedTask.value?.progress_percent) || 0)))
const hasScores = computed(() => wb.canOpenScorePreview && (wb.isEvaluationCompleted ||
  (started.value && wb.evaluationStepsDisplay.some(step => step.key === 'ai_score' && step.status === 'success'))))
const languageModel = computed(() => {
  const id = wb.evaluationModelSelection.selected.llm
  const category = wb.evaluationModelCatalog.categories.find(group => group.key === 'llm')
  return normalizeModelDisplayName(category?.models.find(model => model.id === id)?.display_name || id)
})
const modelReady = computed(() => !!languageModel.value && !wb.evaluationModelCatalog.llmUnavailable)
const preflightProblem = computed(() => !launch.value && !wb.isLiveEvaluationRunning && wb.canStartEvaluation &&
  !wb.filesError && !!wb.evaluationPreflightError)
const checking = computed(() => wb.evaluationPreflightLoading || preflightProblem.value)
const ready = computed(() => wb.canStartEvaluation && !wb.filesError && modelReady.value && !preflightProblem.value)
const busy = computed(() => wb.evaluationStarting || wb.evaluationResetting || wb.evaluationModelCatalog.updating ||
  wb.uploading || wb.filesLoading || wb.evaluationPreflightLoading)
const checklist = computed(() => {
  function files(title, all, selected) {
    return { title, ready: !!selected.length, value: selected.length ? '已选 ' + selected.length + ' 份'
      : all.length ? '未勾选' : '未添加' }
  }
  return [
    files('招标文件', wb.tenderFiles, wb.selectedTenderFileIds),
    files('投标文件', wb.bidFiles, wb.selectedBidFileIds),
    { title: '大语言模型', ready: modelReady.value, value: modelReady.value ? languageModel.value :
      wb.evaluationModelCatalog.updating ? '检测中' : '待确认' }
  ]
})
const summaryTitle = computed(() => {
  if (launch.value) return launch.value.title
  if (wb.evaluationPreflightLoading) return '正在检查评标环境'
  if (preflightProblem.value) return '准备检查未通过'
  if (wb.isEvaluationCompleted && scoring.value?.incomplete) return '流程已结束，评分待复核'
  if (started.value) return wb.workflowStatusText(status.value)
  if (wb.filesError) return '文件加载失败'
  if (wb.filesLoading || wb.uploading) return '正在更新文件'
  if (!wb.hasEvaluationFiles) return '待准备文件'
  if (!wb.canStartEvaluation) return '待选择文件'
  if (!modelReady.value) return '待确认模型'
  return '可以开始评标'
})
const message = computed(() => {
  if (launch.value) return launch.value.hint
  if (checking.value) return ''
  if (viewingArchive.value) return wb.evaluationStatusHint
  if (wb.isEvaluationRunning) {
    const step = wb.evaluationStepsDisplay.find(row => row.status === 'running')
    return step?.name ? `正在执行「${step.name}」，进度会自动更新。` : wb.evaluationStatusHint
  }
  if (wb.canConfirmEvaluation) return wb.evaluationStatusHint
  if (!wb.hasEvaluationFiles || wb.filesError) return ''
  if (!wb.canStartEvaluation) return '请至少勾选一份招标文件和一份投标文件。'
  if (!modelReady.value) return '请在内网模型中确认可用的大语言模型。'
  if (wb.isEvaluationCompleted) return '再次评标会生成新记录，原有结果和人工评分将保留。'
  if (started.value) return status.value === 'failed' ? '' : wb.evaluationStatusHint
  return '系统会逐项评分并生成补强建议。未检出有效证据的条目按 0 分计，请核对投标原文。'
})

const scoring = computed(() => {
  const step = wb.evaluationStepsDisplay.find(row => row.key === 'ai_score')
  return summarizeScoring(extractAiScoreProgress(displayedTask.value, step))
})

const suggestions = computed(() => {
  const step = wb.evaluationStepsDisplay.find(row => row.key === 'improvement_suggestions')
  const raw = extractImprovementProgress(displayedTask.value, step)
  return normalizeImprovementProgress(raw || (step?.status === 'running' ? {} : null), step)
})

function progressStatus(progress, warning) {
  if (warning) return 'warning'
  if (progress.percent >= 100 && (progress.status || '').startsWith('completed')) return 'success'
  return undefined
}

const evaluationErrorFriendly = computed(() => {
  const message = wb?.evaluationTask?.error_message
  if (!message) return ''
  return toFriendlyError(message).friendly
})
</script>

<style scoped>
.tab-evaluation { max-width: 1380px; margin-inline: auto; font-size: 14px; }
.evaluation-layout { display: grid; grid-template-columns: minmax(0, 1fr) clamp(320px, 27%, 374px); gap: 20px; align-items: start; margin-bottom: 20px; }
.configuration { display: grid; min-width: 0; gap: 18px; }
.configuration :deep(.project-toolbar h2) { display: flex; align-items: center; gap: 9px; font-size: 16px; }
.configuration :deep(.project-toolbar h2 .el-icon) { font-size: 20px; color: var(--wb-primary); }
.configuration :deep(.project-toolbar) { padding: 20px 22px 18px; }
.overview { border: 0; box-shadow: 0 6px 20px #23466b0b, inset 0 0 0 1px var(--wb-border); }
.overview header { color: white; position: relative; overflow: hidden; padding: 22px 24px;
  background: linear-gradient(115deg, #132f58, #21549a 85%, #21629c); }
.overview header > svg { position: absolute; width: 170px; bottom: 0; right: 0; opacity: .22; }
.overview h2 { font-size: 14px; font-weight: 500; color: #d3e4fb; margin: 0 0 7px; }
.overview header strong { font-size: 24px; letter-spacing: .04em; }
.waiting-line { position: relative; overflow: hidden; height: 6px; margin: 18px 0 6px; border-radius: 3px; background: #ffffff40; }
.waiting-line::before { content: ''; display: block; width: 40%; height: 100%; border-radius: inherit; background: #75ecdb;
  animation: awaiting-task 1.6s ease-in-out infinite alternate; }
@keyframes awaiting-task { to { transform: translateX(150%); } }
@media (prefers-reduced-motion: reduce) { .waiting-line::before { animation: none; } }
.progress-wrap { position: relative; margin-top: 12px; display: flex; align-items: center; gap: 16px; }
.progress-wrap .el-progress { flex: 1; }
.progress-wrap :deep(.el-progress-bar__outer) { background: #ffffff40; }
.review { padding: 6px 22px 18px; }
dl { margin: 0; }
dl div, .section-header, .other-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
dl div { padding: 17px 0; }
dl div + div { border-top: 1px solid #eaf0f6; }
dt { display: flex; align-items: center; gap: 9px; flex: none; color: #425b75; }
dt i { width: 14px; height: 14px; margin: 1px; box-sizing: border-box; border-radius: 50%; border: 1.5px solid #bdcada; }
dt .ready { border: none; color: #098573; font-size: 16px; }
dd { margin: 0; text-align: right; overflow-wrap: anywhere; font-weight: 600; }
.missing { color: #667991; font-weight: 400; }
.guidance, .error { font-size: 13px; line-height: 1.7; padding: 11px 14px; color: #445f7b; background: #f4f7fb; border-radius: 8px; margin: 0 0 14px; overflow-wrap: anywhere; }
.error { color: #a23030; background: #fff4f4; }
.guidance.caution { color: #874c06; background: #fff7e8; }
.actions { display: grid; margin-top: 6px; gap: 10px; }
.actions .el-button { margin: 0; height: 44px; font-weight: 600; font-size: 15px; }
.other-actions { margin-top: 14px; flex-wrap: wrap; }
.other-actions .el-button { margin: 0; font-size: 13px; }
.disclaimer { color: var(--wb-muted); margin: 16px 0 0; line-height: 1.6; font-size: 12px; }
.disclaimer .el-icon { vertical-align: -2px; margin-right: 5px; }
.section-header small { color: var(--wb-muted); font-weight: 400; }
.ai-score-progress { display: flex; flex-direction: column; gap: 6px; padding: 4px 0; }
.ai-score-title { font-weight: 600; }
.ai-score-meta { font-size: 13px; line-height: 1.6; color: var(--wb-muted); }
.ai-score-meta.caution { color: #935d00; }
.caution span + span::before { content: ' · '; }
@media (max-width: 970px) {
  .evaluation-layout { grid-template-columns: minmax(0, 1fr); gap: 16px; }
  .configuration { display: contents; }
  .overview { grid-row: 2; }
  .overview.show-first { grid-row: 1; }
  .overview header { padding: 15px 18px; }
  .overview header strong { font-size: 21px; }
  .review { padding: 2px 16px 14px; }
  dl div { padding: 11px 0; }
  .configuration :deep(.project-toolbar) { padding: 16px; }
}
</style>
