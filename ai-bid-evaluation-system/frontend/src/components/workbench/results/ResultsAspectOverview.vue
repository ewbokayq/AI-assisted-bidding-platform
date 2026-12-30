<template>
  <section class="aspect-overview">
    <div class="overview-head">
      <div class="aspect-tabs">
        <button
          v-for="section in sections"
          :key="section.tenderFileId"
          type="button"
          class="aspect-tab"
          :class="{ active: section.tenderFileId === activeTenderFileId }"
          @click="$emit('select-aspect', section.tenderFileId)"
        >
          <span class="tab-name" :title="section.name">{{ section.name }}</span>
          <span class="tab-score">
            {{ formatScore(section.stats?.ai_suggested_score) }}
            <template v-if="section.stats?.max_score != null">
              /{{ formatScore(section.stats.max_score) }}
            </template>
          </span>
        </button>
      </div>
      <div class="export-actions">
        <slot name="actions" />
      </div>
    </div>

    <div v-if="activeSection" class="overview-stats">
      <div class="stat-card primary">
        <span class="stat-label">AI建议得分</span>
        <span class="stat-value">
          {{ formatScore(activeStats?.ai_suggested_score) }}
          <template v-if="activeStats?.max_score != null">
            <span class="stat-suffix">/{{ formatScore(activeStats.max_score) }}</span>
          </template>
        </span>
      </div>
      <div class="stat-card">
        <span class="stat-label">评分项</span>
        <span class="stat-value">{{ activeStats?.total_items ?? activeSection.rows.length }}项</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">最低分项</span>
        <span class="stat-value">{{ scoreStatCounts.atLegalMinCount }}项</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">最高分项</span>
        <span class="stat-value">{{ scoreStatCounts.atLegalMaxCount }}项</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">无有效证据计 0 分</span>
        <span class="stat-value">{{ scoreStatCounts.noEvidenceCount }}项</span>
      </div>
      <div class="stat-card progress-card">
        <span class="stat-label">人工评分进度</span>
        <div class="progress-row">
          <el-progress
            :percentage="Number(activeStats?.completion_rate || 0)"
            :stroke-width="8"
            :show-text="false"
            :status="isCompleted ? 'success' : undefined"
          />
          <span class="progress-text">{{ formatRate(activeStats?.completion_rate) }}</span>
        </div>
      </div>
      <div class="stat-card accent">
        <span class="stat-label">{{ isCompleted ? '人工最终得分' : '人工已评分小计' }}</span>
        <span class="stat-value">
          {{
            isCompleted
              ? formatScore(activeStats?.manual_final_score)
              : formatScore(activeStats?.manual_scored_subtotal)
          }}
        </span>
        <span class="stat-status" :class="statusClass">{{ statusText }}</span>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'

import { computeAspectScoreStatCounts, formatScoreDisplay } from '../../../utils/scoreListBuilder'

const props = defineProps({
  sections: { type: Array, default: () => [] },
  activeTenderFileId: { type: Number, default: null }
})

defineEmits(['select-aspect'])

const activeSection = computed(
  () => props.sections.find((item) => item.tenderFileId === props.activeTenderFileId) || props.sections[0] || null
)
const activeStats = computed(() => activeSection.value?.stats || null)
const scoreStatCounts = computed(() =>
  computeAspectScoreStatCounts(activeSection.value?.rows || [])
)
const isCompleted = computed(() => activeStats.value?.manual_status === 'completed')

const statusText = computed(() => {
  if (!activeStats.value) return '暂无统计'
  if (isCompleted.value) return '已完成'
  if ((activeStats.value.manual_scored || 0) > 0) return '进行中'
  return '未开始'
})

const statusClass = computed(() => {
  if (isCompleted.value) return 'done'
  if ((activeStats.value?.manual_scored || 0) > 0) return 'progress'
  return 'idle'
})

function formatScore(value) {
  return formatScoreDisplay(value)
}

function formatRate(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '0%'
  return `${number}%`
}
</script>

<style scoped>
.aspect-overview {
  padding: 10px 12px;
  background: #fff;
  border: 1px solid #e8e8ed;
  border-radius: 10px;
}

.overview-head {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
}

.aspect-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  flex: 1 1 auto;
  align-content: flex-start;
}

.aspect-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: 1px solid #d2d2d7;
  background: #fff;
  border-radius: 8px;
  padding: 5px 10px;
  text-align: left;
  cursor: pointer;
  max-width: 100%;
  line-height: 1.2;
}

.aspect-tab.active {
  border-color: #0071e3;
  background: #eef5ff;
}

.tab-name {
  font-size: 13px;
  font-weight: 600;
  color: #1d1d1f;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 160px;
}

.tab-score {
  font-size: 12px;
  color: #6e6e73;
  white-space: nowrap;
}

.aspect-tab.active .tab-score {
  color: #0071e3;
  font-weight: 600;
}

.export-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  flex-shrink: 0;
  align-items: center;
}

.export-actions :deep(.export-btn) {
  width: auto !important;
  margin: 0 !important;
  height: 30px;
  padding: 0 10px;
}

.overview-stats {
  margin-top: 8px;
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 6px;
}

.stat-card {
  border: 1px solid #ececf0;
  border-radius: 8px;
  padding: 6px 8px;
  background: #fafafa;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  justify-content: center;
}

.stat-card.primary {
  background: #f3f8ff;
  border-color: #d6e6ff;
}

.stat-card.accent {
  background: #f8fbf4;
  border-color: #dce8cf;
}

.stat-card.progress-card {
  min-width: 0;
}

.stat-label {
  font-size: 11px;
  color: #6e6e73;
  line-height: 1.2;
}

.stat-value {
  font-size: 16px;
  font-weight: 650;
  color: #1d1d1f;
  line-height: 1.2;
}

.stat-suffix {
  font-size: 12px;
  font-weight: 500;
  color: #86868b;
}

.progress-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
}

.progress-row :deep(.el-progress) {
  flex: 1;
  min-width: 0;
}

.progress-text {
  flex-shrink: 0;
  font-size: 12px;
  color: #1d1d1f;
}

.stat-status {
  font-size: 11px;
  line-height: 1.2;
}

.stat-status.done {
  color: #248a3d;
}

.stat-status.progress {
  color: #0071e3;
}

.stat-status.idle {
  color: #86868b;
}

@media (max-width: 1400px) {
  .overview-stats {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .overview-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
