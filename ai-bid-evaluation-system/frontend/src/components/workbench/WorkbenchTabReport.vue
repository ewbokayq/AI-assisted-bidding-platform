<template>
  <div class="tab-report" v-loading="loading">
    <EvaluationHistoryPanel />

    <el-alert
      v-if="wb?.isViewingHistory"
      title="评标报告与「一键AI评标」「评分结果预览」共享同一历史评标执行绑定。"
      type="info"
      show-icon
      :closable="false"
      class="report-alert"
    />

    <el-empty
      v-if="!wb?.viewHistoryRunId && !loading"
      description="请先选择一条历史评标组合，再查看对应评标报告"
    >
      <el-button type="primary" @click="wb?.goToEvaluationTab?.()">前往一键AI评标</el-button>
    </el-empty>

    <template v-else-if="wb?.viewHistoryRunId">
      <div class="report-toolbar">
        <div class="report-toolbar-title">
          <h2>AI辅助评标综合报告</h2>
          <p>{{ projectName }}</p>
        </div>
        <div class="report-toolbar-actions">
          <el-button :loading="generating" type="primary" plain @click="ensureReport(true)">
            {{ reportStatus === 'completed' ? '重新生成分析' : '生成报告分析' }}
          </el-button>
          <el-button
            class="export-btn"
            type="primary"
            :loading="wb?.excelExporting"
            :disabled="!canExport"
            @click="wb?.handleExportExcel?.()"
          >
            导出Excel评分表
          </el-button>
          <el-button
            class="export-btn"
            type="success"
            :loading="wb?.wordExporting"
            :disabled="!canExport"
            @click="wb?.handleExportWord?.()"
          >
            导出Word评标报告
          </el-button>
          <el-button :loading="loading" @click="reload">刷新</el-button>
        </div>
      </div>

      <el-alert
        v-if="statusBanner"
        :title="statusBanner"
        :type="statusBannerType"
        show-icon
        :closable="false"
        class="report-alert"
      />

      <template v-if="deterministic">
        <el-alert
          v-if="deterministic.integrity?.is_complete === false"
          type="warning"
          show-icon
          :closable="false"
          class="report-alert"
          title="评分尚不完整"
        >
          <span v-if="summary.failed_item_count">评分失败 {{ summary.failed_item_count }} 项。</span>
          <span v-if="summary.pending_item_count">待补评 {{ summary.pending_item_count }} 项。</span>
          得分和满分仅统计已评分项。
        </el-alert>
        <section class="report-hero card-block">
          <div class="hero-metrics">
            <div class="metric">
              <div class="metric-label">AI评标得分</div>
              <div class="metric-value">{{ summary.scored_item_count === 0 ? '待复核' : (summary.ai_total ?? '-') }}</div>
            </div>
            <div class="metric">
              <div class="metric-label">满分</div>
              <div class="metric-value">{{ summary.scored_item_count === 0 ? '-' : (summary.max_total ?? '-') }}</div>
            </div>
            <div class="metric">
              <div class="metric-label">得分率</div>
              <div class="metric-value">{{ formatRate(summary.score_rate) }}</div>
            </div>
            <div class="metric">
              <div class="metric-label">重点改进项</div>
              <div class="metric-value">{{ summary.focus_improvement_count ?? 0 }}</div>
            </div>
          </div>
          <p v-if="summary.no_evidence_count" class="hero-summary">
            有 {{ summary.no_evidence_count }} 项因未检出有效证据按 0 分计入得分，请核对投标原文及附件。
          </p>
          <div class="hero-meta">
            <div>招标文件：{{ joinNames(meta.tender_filenames) }}</div>
            <div>投标文件：{{ joinNames(meta.bid_filenames) }}</div>
            <div>评标模型：{{ meta.models?.llm || '-' }}</div>
            <div>执行编号：{{ meta.display_no || meta.history_run_id || '-' }}</div>
            <div>评标时间：{{ meta.evaluation_finished_at || meta.evaluation_started_at || '-' }}</div>
            <div>报告生成：{{ report?.generated_at || '-' }}</div>
          </div>
          <p class="hero-summary">{{ overviewText }}</p>
          <p class="hero-disclaimer">{{ meta.disclaimer }}</p>
        </section>

        <section class="card-block">
          <h3>各评审维度得分</h3>
          <div v-if="!(deterministic.dimensions || []).length" class="muted">暂无维度数据</div>
          <div v-for="dim in deterministic.dimensions || []" :key="dim.name" class="dim-row">
            <div class="dim-head">
              <strong>{{ dim.name }}</strong>
              <span>{{ dim.ai_score }} / {{ dim.max_score }}（失分 {{ dim.loss }}）</span>
            </div>
            <el-progress
              :percentage="Number(dim.score_rate || 0)"
              :stroke-width="12"
              :format="() => formatRate(dim.score_rate)"
            />
            <p v-if="dim.analysis" class="dim-analysis">{{ dim.analysis }}</p>
          </div>
        </section>

        <section class="card-block">
          <div class="section-head">
            <h3>主要失分问题</h3>
            <el-button v-if="hiddenIssues > 0" link type="primary" @click="showAllIssues = !showAllIssues">
              {{ showAllIssues ? '收起' : `展开全部（+${hiddenIssues}）` }}
            </el-button>
          </div>
          <el-table :data="visibleIssues" border stripe size="small" empty-text="暂无显著失分项">
            <el-table-column prop="index" label="#" width="50" />
            <el-table-column prop="dimension" label="维度" min-width="120" />
            <el-table-column prop="item_name" label="评分项" min-width="160" />
            <el-table-column prop="max_score" label="满分" width="80" />
            <el-table-column prop="ai_score" label="AI得分" width="90" />
            <el-table-column prop="loss" label="失分" width="80" />
            <el-table-column prop="main_reason" label="主要失分原因" min-width="260" />
          </el-table>
        </section>

        <section class="card-block">
          <h3>逐项补强建议（{{ deterministic.improvement_priorities?.length || 0 }} 项）</h3>
          <el-table
            :data="deterministic.improvement_priorities || []"
            border
            stripe
            size="small"
            empty-text="暂无改进建议"
          >
            <el-table-column prop="priority" label="优先级" width="80" />
            <el-table-column prop="dimension" label="维度" min-width="120" />
            <el-table-column prop="item_name" label="评分项" min-width="160" />
            <el-table-column prop="problem" label="评审情况" min-width="200" />
            <el-table-column prop="actions" label="建议措施" min-width="260" />
            <el-table-column prop="loss" label="失分" width="80">
              <template #default="{ row }">{{ row.loss ?? '待复核' }}</template>
            </el-table-column>
            <el-table-column prop="suggestion_status" label="补强状态" min-width="140">
              <template #default="{ row }">{{ row.suggestion_status_label || row.suggestion_status }}</template>
            </el-table-column>
          </el-table>
        </section>

        <section class="card-block">
          <h3>综合评价与后续建议</h3>
          <p><strong>整体表现：</strong>{{ assessment.overall_performance || '—' }}</p>
          <p><strong>主要短板：</strong>{{ assessment.key_gaps || '—' }}</p>
          <p><strong>后续重点：</strong>{{ assessment.next_focus || '—' }}</p>
          <ul v-if="(narrative.strengths || []).length">
            <li v-for="(item, idx) in narrative.strengths" :key="`s-${idx}`">优势：{{ item }}</li>
          </ul>
          <ul v-if="(narrative.weaknesses || []).length">
            <li v-for="(item, idx) in narrative.weaknesses" :key="`w-${idx}`">不足：{{ item }}</li>
          </ul>
          <p class="hero-disclaimer">{{ narrative.closing_note || meta.disclaimer }}</p>
        </section>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import EvaluationHistoryPanel from './EvaluationHistoryPanel.vue'
