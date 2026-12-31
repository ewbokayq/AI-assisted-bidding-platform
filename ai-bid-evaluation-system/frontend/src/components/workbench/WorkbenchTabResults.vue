<template>
  <div class="tab-results" v-loading="isLoading">
    <EvaluationHistoryPanel />

    <el-alert
      v-if="wb?.isViewingHistory"
      title="当前展示的是选中历史执行记录的完整评分快照。再次点击同一条可取消选中；切换其他模型执行会同步切换下方评分内容。"
      type="info"
      show-icon
      :closable="false"
      class="history-hint"
    />

    <el-empty
      v-if="showEmptyState && !isLoading"
      :description="emptyDescription"
    >
      <el-button
        v-if="!wb?.isViewingHistory"
        type="primary"
        @click="wb?.goToEvaluationTab?.()"
      >
        前往一键AI评标
      </el-button>
    </el-empty>

    <template v-else-if="wb?.isViewingHistory && hasScoreTree">
      <el-alert
        v-if="statusMessage && workbenchStatus !== 'completed'"
        :title="statusMessage"
        :type="statusAlertType"
        show-icon
        :closable="false"
        class="alert-block"
      />

      <el-alert
        v-if="workbenchStatus === 'completed'"
        title="AI评分仅作为辅助建议，不能替代评标专家最终结论。请结合右侧证据原文进行人工确认。"
        type="warning"
        show-icon
        :closable="false"
        class="alert-block"
      />

      <ResultsAspectOverview
        :sections="aspectSections"
        :active-tender-file-id="activeTenderFileId"
        @select-aspect="handleSelectAspect"
      >
        <template #actions>
          <el-button
            class="export-btn"
            type="primary"
            :disabled="!wb?.viewHistoryRunId"
            @click="wb?.openReportFromResults?.()"
          >
            查询评标报告
          </el-button>
          <el-button class="export-btn" :loading="isLoading" @click="reloadResults">
            刷新
          </el-button>
        </template>
      </ResultsAspectOverview>

      <div class="workbench-main" :class="{ 'with-drawer': detailVisible }">
        <ResultsScoreList
          ref="scoreListRef"
          v-model:filter="listFilter"
          v-model:keyword="listKeyword"
          :rows="activeRows"
          :active-score-item-id="activeScoreItemId"
          @select-row="handleSelectRow"
        />
      </div>

      <ResultsScoreDetailDrawer
        ref="detailDrawerRef"
        :visible="detailVisible"
        :loading="detailLoading"
        :saving="saving"
        :risk-saving="riskSaving"
        :row="activeRow"
        :detail="currentDetail"
        :evidences="currentEvidences"
        :current-index="activeNavIndex"
        :total-count="navigableRows.length"
        :has-prev="activeNavIndex > 0"
        :has-next="activeNavIndex >= 0 && activeNavIndex < navigableRows.length - 1"
        :project-id="wb?.projectId"
        :history-run-id="wb?.selectedHistoryRunId"
        :default-improvement-model-id="defaultImprovementModelId"
        :scoring-model-label="scoringModelLabel"
        @close="handleDrawerClosed"
        @prev="goPrev"
        @next="goNext"
        @save="handleSave"
        @save-risk="handleSaveRisk"
        @open-source="openEvidenceSource"
        @dirty-change="(value) => { detailDirty = value }"
      />
    </template>

    <el-dialog
      v-model="evidenceDialogVisible"
      width="70%"
      title="证据原文"
      destroy-on-close
      :lock-scroll="false"
      @closed="releasePageScroll"
    >
      <div class="evidence-dialog-meta" v-if="selectedEvidenceMeta">
        <div><b>来源文件：</b>{{ selectedEvidenceMeta.filename }}</div>
        <div v-if="selectedEvidenceMeta.location"><b>位置：</b>{{ selectedEvidenceMeta.location }}</div>
      </div>
      <pre class="evidence-full">{{ selectedEvidenceFullText }}</pre>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, inject, nextTick, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  confirmHistoryManualScore,
  getEvaluationHistoryScoreItem
} from '../../api/evaluationHistory'
import { buildAspectSections, filterScoreRows } from '../../utils/scoreListBuilder'
import EvaluationHistoryPanel from './EvaluationHistoryPanel.vue'
import ResultsAspectOverview from './results/ResultsAspectOverview.vue'
import ResultsScoreDetailDrawer from './results/ResultsScoreDetailDrawer.vue'
import ResultsScoreList from './results/ResultsScoreList.vue'

