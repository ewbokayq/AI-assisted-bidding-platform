<template>
  <div class="tab-evaluation">
    <div class="evaluation-layout">
      <div class="configuration">
        <EvaluationFilePicker />
        <ModelSelectionPanel />
      </div>

      <aside class="project-panel overview" :class="{ 'show-first': started || wb.hasEvaluationFiles }" aria-label="评标状态">
        <header>
          <svg viewBox="0 0 160 110" fill="none" stroke="currentColor" aria-hidden="true">
            <path v-for="i in 10" :key="i" :d="'M' + (i * 9) + ' 120 L95 ' + (96 - i * 5) + ' L175 ' + (63 - i * 8)" />
          </svg>
          <h2>{{ viewingArchive ? '历史评标' : '本次评标' }}</h2>
          <strong role="status">{{ summaryTitle }}</strong>
          <div v-if="started" class="progress-wrap">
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
          <p v-if="message" class="guidance">{{ message }}</p>
          <div v-if="preflightProblem" class="error" role="alert">
            {{ wb.evaluationPreflightError }}
            <el-button link type="primary" @click="wb.fetchEvaluationPreflight()">重新检查</el-button>
          </div>
          <p v-if="wb.evaluationStuckWarning && !viewingArchive" class="error">
            任务长时间未更新，可重置流程后重新评标。
          </p>
          <p v-if="status === 'failed' && !viewingArchive" class="error" role="alert">
            {{ evaluationErrorFriendly || '评标未完成，请查看下方的步骤详情。' }}
          </p>
          <div class="actions">
            <el-button v-if="wb.canConfirmEvaluation" type="primary" size="large" :loading="wb.evaluationStarting"
                       :disabled="busy" @click="wb.handleResumeEvaluation">继续评标</el-button>
            <el-button v-if="hasScores" type="primary" size="large" :icon="DataAnalysis"
                       @click="wb.openScorePreviewFromEvaluation()">查看评分结果</el-button>
            <el-button v-if="!wb.canConfirmEvaluation" :type="hasScores ? 'default' : 'primary'" size="large"
                       :icon="VideoPlay" :loading="wb.launchMode === 'one'"
                       :disabled="!wb.canStartOneClickEvaluation || !ready || busy"
                       @click="wb.handleStartEvaluation(false)">
              {{ wb.isLiveEvaluationRunning ? '评标进行中' : '一键AI评标' }}
            </el-button>
          </div>
          <div v-if="started || wb.evaluationHistoryMatch?.matched" class="other-actions">
            <el-button v-if="!wb.isLiveEvaluationRunning" link type="primary" :loading="wb.launchMode === 'all'" :icon="RefreshRight"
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

    <el-card v-if="started && wb.evaluationStepsDisplay.length" shadow="never" class="workbench-card">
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
            <div v-if="row.key === 'ai_score' && aiScoreProgress(row)" class="ai-score-progress">
              <div class="ai-score-title">
                {{
                  aiScoreProgress(row).status === 'completed' ||
                  aiScoreProgress(row).status === 'completed_with_failures'
                    ? 'AI评分已完成'
                    : 'AI评分进行中'
                }}
              </div>
              <el-progress
                :percentage="Number(aiScoreProgress(row).percent || 0)"
                :stroke-width="12"
                :status="aiScoreProgressStatus(row)"
              />
              <div class="ai-score-meta">
                进度：{{ Number(aiScoreProgress(row).percent || 0) }}%
              </div>
              <div class="ai-score-meta">
                已完成：{{ aiScoreProgress(row).completed || 0 }} /
                {{ aiScoreProgress(row).total || 0 }}条
                <span v-if="aiScoreProgress(row).failed_count">
                  （失败 {{ aiScoreProgress(row).failed_count }} 条）
                </span>
              </div>
              <div v-if="aiScoreProgress(row).current_index && row.status === 'running'" class="ai-score-meta">
                正在执行：第{{ aiScoreProgress(row).current_index }}条评分规则
                <template v-if="aiScoreProgress(row).current_item_name">
                  （{{ aiScoreProgress(row).current_item_name }}）
                </template>
                <template v-if="aiScoreProgress(row).waiting_model">；等待模型响应中</template>
              </div>
              <div class="ai-score-meta">
                当前大语言模型：{{
                  normalizeModelDisplayName(
                    aiScoreProgress(row).current_llm || row.result?.llm_model || '—'
                  )
                }}
              </div>
            </div>
            <div
              v-else-if="row.key === 'improvement_suggestions' && improvementProgress(row)"
              class="ai-score-progress"
            >
              <div class="ai-score-title">
                {{
                  improvementProgress(row).status === 'completed'
                    ? 'AI投标文件补强建议已完成'
                    : improvementProgress(row).status === 'completed_with_failures' ||
                        improvementProgress(row).status === 'failed'
                      ? 'AI投标文件补强建议部分失败'
                      : improvementProgress(row).preparing && !improvementProgress(row).total
                        ? '正在准备补强分析'
                        : 'AI投标文件补强建议生成中'
                }}
              </div>
              <el-progress
                :percentage="Number(improvementProgress(row).percent || 0)"
                :stroke-width="12"
                :status="improvementProgressStatus(row)"
              />
              <div class="ai-score-meta">
                进度：{{ Number(improvementProgress(row).percent || 0) }}%
              </div>
              <div class="ai-score-meta">
                {{
                  row.status === 'success' ||
                  improvementProgress(row).status === 'completed' ||
                  improvementProgress(row).status === 'completed_with_failures' ||
                  improvementProgress(row).status === 'failed'
                    ? '已完成'
                    : '正在分析'
                }}：{{
                  improvementProgress(row).processed ||
                  improvementProgress(row).completed ||
                  0
                }}
                /
                {{ improvementProgress(row).total || 0 }}项
              </div>
              <div class="ai-score-meta">
                已成功：{{ improvementProgress(row).success_count || 0 }}项
                ；失败：{{ improvementProgress(row).failed_count || 0 }}项
                ；剩余：{{
                  improvementProgress(row).remaining != null
                    ? improvementProgress(row).remaining
                    : Math.max(
                        Number(improvementProgress(row).total || 0) -
                          Number(
                            improvementProgress(row).processed ||
                              improvementProgress(row).completed ||
                              0
                          ),
                        0
                      )
                }}项
              </div>
              <div class="ai-score-meta">
                当前使用模型：{{
                  normalizeModelDisplayName(
                    improvementProgress(row).current_llm || row.result?.llm_model || '—'
                  )
                }}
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

    <EvaluationHistoryPanel v-if="wb.evaluationHistoryGroups.length || wb.evaluationHistoryError" />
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
  isMeaningfulProgress,
  normalizeImprovementProgress
} from '../../utils/evaluationProgress'

