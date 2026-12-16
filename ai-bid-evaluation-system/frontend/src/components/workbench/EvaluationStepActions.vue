<template>
  <div class="step-actions">
    <template v-if="step.status === 'failed'">
      <el-button
        v-if="step.key === 'improvement_suggestions'"
        type="warning"
        link
        @click="wb.showStepFailureDetail(step)"
      >
        查看失败明细
      </el-button>
      <el-button type="danger" link @click="wb.showStepError(step)">查看错误详情</el-button>
    </template>
    <template v-else-if="step.status === 'success' || step.status === 'waiting_confirmation'">
      <template v-for="action in wb.getStepActions(step)" :key="action.key">
        <el-button
          :type="action.key === 'improvement_failed_detail' ? 'warning' : 'primary'"
          link
          @click="wb.handleStepAction(step, action.key)"
        >
          {{ action.label }}
        </el-button>
      </template>
      <el-button
        v-if="step.status === 'success' && canRetry"
        type="primary"
        link
        :disabled="wb.isLiveEvaluationRunning || wb.isEvaluationRunning"
        @click="wb.handleRetryEvaluationStep(step.key)"
      >
        重新执行
      </el-button>
    </template>
    <template v-else-if="step.status === 'running'">
      <template v-for="action in runningViewActions" :key="action.key">
        <el-button
          :type="action.key === 'improvement_failed_detail' ? 'warning' : 'primary'"
          link
          @click="wb.handleStepAction(step, action.key)"
        >
          {{ action.label }}
        </el-button>
      </template>
      <span v-if="!runningViewActions.length" class="step-actions-empty">执行中</span>
    </template>
    <template v-else-if="step.key === 'improvement_suggestions'">
      <el-button type="warning" link @click="wb.showStepFailureDetail(step)">
        查看失败明细
      </el-button>
    </template>
    <span v-else class="step-actions-empty">-</span>
  </div>
</template>

<script setup>
import { computed, inject } from 'vue'

const props = defineProps({
  step: { type: Object, required: true }
})

const wb = inject('wb')

// History viewing is read-only for mutations, but keeps the same view actions.
const canRetry = computed(() => {
  if (!wb?.isViewingHistory) return true
  // Only allow retry when viewing the live-bound active run (same as confirming).
  return Boolean(wb?.canConfirmEvaluation)
})

const runningViewActions = computed(() => {
  // Keep original view buttons available while a step is running when the live
  // path supports mid-run inspection (progress already shown in the message column).
  const key = props.step?.key
  if (key === 'ai_score') return [{ key: 'ai_score', label: '查看评分结果' }]
  if (key === 'improvement_suggestions') {
    return [
      { key: 'improvement_failed_detail', label: '查看失败明细' },
      { key: 'improvement_preview', label: '查看评分结果预览' }
    ]
  }
  return []
})
</script>

<style scoped>
.step-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
}

.step-actions-empty {
  color: #6e6e73;
}
</style>
