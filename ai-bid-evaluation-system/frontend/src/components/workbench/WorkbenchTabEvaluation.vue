<template>
  <div class="tab-evaluation">
    <EvaluationHistoryPanel v-if="wb.evaluationHistoryGroups.length || wb.evaluationHistoryError" />

    <el-card shadow="never" class="workbench-card file-select-card">
      <template #header>
        <div class="section-header">
          <span>评标文件选择</span>
          <el-button type="primary" plain size="small" @click="wb.activeTab = 'info'">管理评标文件</el-button>
        </div>
      </template>
      <EvaluationFilePicker />
      <el-alert
        v-if="wb?.evaluationFileHistoryHint"
        :title="wb.evaluationFileHistoryHint"
        type="warning"
        show-icon
        :closable="false"
        class="history-hint file-combo-history-hint"
      />
      <el-alert
        v-if="viewingArchive"
        title="当前展示历史执行。重新评标将使用上方选择的文件和模型，原有结果会保留。"
        type="info"
        show-icon
        :closable="false"
        class="history-hint"
      />
    </el-card>

    <ModelSelectionPanel />

    <el-card shadow="never" class="workbench-card">
      <template #header>
        <div class="section-header">
          <span>流程控制</span>
          <el-tag v-if="viewingArchive" size="small" type="warning">历史查看（只读）</el-tag>
        </div>
      </template>
      <el-alert
        title="AI评分仅作为辅助建议，最终评分以专家确认结果为准。"
        type="info"
        show-icon
        :closable="false"
        class="disclaimer-alert"
      />
      <el-alert
        v-if="wb.evaluationStatusHint"
        :title="wb.evaluationStatusHint"
        :type="wb.isEvaluationCompleted ? 'success' : wb.isEvaluationRunning ? 'info' : 'warning'"
        show-icon
        :closable="false"
        class="alert-block hint-alert"
      />
      <div class="action-row">
        <el-button
          type="primary"
          size="large"
          :loading="wb.launchMode === 'one'"
          :disabled="!wb.canStartOneClickEvaluation || wb.evaluationStarting || wb.evaluationResetting || wb.evaluationModelCatalog?.llmUnavailable"
          @click="wb.handleStartEvaluation(false)"
        >
          {{ wb.isLiveEvaluationRunning ? '执行中' : '一键AI评标' }}
        </el-button>
        <el-button
          size="large"
          :loading="wb.launchMode === 'all'"
          :disabled="!wb.canRerunAllEvaluation || wb.evaluationStarting || wb.evaluationResetting || wb.evaluationModelCatalog?.llmUnavailable"
          @click="wb.handleStartEvaluation(true)"
        >
          重新全部执行
        </el-button>
        <el-button
          v-if="wb.canConfirmEvaluation"
          size="large"
          type="warning"
          :loading="wb.evaluationStarting"
          :disabled="wb.evaluationStarting"
          @click="wb.handleResumeEvaluation"
        >
          继续评标
        </el-button>
        <el-button
          size="large"
          plain
          type="danger"
          :loading="wb.evaluationResetting"
          :disabled="!wb.canStartEvaluation || viewingArchive || wb.evaluationStarting"
          @click="wb.handleResetEvaluation"
        >
          重置流程状态
        </el-button>
        <el-tag
          v-if="wb.effectiveEvaluationStatus"
          :type="wb.workflowStatusType(wb.effectiveEvaluationStatus)"
          class="status-tag"
        >
          {{ wb.workflowStatusText(wb.effectiveEvaluationStatus) }}
        </el-tag>
      </div>
      <el-alert
        v-if="wb.evaluationStuckWarning && !viewingArchive"
        title="任务长时间未更新，可点击重置流程状态后重新执行。"
        type="warning"
        show-icon
        :closable="false"
        class="alert-block"
      />
      <el-alert
        v-if="wb.evaluationTask?.error_message && wb.evaluationRawStatus === 'failed' && !viewingArchive"
        :title="evaluationErrorFriendly"
        type="error"
        show-icon
        :closable="false"
        class="alert-block"
      />
    </el-card>

    <el-card shadow="never" class="workbench-card">
      <template #header>总进度</template>
      <div class="progress-wrap">
        <el-progress
          :percentage="displayedTask?.progress_percent || 0"
          :status="wb.workflowProgressStatus"
          :stroke-width="16"
          striped
          striped-flow
        />
        <span class="progress-label">{{ displayedTask?.progress_percent || 0 }}%</span>
      </div>
    </el-card>

    <el-card shadow="never" class="workbench-card">
      <template #header>步骤详情</template>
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
        <el-table-column label="操作" min-width="220" fixed="right">
          <template #default="{ row }">
            <EvaluationStepActions :step="row" />
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <div class="bottom-actions">
      <el-button
        type="primary"
        size="large"
        :disabled="!wb.canOpenScorePreview"
        @click="wb.openScorePreviewFromEvaluation?.()"
      >
        查看评分结果预览
      </el-button>
      <span v-if="!wb.canOpenScorePreview" class="bottom-hint">
        请先完成 AI 评分，或选中一条已有评分快照的评标执行
      </span>
    </div>
  </div>
</template>

<script setup>
import { computed, inject } from 'vue'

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
const displayedTask = computed(() => wb?.displayedEvaluationTask || wb?.evaluationTask)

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
.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.history-hint {
  margin-top: 12px;
}

.file-combo-history-hint :deep(.el-alert__title) {
  white-space: pre-line;
  line-height: 1.5;
}

.disclaimer-alert {
  margin-bottom: 0;
}

.file-select-card :deep(.el-card__body) {
  padding-top: 16px;
}

.hint-alert {
  margin-top: 16px;
  margin-bottom: 16px;
}

.disclaimer-alert + .action-row {
  margin-top: 16px;
}

.action-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.status-tag {
  margin-left: auto;
}

.alert-block {
  margin-top: 16px;
}

.progress-wrap {
  display: flex;
  align-items: center;
  gap: 16px;
}

.progress-wrap :deep(.el-progress) {
  flex: 1;
}

.progress-label {
  font-size: 20px;
  font-weight: 600;
  color: #0071e3;
  min-width: 56px;
}

.steps-table :deep(.el-table) {
  border-radius: 12px;
}

.ai-score-progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px 0;
}

.ai-score-title {
  font-weight: 600;
  color: #1d1d1f;
}

.ai-score-meta {
  font-size: 12px;
  color: #515154;
  line-height: 1.4;
}

.bottom-actions {
  margin-top: 8px;
  margin-bottom: 24px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.bottom-hint {
  font-size: 12px;
  color: #86868b;
}
</style>
