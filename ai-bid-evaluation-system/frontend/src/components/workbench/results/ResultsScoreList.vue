<template>
  <section class="score-list workbench-card">
    <div class="list-toolbar">
      <div class="filters">
        <button
          v-for="item in filterOptions"
          :key="item.value"
          type="button"
          class="filter-chip"
          :class="{
            active: filter === item.value,
            danger: item.value === 'improvement_failed'
          }"
          @click="$emit('update:filter', item.value)"
        >
          {{ item.label }}
          <span class="count">{{ item.count }}</span>
        </button>
      </div>
      <el-input
        :model-value="keyword"
        clearable
        placeholder="搜索评审内容 / 项目 / 评审要素 / 规则关键词"
        class="search-input"
        @update:model-value="$emit('update:keyword', $event)"
      />
    </div>

    <div ref="scrollRef" class="list-scroll">
      <table class="score-table">
        <thead>
          <tr>
            <th class="col-content">评审内容</th>
            <th class="col-range">分值范围</th>
            <th class="col-score">AI建议分</th>
            <th class="col-score">人工评分</th>
            <th class="col-status">人工状态</th>
            <th class="col-risk">风险</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="group in groupedRows" :key="group.key">
            <tr class="group-row project-row">
              <td colspan="6">{{ group.title }}</td>
            </tr>
            <template v-for="factor in group.factors" :key="factor.key">
              <tr class="group-row factor-row">
                <td colspan="6">{{ factor.title }}</td>
              </tr>
              <tr
                v-for="row in factor.rows"
                :key="row.key"
                class="item-row"
                :class="{ active: row.scoreItemId === activeScoreItemId }"
                @click="$emit('select-row', row)"
              >
                <td class="col-content">
                  <div class="content-title" :title="row.contentTitle">
                    {{ row.contentSummary }}
                    <span
                      v-if="row.improvementFailed"
                      class="improvement-fail-tag" :class="{ retained: row.hasRuleSuggestion || row.retainedSuggestion }"
                      :title="row.improvementFailureReason || 'AI补强建议生成失败'"
                    >
                      {{ row.hasRuleSuggestion ? '已有规则建议，可重试模型' : row.retainedSuggestion ? '已保留上版建议，可重试模型' : '补强模型生成失败' }}
                    </span>
                  </div>
                  <div v-if="row.ruleSummary && row.ruleSummary !== row.contentSummary" class="content-sub" :title="row.ruleText">
                    {{ row.ruleSummary }}
                  </div>
                </td>
                <td class="col-range">{{ formatRange(row.minScore, row.maxScore) }}</td>
                <td class="col-score">
                  <span v-if="row.suggestedScore == null" class="status-text pending">待补评</span>
                  <template v-else>{{ formatScore(row.suggestedScore) }}</template>
                  <small v-if="row.scoreStatus === 'no_evidence_zero'" class="zero-reason">未检出有效证据</small>
                </td>
                <td class="col-score">{{ formatScore(row.finalScore) }}</td>
                <td class="col-status">
                  <span class="status-text" :class="row.isManualScored ? 'confirmed' : 'pending'">
                    {{ row.isManualScored ? '已确认' : '未评分' }}
                  </span>
                </td>
                <td class="col-risk">
                  <span class="risk-tag" :class="`risk-${row.riskStatus || 'unchecked'}`">
                    {{ row.riskLabel || '未核实' }}
                  </span>
                </td>
              </tr>
            </template>
          </template>
          <tr v-if="!groupedRows.length">
            <td colspan="6" class="empty-cell">{{ emptyMessage }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'

import {
  filterScoreRows,
  formatScoreDisplay,
  formatScoreRange,
  groupRowsForTable
} from '../../../utils/scoreListBuilder'

const props = defineProps({
  rows: { type: Array, default: () => [] },
  filter: { type: String, default: 'all' },
  keyword: { type: String, default: '' },
  activeScoreItemId: { type: Number, default: null }
})

defineEmits(['update:filter', 'update:keyword', 'select-row'])

const scrollRef = ref(null)

const filteredRows = computed(() =>
  filterScoreRows(props.rows, { filter: props.filter, keyword: props.keyword })
)
const groupedRows = computed(() => groupRowsForTable(filteredRows.value))

const improvementFailedCount = computed(
  () => (props.rows || []).filter((row) => row.improvementFailed).length
)

const filterOptions = computed(() => {
  const all = props.rows || []
  return [
    { value: 'all', label: '全部评分项', count: all.length },
    { value: 'no_evidence_zero', label: '无有效证据计 0 分', count: all.filter(row => row.scoreStatus === 'no_evidence_zero').length },
    { value: 'ai_pending', label: 'AI 待补评', count: all.filter(row => row.suggestedScore == null).length },
    {
      value: 'improvement_failed',
      label: '补强模型可重试',
      count: improvementFailedCount.value
    },
    { value: 'pending', label: '未人工评分', count: all.filter((row) => !row.isManualScored).length },
    { value: 'scored', label: '已人工评分', count: all.filter((row) => row.isManualScored).length },
    { value: 'need_review', label: '需要重点复核', count: all.filter((row) => row.needReview).length }
  ].filter(item => item.count || item.value === props.filter || !['no_evidence_zero', 'ai_pending'].includes(item.value))
})

const emptyMessage = computed(() => {
  if (props.filter === 'improvement_failed' && improvementFailedCount.value === 0) {
    return '当前文件没有需要重试补强模型的评分项'
  }
  return '当前筛选条件下没有评分项'
})

function formatScore(value) {
  return formatScoreDisplay(value)
}

function formatRange(minScore, maxScore) {
  return formatScoreRange(minScore, maxScore)
}

function getScrollTop() {
  return scrollRef.value?.scrollTop || 0
}

function setScrollTop(value) {
  if (scrollRef.value) {
    scrollRef.value.scrollTop = value || 0
  }
}

defineExpose({ getScrollTop, setScrollTop, scrollRef })
</script>

<style scoped>
.score-list {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  background: #fff;
  border: 1px solid #e8e8ed;
  border-radius: 12px;
  overflow: hidden;
}

.list-toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid #ececf0;
  flex-shrink: 0;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.filter-chip {
  border: 1px solid #d2d2d7;
  background: #fff;
  border-radius: 999px;
  padding: 6px 12px;
  font-size: 13px;
  color: #1d1d1f;
  cursor: pointer;
}

.filter-chip.active {
  border-color: #0071e3;
  background: #eef5ff;
  color: #0071e3;
}

.filter-chip.danger.active {
  border-color: #f04438;
  background: #fef3f2;
  color: #b42318;
}

.filter-chip.danger.active .count {
  color: #d92d20;
}

.count {
  margin-left: 6px;
  color: #86868b;
}

.improvement-fail-tag {
  display: inline-block;
  margin-left: 8px;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  vertical-align: middle;
  color: #b42318;
  background: #fef3f2;
  border: 1px solid #fecdca;
  white-space: nowrap;
}

.improvement-fail-tag.retained { color: #935d00; background: #fff8eb; border-color: #f0d9a8; }
.zero-reason { color: #935d00; display: block; margin-top: 3px; }

.search-input {
  width: 320px;
  flex-shrink: 0;
}

.list-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.score-table {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}

.score-table th,
.score-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #f0f0f3;
  text-align: left;
  font-size: 14px;
  vertical-align: top;
}

.score-table thead th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #fafafa;
  color: #6e6e73;
  font-weight: 600;
}

.col-content {
  width: 38%;
}

.col-range,
.col-score,
.col-status {
  width: 10%;
}

.col-risk {
  width: 22%;
}

.group-row td {
  background: #f7f7f8;
  font-weight: 650;
  color: #1d1d1f;
}

.factor-row td {
  padding-left: 28px;
  background: #fbfbfc;
  font-weight: 600;
  color: #3a3a3c;
}

.item-row {
  cursor: pointer;
}

.item-row:hover {
  background: #f5f9ff;
}

.item-row.active {
  background: #eaf3ff;
  box-shadow: inset 3px 0 0 #0071e3;
}

.content-title {
  color: #1d1d1f;
  font-weight: 500;
  padding-left: 36px;
}

.content-sub {
  margin-top: 4px;
  padding-left: 36px;
  color: #86868b;
  font-size: 12px;
  line-height: 1.4;
}

.status-text.confirmed {
  color: #248a3d;
}

.status-text.pending {
  color: #b25000;
}

.risk-tag {
  display: inline-block;
  max-width: 100%;
  padding: 2px 8px;
  border-radius: 6px;
  border: 1px solid transparent;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.45;
  white-space: normal;
  word-break: keep-all;
  overflow: visible;
  text-overflow: clip;
}

.risk-tag.risk-unchecked,
.risk-tag.risk-pending,
.risk-tag.risk-none {
  color: #9a6700;
  background: #fff8eb;
  border-color: #f0d9a8;
}

.risk-tag.risk-ignored {
  color: #1f7a3a;
  background: #eef8f0;
  border-color: #b7dfc2;
}

.risk-tag.risk-confirmed,
.risk-tag.risk-confirmed_risk {
  color: #b54708;
  background: #fff1eb;
  border-color: #f0c2a8;
}

.muted,
.empty-cell {
  color: #86868b;
}

.empty-cell {
  text-align: center;
  padding: 28px 12px;
}
</style>