const wb = inject('wb', null)

const activeTenderFileId = ref(null)
const listFilter = ref('all')
const listKeyword = ref('')
const activeScoreItemId = ref(null)
const detailVisible = ref(false)
const detailLoading = ref(false)
const saving = ref(false)
const riskSaving = ref(false)
const detailDirty = ref(false)
const currentDetail = ref(null)
const currentEvidences = ref([])
const evidenceDialogVisible = ref(false)
const selectedEvidenceFullText = ref('')
const selectedEvidenceMeta = ref(null)
const scoreListRef = ref(null)
const detailDrawerRef = ref(null)
const savedScrollTop = ref(0)

function readWorkbenchData() {
  if (!wb) return null
  const data = wb.reviewWorkbench
  if (data == null) return null
  if (typeof data === 'object' && 'value' in data && !('score_tree' in data)) {
    return data.value ?? null
  }
  return data
}

const historyRun = computed(() => wb?.selectedHistorySummary || null)
const scoringModelLabel = computed(
  () => historyRun.value?.models?.llm || historyRun.value?.title || ''
)
const defaultImprovementModelId = computed(
  () => historyRun.value?.models?.llm_model_id || ''
)
const historyTenderFiles = computed(() => {
  const ids = historyRun.value?.tender_file_ids || []
  const names = historyRun.value?.tender_filenames || []
  return ids.map((id, index) => ({
    id: Number(id),
    original_filename: names[index] || `file-${id}`,
    filename: names[index] || `file-${id}`
  }))
})
const historyTenderFileIds = computed(() =>
  (historyRun.value?.tender_file_ids || []).map((id) => Number(id))
)

const workbenchData = computed(() => readWorkbenchData())
const workbenchStatus = computed(() => wb?.reviewWorkbenchStatus || 'no_selection')
const scoreTree = computed(() => workbenchData.value?.score_tree || [])
const manualStats = computed(() => workbenchData.value?.manual_score_stats || null)
const isLoading = computed(() => Boolean(wb?.scoreResultsLoading))
const hasScoreTree = computed(
  () => workbenchStatus.value === 'completed' && scoreTree.value.length > 0
)

const aspectSections = computed(() =>
  buildAspectSections({
    tenderFiles: historyTenderFiles.value,
    selectedTenderFileIds: historyTenderFileIds.value,
    scoreTree: scoreTree.value,
    manualStats: manualStats.value
  })
)

const activeSection = computed(
  () =>
    aspectSections.value.find((item) => item.tenderFileId === activeTenderFileId.value)
    || aspectSections.value[0]
    || null
)
const improvementFailureMap = computed(() => {
  const raw = wb?.improvementFailureByItemId
  if (raw == null) return {}
  if (typeof raw === 'object' && 'value' in raw && !Array.isArray(raw)) {
    return raw.value || {}
  }
  return raw || {}
})

const activeRows = computed(() => {
  const rows = activeSection.value?.rows || []
  const map = improvementFailureMap.value || {}
  return rows.map((row) => {
    const fail = map[row.scoreItemId] || map[String(row.scoreItemId)] || null
    return {
      ...row,
      improvementFailed: Boolean(fail),
      hasRuleSuggestion: fail?.generation_source === 'rule_fallback',
      retainedSuggestion: Boolean(fail?.has_completed_content),
      improvementFailureReason: fail?.error_message || fail?.error || '',
      improvementFailureCategory: fail?.error_category_label || fail?.error_category || ''
    }
  })
})
const navigableRows = computed(() =>
  filterScoreRows(activeRows.value, { filter: listFilter.value, keyword: listKeyword.value })
)
const activeRow = computed(
  () => activeRows.value.find((row) => row.scoreItemId === activeScoreItemId.value) || null
)
const activeNavIndex = computed(() =>
  navigableRows.value.findIndex((row) => row.scoreItemId === activeScoreItemId.value)
)