import { generateEvaluationReport, getEvaluationReport } from '../../api/evaluationReport'

const wb = inject('wb')
const loading = ref(false)
const generating = ref(false)
const payload = ref(null)
const showAllIssues = ref(false)
let loadSeq = 0

const report = computed(() => payload.value?.report || null)
const deterministic = computed(() => report.value?.deterministic || null)
const narrative = computed(() => report.value?.narrative || {})
const assessment = computed(() => narrative.value?.overall_assessment || {})
const summary = computed(() => deterministic.value?.score_summary || {})
const meta = computed(() => deterministic.value?.report_metadata || {})
const reportStatus = computed(() => payload.value?.status || report.value?.status || '')
const projectName = computed(() => meta.value.project_name || wb?.project?.project_name || '')
const canExport = computed(() => Boolean(wb?.viewHistoryRunId && deterministic.value))

const overviewText = computed(() => {
  return (
    narrative.value.overview_summary ||
    report.value?.message ||
    payload.value?.message ||
    '报告分析尚未生成。可先查看上方确定性评分统计，再点击生成报告分析。'
  )
})

const statusBanner = computed(() => {
  if (reportStatus.value === 'generating') return '报告分析生成中，请稍后刷新。'
  if (reportStatus.value === 'failed') return report.value?.message || '报告分析生成失败，可重试。'
  if (reportStatus.value === 'pending') return '评分快照已就绪，报告文字分析尚未生成。'
  if (reportStatus.value === 'missing_scores') return payload.value?.message || '缺少评分快照。'
  if (deterministic.value?.integrity?.is_complete === false) return ''
  const notes = deterministic.value?.integrity?.notes || []
  return notes[0] || ''
})