import EvaluationFilePicker from './EvaluationFilePicker.vue'
import EvaluationHistoryPanel from './EvaluationHistoryPanel.vue'
import EvaluationStepActions from './EvaluationStepActions.vue'
import ModelSelectionPanel from './ModelSelectionPanel.vue'

const wb = inject('wb', null)

const viewingArchive = computed(() => wb?.isViewingHistory && !wb?.isViewingLiveBoundHistoryRun)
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
const preflightProblem = computed(() => !started.value && wb.canStartEvaluation && modelReady.value &&
  !wb.filesError && !!wb.evaluationPreflightError)
const ready = computed(() => wb.canStartEvaluation && !wb.filesError && modelReady.value && !preflightProblem.value)
const busy = computed(() => wb.evaluationStarting || wb.evaluationResetting || wb.evaluationModelCatalog.updating ||
  wb.uploading || wb.filesLoading || (!started.value && wb.evaluationPreflightLoading))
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
  if (started.value) return wb.workflowStatusText(status.value)
  if (wb.filesError) return '文件加载失败'
  if (wb.filesLoading || wb.uploading) return '正在更新文件'
  if (!wb.hasEvaluationFiles) return '待准备文件'
  if (!wb.canStartEvaluation) return '待选择文件'
  if (!modelReady.value) return '待确认模型'
  if (wb.evaluationPreflightLoading) return '正在检查评标环境'
  if (preflightProblem.value) return '准备检查未通过'
  return '可以开始评标'
})
const message = computed(() => {
  if (viewingArchive.value) return wb.evaluationStatusHint
  if (wb.isEvaluationRunning || wb.canConfirmEvaluation) return wb.evaluationStatusHint
  if (!wb.hasEvaluationFiles || wb.filesError || preflightProblem.value) return ''
  if (!wb.canStartEvaluation) return '请至少勾选一份招标文件和一份投标文件。'
  if (!modelReady.value) return '请在内网模型中确认可用的大语言模型。'
  if (wb.isEvaluationCompleted) return '再次评标会生成新记录，原有结果和人工评分将保留。'
  if (started.value) return status.value === 'failed' ? '' : wb.evaluationStatusHint
  return '系统将提取评分规则，逐项查找投标依据并生成评分建议。'
})

function aiScoreProgress(row) {
  return extractAiScoreProgress(displayedTask.value, row)
}

function aiScoreProgressStatus(row) {
  const progress = aiScoreProgress(row)
  if (!progress) return undefined
  if (progress.failed_count > 0) return 'warning'
  if (progress.percent >= 100 && (progress.status || '').startsWith('completed')) return 'success'
  return undefined
}

function improvementProgress(row) {
  const raw = extractImprovementProgress(displayedTask.value, row)
  const progress = normalizeImprovementProgress(raw, row)
  if (isMeaningfulProgress(progress)) return progress
  // Running without counters yet — preparing shell only (not for completed steps).
  if (row?.key === 'improvement_suggestions' && row?.status === 'running') {
    return {
      status: 'running',
      percent: 0,
      total: 0,
      processed: 0,
      completed: 0,
      success_count: 0,
      failed_count: 0,
      remaining: 0,
      current_llm: row?.result?.llm_model || null,
      preparing: true
    }
  }
  // Completed / idle without meaningful data: do not fake 0%.
  return null
}

function improvementProgressStatus(row) {
  const progress = improvementProgress(row)
  if (!progress) return undefined
  if (progress.failed_count > 0) return 'warning'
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
.actions { display: grid; margin-top: 6px; gap: 10px; }
.actions .el-button { margin: 0; height: 44px; font-weight: 600; font-size: 15px; }
.other-actions { margin-top: 14px; flex-wrap: wrap; }
.other-actions .el-button { margin: 0; font-size: 13px; }
.disclaimer { color: var(--wb-muted); margin: 16px 0 0; line-height: 1.6; font-size: 12px; }
.disclaimer .el-icon { vertical-align: -2px; margin-right: 5px; }
.section-header small { color: var(--wb-muted); font-weight: 400; }
.ai-score-progress { display: flex; flex-direction: column; gap: 6px; padding: 4px 0; }
.ai-score-title { font-weight: 600; }
.ai-score-meta { font-size: 12px; color: #515154; }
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