const statusMessage = computed(() => {
  if (workbenchStatus.value === 'completed') return ''
  return wb?.reviewWorkbenchMessage || workbenchData.value?.message || ''
})
const statusAlertType = computed(() => {
  if (workbenchStatus.value === 'running') return 'info'
  if (workbenchStatus.value === 'failed') return 'error'
  if (workbenchStatus.value === 'not_started') return 'warning'
  return 'info'
})
const showEmptyState = computed(() => {
  if (!wb?.isViewingHistory) return true
  return workbenchStatus.value !== 'completed' || !hasScoreTree.value
})
const emptyDescription = computed(() => {
  if (!wb?.isViewingHistory) {
    return '请选择上方历史评标组合中的模型记录，查看对应评分结果。'
  }
  if (workbenchStatus.value === 'missing' || workbenchStatus.value === 'failed') {
    return statusMessage.value || '该历史评标缺少可用的评分结果快照。'
  }
  return '暂无评分结果'
})

function releasePageScroll() {
  detailDrawerRef.value?.releaseBodyScrollLock?.()
  const hasOpenOverlay = Boolean(
    document.querySelector('.el-overlay:not([style*="display: none"])')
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

watch(
  aspectSections,
  (sections) => {
    if (!sections.length) {
      activeTenderFileId.value = null
      return
    }
    if (!sections.some((item) => item.tenderFileId === activeTenderFileId.value)) {
      activeTenderFileId.value = sections[0].tenderFileId
    }
  },
  { immediate: true }
)

watch(
  () => {
    const id = wb?.selectedHistoryRunId
    return id == null || id === '' ? null : Number(id)
  },
  (nextId, prevId) => {
    // Only close when the history run identity actually changes.
    // Do NOT close on reviewWorkbench / selection_hash / status refresh after risk verify
    // or manual save — those used to rebuild a new [id,status,hash] array every reload
    // and falsely clear detailVisible even when the same history run stayed selected.
    if (Object.is(nextId, prevId)) return
    detailVisible.value = false
    activeScoreItemId.value = null
    currentDetail.value = null
    currentEvidences.value = []
    detailDirty.value = false
    evidenceDialogVisible.value = false
    listFilter.value = 'all'
    listKeyword.value = ''
    nextTick(() => releasePageScroll())
  }
)

// This tab stays mounted during launch. Wait until results are actually visible.
watch(
  () => wb.activeTab === 'results' ? wb.selectedHistoryRunId : null,
  id => { if (id) wb.loadImprovementFailureMap(id, { silent: true }) },
  { immediate: true }
)

function handleSelectAspect(fileId) {
  if (detailDirty.value) {
    ElMessageBox.confirm('切换评分方面将关闭当前详情，未保存修改会丢失。是否继续？', '未保存修改', {
      type: 'warning',
      confirmButtonText: '继续切换',
      cancelButtonText: '取消'
    })
      .then(() => {
        activeTenderFileId.value = fileId
        closeDetail({ force: true })
      })
      .catch(() => {})
    return
  }
  activeTenderFileId.value = fileId
  closeDetail({ force: true })
}

async function handleSelectRow(row, { preserveScroll = true } = {}) {
  if (!row?.scoreItemId) return
  if (
    detailDirty.value
    && activeScoreItemId.value
    && activeScoreItemId.value !== row.scoreItemId
  ) {
    try {
      await ElMessageBox.confirm('当前人工评分尚未保存，切换后将丢失未保存修改。是否继续？', '未保存修改', {
        type: 'warning',
        confirmButtonText: '放弃修改',
        cancelButtonText: '继续编辑'
      })
    } catch {
      return
    }
  }

  if (preserveScroll && scoreListRef.value) {
    savedScrollTop.value = scoreListRef.value.getScrollTop()
  }

  activeScoreItemId.value = row.scoreItemId
  detailVisible.value = true
  detailLoading.value = true
  currentDetail.value = null
  currentEvidences.value = []
  detailDirty.value = false

  try {
    if (!wb?.isViewingHistory || !wb?.selectedHistoryRunId) {
      ElMessage.warning('请先选择上方历史评标记录')
      return
    }
    const result = await getEvaluationHistoryScoreItem(
      wb.projectId,
      wb.selectedHistoryRunId,
      row.scoreItemId
    )
    const data = result?.data || {}
    currentDetail.value = data
    currentEvidences.value = Array.isArray(data.evidences) ? data.evidences : []
  } catch (error) {
    console.error('加载评分项详情失败', error)
    ElMessage.warning('加载评分项证据失败，请稍后重试')
  } finally {
    detailLoading.value = false
    await nextTick()
    if (preserveScroll && scoreListRef.value) {
      scoreListRef.value.setScrollTop(savedScrollTop.value)
    }
  }
}

function handleDrawerClosed() {
  detailVisible.value = false
  detailDirty.value = false
  restoreScroll()
  nextTick(() => releasePageScroll())
}

function closeDetail({ force = false } = {}) {
  if (!force && detailDirty.value) {
    ElMessageBox.confirm('当前人工评分尚未保存，关闭将丢失未保存修改。是否继续？', '未保存修改', {
      type: 'warning',
      confirmButtonText: '放弃修改',
      cancelButtonText: '继续编辑'
    })
      .then(() => {
        detailVisible.value = false
        detailDirty.value = false
        restoreScroll()
        nextTick(() => releasePageScroll())
      })
      .catch(() => {})
    return
  }
  detailVisible.value = false
  detailDirty.value = false
  restoreScroll()
  nextTick(() => releasePageScroll())
}

function restoreScroll() {
  nextTick(() => {
    if (scoreListRef.value) {
      scoreListRef.value.setScrollTop(savedScrollTop.value)
    }
  })
}

async function goPrev() {
  if (activeNavIndex.value <= 0) return
  const target = navigableRows.value[activeNavIndex.value - 1]
  if (target) await handleSelectRow(target)
}

async function goNext() {
  if (activeNavIndex.value < 0 || activeNavIndex.value >= navigableRows.value.length - 1) return
  const target = navigableRows.value[activeNavIndex.value + 1]
  if (target) await handleSelectRow(target)
}

function applySavedManual(saved) {
  if (!saved) return
  if (currentDetail.value) {
    currentDetail.value = {
      ...currentDetail.value,
      manual_score: saved,
      score_result: {
        ...(currentDetail.value.score_result || {}),
        final_score: saved.is_manual_scored ? saved.final_score : null,
        review_status: saved.review_status,
        reviewer_comment: saved.reviewer_comment
      }
    }
  }
  // Patch risk / manual fields into the in-memory score tree so the list updates
  // even before (or without) a full results reload.
  const scoreItemId = Number(saved.score_item_id || activeScoreItemId.value || 0)
  const data = readWorkbenchData()
  if (!scoreItemId || !data?.score_tree) return
  const walk = (nodes) => {
    for (const node of nodes || []) {
      if (Number(node.score_item_id) === scoreItemId) {
        if (saved.risk_verify_status) {
          node.risk_verify_status = saved.risk_verify_status
        }
        if (saved.reviewer_comment != null) {
          node.reviewer_comment = saved.reviewer_comment
        }
        if (saved.evidence_verify_status) {
          node.evidence_verify_status = saved.evidence_verify_status
        }
        if (saved.version != null) {
          node.manual_score_version = saved.version
        }
        if (saved.is_manual_scored) {
          // Keep numeric 0; overview stats prefer saved manual score over AI suggested.
          node.is_manual_scored = true
          node.ai_score_result = {
            ...(node.ai_score_result && typeof node.ai_score_result === 'object'
              ? node.ai_score_result
              : {}),
            final_score: saved.final_score,
            review_status: saved.review_status,
            reviewer_comment: saved.reviewer_comment
          }
        }
        return true
      }
      if (node.children?.length && walk(node.children)) return true
    }
    return false
  }
  if (walk(data.score_tree) && wb) {
    // Trigger computed rebuild without changing history selection identity.
    wb.reviewWorkbench = { ...data }
  }
}

async function handleSave({ goNext = false, payload = null, invalid = false, message = '' } = {}) {
  if (invalid) {
    ElMessage.warning(message || '请先完成人工评分')
    return
  }
  if (!activeScoreItemId.value || !wb?.selectedHistoryRunId) return
  saving.value = true
  try {
    const result = await confirmHistoryManualScore(
      wb.projectId,
      wb.selectedHistoryRunId,
      activeScoreItemId.value,
      payload
    )
    const saved = result?.data || null
    ElMessage.success('人工评分已保存')
    detailDirty.value = false
    applySavedManual(saved)
    await reloadResults({ keepDetail: true })
    if (goNext) {
      const nextPending = findNextPendingRow(activeScoreItemId.value)
      if (nextPending) {
        await handleSelectRow(nextPending)
      } else {
        ElMessage.success('本评分方面的人工评分已全部完成')
      }
    } else if (detailDrawerRef.value?.syncFormFromDetail) {
      await nextTick()
      detailDrawerRef.value.syncFormFromDetail()
    }
  } catch (error) {
    const msg = error?.response?.data?.message || error?.message || '保存人工评分失败'
    ElMessage.error(msg)
  } finally {
    saving.value = false
    nextTick(() => {
      if (!detailVisible.value) releasePageScroll()
    })
  }
}

async function handleSaveRisk({ decision, payload, onSuccess } = {}) {
  if (!activeScoreItemId.value || !wb?.selectedHistoryRunId) return
  const keepScoreItemId = activeScoreItemId.value
  riskSaving.value = true
  try {
    const result = await confirmHistoryManualScore(
      wb.projectId,
      wb.selectedHistoryRunId,
      keepScoreItemId,
      payload
    )
    const saved = result?.data || null
    applySavedManual(saved)
    // Refresh list risk labels, but keep the same score item drawer open.
    detailVisible.value = true
    activeScoreItemId.value = keepScoreItemId
    await reloadResults({ keepDetail: true })
    detailVisible.value = true
    activeScoreItemId.value = keepScoreItemId
    await nextTick()
    // Do not syncFormFromDetail here: it would overwrite unsaved manual score/comment
    // typed in the drawer. onSuccess updates only risk-related form fields.
    onSuccess?.(saved)
    ElMessage.success(decision === 'ignored' ? '已忽略该风险' : '已确认风险存在')
  } catch (error) {
    const msg = error?.response?.data?.message || error?.message || '风险核实保存失败'
    ElMessage.error(msg)
    // Keep drawer open on failure as well.
    detailVisible.value = true
    if (keepScoreItemId) activeScoreItemId.value = keepScoreItemId
  } finally {
    riskSaving.value = false
  }
}

function findNextPendingRow(currentId) {
  const rows = navigableRows.value
  const start = rows.findIndex((row) => row.scoreItemId === currentId)
  const ordered = start >= 0 ? [...rows.slice(start + 1), ...rows.slice(0, start)] : rows
  // Prefer next unscored item in the current filter view; do not fall back to a scored item.
  return ordered.find((row) => !row.isManualScored) || null
}

async function reloadResults({ keepDetail = false } = {}) {
  const scrollTop = scoreListRef.value?.getScrollTop?.() || 0
  const currentId = activeScoreItemId.value
  const wasDetailVisible = detailVisible.value
  if (wb?.loadScoreResults) {
    await wb.loadScoreResults()
  }
  await nextTick()
  if (scoreListRef.value) {
    scoreListRef.value.setScrollTop(scrollTop)
  }
  if (keepDetail && currentId) {
    activeScoreItemId.value = currentId
    if (wasDetailVisible) {
      detailVisible.value = true
    }
  }
}

function openEvidenceSource(evidence) {
  const text = evidence?.evidence_text || evidence?.content || evidence?.content_preview || '—'
  const path = evidence?.chunk_title_path || evidence?.title_path || ''
  const pageStart = evidence?.page_start
  const pageEnd = evidence?.page_end
  let location = path
  if (pageStart || pageEnd) {
    const pageText =
      pageStart && pageEnd && pageStart !== pageEnd
        ? `页码 ${pageStart}-${pageEnd}`
        : `页码 ${pageStart || pageEnd}`
    location = [path, pageText].filter(Boolean).join(' · ')
  }
  selectedEvidenceMeta.value = {
    filename: evidence?.bid_filename || evidence?.bid_file_name || '—',
    location
  }
  selectedEvidenceFullText.value = text
  evidenceDialogVisible.value = true
}
</script>

<style scoped>
.history-hint,
.alert-block {
  margin: 0 0 8px;
}

.workbench-main {
  margin-top: 8px;
  height: calc(100vh - 340px);
  min-height: 480px;
}

.workbench-main.with-drawer {
  padding-right: 0;
}

.export-btn {
  width: auto;
  margin: 0 !important;
}

.evidence-dialog-meta {
  margin-bottom: 12px;
  font-size: 13px;
  color: #1d1d1f;
  line-height: 1.6;
}

.evidence-full {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.65;
  background: #fafafa;
  border-radius: 8px;
  padding: 12px;
  max-height: 60vh;
  overflow: auto;
}
</style>