const statusBannerType = computed(() => {
  if (reportStatus.value === 'failed' || reportStatus.value === 'missing_scores') return 'error'
  if (reportStatus.value === 'generating' || reportStatus.value === 'pending') return 'warning'
  return 'info'
})

const visibleIssues = computed(() => {
  const all = deterministic.value?.major_issues || []
  if (showAllIssues.value) return all
  return all.slice(0, 5)
})
const hiddenIssues = computed(() => Math.max(0, (deterministic.value?.major_issues || []).length - 5))

const joinNames = (list) => ((list || []).filter(Boolean).join('、') || '-')
const formatRate = (value) => (value == null || value === '' ? '-' : `${value}%`)

const reload = async () => {
  const historyRunId = wb?.viewHistoryRunId
  if (!historyRunId) {
    payload.value = null
    return
  }
  const seq = ++loadSeq
  loading.value = true
  try {
    const result = await getEvaluationReport(wb.projectId, historyRunId, { silent: true })
    if (seq !== loadSeq) return
    payload.value = result.data || null
  } catch (error) {
    if (seq !== loadSeq) return
    payload.value = null
    ElMessage.error(error?.message || '加载评标报告失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const ensureReport = async (force = false) => {
  const historyRunId = wb?.viewHistoryRunId
  if (!historyRunId) return
  generating.value = true
  try {
    const result = await generateEvaluationReport(wb.projectId, historyRunId, { force, silent: true })
    payload.value = result.data || null
    if (result.data?.status === 'completed') {
      ElMessage.success('报告分析已生成')
    } else if (result.data?.status === 'generating') {
      ElMessage.info('报告正在生成中')
    } else if (result.data?.status === 'failed') {
      ElMessage.error(result.data?.report?.message || '报告生成失败')
    }
  } catch (error) {
    ElMessage.error(error?.message || '生成评标报告失败')
  } finally {
    generating.value = false
  }
}

watch(
  () => [wb?.activeTab, wb?.viewHistoryRunId],
  async ([tab, runId]) => {
    if (tab !== 'report') return
    if (!runId) {
      payload.value = null
      return
    }
    await reload()
    if (payload.value?.status === 'pending') {
      // Auto-generate narrative once when opening report with ready scores.
      await ensureReport(false)
    }
  },
  { immediate: true }
)
</script>

<style scoped>
.tab-report {
  padding: 0 4px 28px;
}

.report-alert {
  margin: 12px 0;
}

.report-toolbar {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin: 8px 0 16px;
  flex-wrap: wrap;
}

.report-toolbar-title h2 {
  margin: 0;
  font-size: 22px;
  color: #1f4e79;
}

.report-toolbar-title p {
  margin: 6px 0 0;
  color: #6e6e73;
}

.report-toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.card-block {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 14px;
  padding: 18px 20px;
  margin-bottom: 16px;
}

.card-block h3 {
  margin: 0 0 12px;
  font-size: 16px;
  color: #1d1d1f;
}

.report-hero .hero-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.metric {
  background: #f5f8fc;
  border-radius: 12px;
  padding: 12px 14px;
}

.metric-label {
  color: #6e6e73;
  font-size: 12px;
}

.metric-value {
  margin-top: 6px;
  font-size: 24px;
  font-weight: 700;
  color: #1f4e79;
}

.hero-meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 16px;
  color: #424245;
  font-size: 13px;
  margin-bottom: 12px;
}

.hero-summary {
  margin: 0 0 8px;
  line-height: 1.7;
  color: #1d1d1f;
}

.hero-disclaimer,
.muted {
  color: #8a8a8e;
  font-size: 12px;
  line-height: 1.6;
}

.dim-row {
  margin-bottom: 14px;
}

.dim-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
  font-size: 13px;
}

.dim-analysis {
  margin: 6px 0 0;
  color: #424245;
  font-size: 13px;
}

.section-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.section-head h3 {
  margin: 0;
}

@media (max-width: 960px) {
  .report-hero .hero-metrics,
  .hero-meta {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
