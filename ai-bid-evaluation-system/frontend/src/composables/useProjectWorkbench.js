import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { confirmScoreResult, scoreProject } from '../api/aiScoring'
import { getReviewWorkbench } from '../api/reviewWorkbench'
import { downloadProjectExcel, downloadProjectWord } from '../api/reports'
import { generateChunks, getFileChunks } from '../api/chunks'
import {
  getEvaluationPreflight,
  getEvaluationTask,
  resetEvaluationTask,
  resumeEvaluation,
  saveChunkModes,
  retryEvaluationStep,
  runEvaluation
} from '../api/evaluation'
import {
  getEvaluationHistoryDetail,
  getEvaluationHistoryResults,
  getEvaluationHistoryStepView,
  getHistoryImprovementProgress,
  getHistoryImprovementSuggestion,
  listEvaluationHistory,
  matchEvaluationHistory,
  retryFailedHistoryImprovementSuggestions
} from '../api/evaluationHistory'
import { normalizeModelDisplayName } from '../utils/modelDisplay'
import { openFilePreviewWindow } from '../utils/filePreviewWindow'
import {
  confirmAllOutlineStrategies,
  confirmFileChunkStrategy,
  confirmFileOutlineRules,
  getTaskOutline,
  getTaskOutlineFiles,
  recognizeTaskOutline,
  saveFileOutlineRules
} from '../api/outline'
import { getProjectEvidenceScoped, searchProjectEvidence } from '../api/evidence'
import { deleteFile, getProjectFiles, uploadProjectFile } from '../api/files'
import { getFileTables, getParseResult, parseFile } from '../api/parse'
import { getProject } from '../api/projects'
import {
  extractScoreItems,
  getScoreRuleTreeByProject,
  getScoreRuleTreeByTask
} from '../api/scoreItems'
import {
  extractStructuredRules,
  getFileStructuredRules,
  updateStructuredRule
} from '../api/structuredRules'
import { indexProjectBidChunks, searchProjectVector } from '../api/vector'
import {
  formatApiErrorMessage,
  isRequestCanceled,
  logRequestError
} from '../api/request'
import { validateUploadFile } from '../utils/fileUploadPolicy'
import { extractFriendlyError, toFriendlyError } from '../utils/friendlyError'
import {
  isMeaningfulProgress,
  mergeExecutionProgressViews,
  snapshotExecutionProgress
} from '../utils/evaluationProgress'

const EVALUATION_STALL_MS = 30 * 60 * 1000
const EVALUATION_TERMINAL_STATUSES = new Set([
  'completed',
  'failed',
  'cancelled',
  'pending',
  'not_started',
  'awaiting_confirmation'
])

const EVALUATION_STEP_DESCRIPTIONS = {
  parse_files: '提取正文、表格与文档结构，不识别图片文字。',
  recognize_outline: '识别文档标题体系与章节结构。',
  confirm_outline_strategy: '人工确认标题层级规则与切片粒度。',
  generate_chunks: '按章节和语义切分文档。',
  extract_score_rules: '从招标文件中提取评分细则。',
  vector_index: '将投标文件内容转为可检索语义向量。',
  reranker_search: '筛选最相关的投标证据。',
  ai_score: '根据评分规则和证据生成建议分。',
  generate_report: '导出Excel评分表和Word评标报告。',
  improvement_suggestions: '基于评分规则、证据与AI评分结果，自动生成投标文件补强建议。'
}

const EVALUATION_FLOW_STEPS = [
  '文件解析',
  '文档大纲识别',
  '大纲与切片策略确认',
  '切片',
  '评分规则提取',
  '向量检索',
  'Reranker精排',
  'AI评分',
  'AI投标文件补强建议',
  '报告导出'
]

const EMPTY_EVALUATION_DEMO_STATS = {
  tender_file_count: 0,
  bid_file_count: 0,
  score_item_count: 0,
  evidence_count: 0,
  ai_score_count: 0
}

export function useProjectWorkbench(projectId, options = {}) {
  const router = useRouter()
  const {
    initialTab = 'info',
    onProjectLoadError = null
  } = options || {}
  const activeTab = ref(
    ['info', 'evaluation', 'results', 'report'].includes(String(initialTab || ''))
      ? String(initialTab)
      : 'info'
  )
  const uploadFileType = ref('tender')
  // ElementPlus Upload 的受控文件列表（用于支持一次多文件选择、上传后清空）
  const uploadFileList = ref([])
  const uploading = ref(false)

  const project = ref(null)
  const files = ref([])
  const projectLoading = ref(false)
  const filesLoading = ref(false)
  const parseLoadingMap = ref({})
  const chunkLoadingMap = ref({})
  const scoreItemLoadingMap = ref({})
  const resultDialogVisible = ref(false)
  const parseResult = ref(null)
  const currentPreviewFileId = ref(null)
  const parseResultFileName = ref('')
  const tableValidationDialogVisible = ref(false)
  const tableValidationLoading = ref(false)
  const tableValidationFileName = ref('')
  const tableValidationTables = ref([])
  const parseFilePickDialogVisible = ref(false)
  const parseFilePickTenderFiles = ref([])
  const parseFilePickBidFiles = ref([])
  const outlineConfirmDialogVisible = ref(false)
  const outlineViewReadonly = ref(false)
  const historyStepViewDialogVisible = ref(false)
  const historyStepViewLoading = ref(false)
  const historyStepViewTitle = ref('历史步骤详情')
  const historyStepViewMeta = ref(null)
  const chunkModeDialogVisible = ref(false)
  const chunkModeFiles = ref([])
  const chunkModeSaving = ref(false)
  const chunkModeAutoOpenedKey = ref(null)
  const outlineDialogLoading = ref(false)
  const outlineProfiles = ref([])
  const outlineConfirmFiles = ref([])
  const outlineActiveFileId = ref(null)
  const outlinePendingFiles = ref([])
  const outlineLevelRules = ref([])
  const outlineSelectedChunkLevel = ref(1)
  const outlineEstimationByLevel = ref({})
  const outlineCurrentTaskId = ref(null)
  const outlineTitleFormatOptions = ref([])
  const outlineSelectedPreview = ref(null)
  const outlineRegion3Visible = ref(false)
  const outlineRegion4Visible = ref(false)
  const outlineAutoOpenedKey = ref(null)
  const chunksDialogVisible = ref(false)
  const chunkDetailDialogVisible = ref(false)
  const chunksLoading = ref(false)
  const chunks = ref([])
  const selectedChunk = ref(null)
  const scoreItemsDialogVisible = ref(false)
  const scoreItemsLoading = ref(false)
  const scoreRuleTree = ref([])
  const structuredRulesDialogVisible = ref(false)
  const structuredRulesLoading = ref(false)
  const structuredRules = ref([])
  const structuredRuleEditDialogVisible = ref(false)
  const structuredRuleSaving = ref(false)
  const selectedStructuredRule = ref(null)
  const evidenceSearching = ref(false)
  const vectorIndexing = ref(false)
  const vectorSearching = ref(false)
  const evidenceDialogVisible = ref(false)
  const evidenceDetailDialogVisible = ref(false)
  const evidenceLoading = ref(false)
  const evidenceCandidates = ref([])
  const selectedEvidence = ref(null)
  // 记录“当前正在查看”的证据组合范围（避免打开弹窗后切换组合导致混淆）
  const evidenceViewScope = ref({
    selectionHash: null,
    evaluationTaskId: null,
    tenderFileIds: [],
    bidFileIds: []
  })
  const aiScoringLoading = ref(false)
  const excelExporting = ref(false)
  const wordExporting = ref(false)
  const scoreResultsDialogVisible = ref(false)
  const scoreResultDetailDialogVisible = ref(false)
  const scoreResultsLoading = ref(false)
  const aiScoreResults = ref([])
  const improvementFailureDialogVisible = ref(false)
  const improvementFailureDialogLoading = ref(false)
  const improvementFailureDialog = ref({
    total: 0,
    success_count: 0,
    failed_count: 0,
    pending_count: 0,
    failed_items: [],
    detail_retained: true,
    empty_kind: 'none', // none | legacy_missing
    message: ''
  })
  const improvementDiagnosisDialogVisible = ref(false)
  const improvementDiagnosisDialogLoading = ref(false)
  const improvementDiagnosisDialog = ref({
    title: '完整失败诊断',
    item_name: '',
    score_item_id: null,
    diagnosis: null,
    summary: null,
    fallback_message: '',
    fallback_category_label: '',
    model_label: '',
    prompt_version: '',
    request_id: ''
  })
  const scoreAspectGroups = computed(() => {
    // Partition by tender_file_id so same-named Excel files never merge.
    const groups = new Map()
    for (const item of aiScoreResults.value) {
      const tenderFileId = item.tender_file_id ?? item.file_id
      const name = item.aspect_name || item.category || '待确认评分方面'
      const key = tenderFileId != null ? `file-${tenderFileId}` : `name-${name}`
      if (!groups.has(key)) {
        groups.set(key, {
          id: key,
          tender_file_id: tenderFileId ?? null,
          aspect_id: item.aspect_id || key,
          name,
          items: [],
          itemMaxTotal: 0,
          suggestedTotal: 0
        })
      }
      const group = groups.get(key)
      group.items.push(item)
      group.itemMaxTotal += Number(item.max_score || 0)
      group.suggestedTotal += Number(item.suggested_score || 0)
    }
    return [...groups.values()]
  })
  const scoreRuleAspectSummary = computed(() => {
    const leafCount = (node) => (node.children || []).length
      ? node.children.reduce((sum, child) => sum + leafCount(child), 0)
      : (node.node_type === 'item' ? 1 : 0)
    const aspectMax = (node) => {
      if (node.max_score != null && Number(node.max_score) > 0) return Number(node.max_score)
      return (node.children || []).reduce((sum, child) => sum + aspectMax(child), 0)
    }
    return (scoreRuleTree.value || []).map((node) => ({
      id: node.id,
      tender_file_id: node.tender_file_id || node.source_file_id || node.file_id || null,
      aspect_id: node.aspect_id || node.id,
      name: node.title || node.category || node.label,
      count: leafCount(node),
      max_score: aspectMax(node)
    }))
  })
  const scoreRuleQualityWarnings = computed(() =>
    evaluationTask.value?.steps?.find((step) => step.key === 'extract_score_rules')?.result?.quality_warnings || []
  )
  const reviewWorkbench = ref(null)
  const selectedScoreResult = ref(null)
  const evaluationTask = ref(null)
  const evaluationDemoStats = ref({ ...EMPTY_EVALUATION_DEMO_STATS })
  const evaluationModelSelection = ref({
    selected: {},
    sources: {},
    manual_overrides: {}
  })
  const evaluationModelCatalog = ref({
    categories: [],
    llmUnavailable: false
  })
  const evaluationHistoryItems = ref([])
  const evaluationHistoryLoading = ref(false)
  const evaluationHistoryError = ref('')
  const evaluationHistoryMatch = ref({
    matched: false,
    match_count: 0,
    items: [],
    groups: [],
    llm_summaries: [],
    same_model_config: false,
    different_model_config: false,
    historical_llm_labels: [],
    requested_models: {},
    hint: ''
  })
  const evaluationHistoryGroups = ref([])
  let historyMatchSeq = 0
  const HISTORY_STORAGE_KEY = `evaluation-history-run:${projectId}`
  const selectedHistoryRunId = ref(
    (() => {
      try {
        const raw = sessionStorage.getItem(`evaluation-history-run:${projectId}`)
        return raw ? Number(raw) : null
      } catch {
        return null
      }
    })()
  )
  const historyTaskView = ref(null)
  const activeRunningRuns = ref([])
  let historyLoadSeq = 0
  let historyPollTimer = null
  // Prevent history sync ↔ file/model watchers from looping.
  let historyConfigSyncDepth = 0
  // After user clicks the same history row to deselect, do not auto-rematch that row
  // until the user changes files/models again.
  let suppressHistoryAutoMatch = false
  let historyModelApplySeq = 0
  const historyModelApplyRequest = ref(null)
  const evaluationPreflightLoading = ref(false)
  const evaluationPreflightError = ref('')
  const evaluationStarting = ref(false)
  const evaluationResetting = ref(false)
  const evaluationStuckWarning = ref(false)
  const evaluationLastProgressSignature = ref('')
  const evaluationProgressUnchangedSince = ref(null)
  const selectedTenderFileIds = ref([])
  const selectedBidFileIds = ref([])
  const stepFilePickDialogVisible = ref(false)
  const stepFilePickCandidates = ref([])
  const stepFilePickTitle = ref('')
  let stepFilePickResolver = null
  let evaluationPollTimer = null
  let evaluationPollInFlight = false
  let evaluationRunInFlight = false
  let evaluationPollWarningShown = false
  let evaluationStatusLoadSeq = 0
  let evaluationStatusLoadPromise = null

  const parseResultDialogTitle = computed(() =>
    parseResultFileName.value ? `解析结果 - ${parseResultFileName.value}` : '解析结果'
  )
  const uploadSelectedFiles = computed(() => uploadFileList.value.map((f) => f?.raw).filter(Boolean))
  const isViewingHistory = computed(() => !!selectedHistoryRunId.value)
  const viewingHistoryRunId = computed(() => selectedHistoryRunId.value)
  const activeRunningRunIds = computed(() =>
    (activeRunningRuns.value || [])
      .map((item) => Number(item.history_run_id || item.id || 0))
      .filter(Boolean)
  )
  const liveHistoryRunId = computed(() => {
    const fromTask =
      evaluationTask.value?.history_run_id || evaluationTask.value?.context?.history_run_id
    return fromTask ? Number(fromTask) : null
  })
  const selectedHistorySummary = computed(() => {
    const id = selectedHistoryRunId.value
    if (!id) return null
    const flat = evaluationHistoryItems.value.find((item) => item.history_run_id === id)
    if (flat) return flat
    for (const group of evaluationHistoryGroups.value || []) {
      for (const item of group.runs || []) {
        if (item.history_run_id === id) return item
        const peer = (item.same_config_runs || []).find((row) => row.history_run_id === id)
        if (peer) return peer
      }
    }
    const active = (activeRunningRuns.value || []).find((item) => item.history_run_id === id)
    return active || null
  })
  // Per history_run_id progress snapshots so deselecting history never drops
  // final AI / improvement stats when the live task payload is briefly empty.
  const executionProgressByRunId = ref({})
  const workbenchBoundHistoryRunId = ref(null)
  // Full history detail kept after checkbox deselect so file/model entry shows
  // the same steps/results as the history entry for that execution.
  const boundRunDetail = ref(null)

  const rememberExecutionProgress = (taskLike) => {
    const snap = snapshotExecutionProgress(taskLike)
    const runId = Number(snap?.history_run_id || taskLike?.history_run_id || 0)
    if (!runId) return
    const prev = executionProgressByRunId.value[runId] || null
    const merged = mergeExecutionProgressViews(prev, {
      ...(taskLike || {}),
      ...snap,
      history_run_id: runId
    })
    executionProgressByRunId.value = {
      ...executionProgressByRunId.value,
      [runId]: merged
    }
    workbenchBoundHistoryRunId.value = runId
    // Keep a full bound detail whenever we have steps (history detail or rich live).
    if (Array.isArray(taskLike?.steps) && taskLike.steps.length) {
      const prevDetail =
        Number(boundRunDetail.value?.history_run_id) === runId ? boundRunDetail.value : null
      boundRunDetail.value = mergeExecutionProgressViews(prevDetail, {
        ...taskLike,
        history_run_id: runId,
        is_history: true
      })
    }
  }

  const viewHistoryRunId = computed(() => {
    if (selectedHistoryRunId.value) return Number(selectedHistoryRunId.value)
    if (workbenchBoundHistoryRunId.value) return Number(workbenchBoundHistoryRunId.value)
    if (liveHistoryRunId.value) return Number(liveHistoryRunId.value)
    return null
  })

  const isViewingBoundHistoricalRun = computed(() => {
    const id = viewHistoryRunId.value
    if (!id) return false
    if (selectedHistoryRunId.value) return true
    return Number(boundRunDetail.value?.history_run_id) === Number(id)
  })

  const resolveLiveTaskWithBoundProgress = (liveTask) => {
    if (!liveTask) return boundRunDetail.value
    const liveRunId = Number(
      liveTask.history_run_id || liveTask.context?.history_run_id || workbenchBoundHistoryRunId.value || 0
    )
    const cached =
      (liveRunId && executionProgressByRunId.value[liveRunId]) ||
      (Number(boundRunDetail.value?.history_run_id) === liveRunId ? boundRunDetail.value : null)
    if (!cached) return liveTask
    // Same execution identity only — never blend another model's run.
    const liveInstance = liveTask.run_instance_id || liveTask.context?.run_instance_id
    const cachedInstance = cached.run_instance_id || cached.context?.run_instance_id
    if (liveInstance && cachedInstance && String(liveInstance) !== String(cachedInstance)) {
      // Prefer the explicitly bound historical execution over a different live instance.
      if (Number(boundRunDetail.value?.history_run_id) === Number(workbenchBoundHistoryRunId.value)) {
        return boundRunDetail.value
      }
      return liveTask
    }
    return mergeExecutionProgressViews(cached, liveTask)
  }

  const displayedEvaluationTask = computed(() => {
    // Entry A: history checkbox selected.
    if (isViewingHistory.value && historyTaskView.value) {
      const liveId = liveHistoryRunId.value
      const selectedId = selectedHistoryRunId.value
      const viewingSameRun =
        Boolean(liveId && selectedId && Number(liveId) === Number(selectedId))
      if (viewingSameRun && evaluationTask.value) {
        return mergeExecutionProgressViews(historyTaskView.value, evaluationTask.value)
      }
      return historyTaskView.value
    }
    // Entry B: files/models (or after deselect) still bound to the same execution.
    const boundId = Number(boundRunDetail.value?.history_run_id || 0)
    const wantId = Number(workbenchBoundHistoryRunId.value || 0)
    if (boundId && wantId && boundId === wantId) {
      const liveId = liveHistoryRunId.value
      if (liveId && Number(liveId) === boundId && evaluationTask.value) {
        return mergeExecutionProgressViews(boundRunDetail.value, evaluationTask.value)
      }
      return boundRunDetail.value
    }
    return resolveLiveTaskWithBoundProgress(evaluationTask.value)
  })
  const evaluationSteps = computed(() => displayedEvaluationTask.value?.steps || [])
  const evaluationStepsDisplay = computed(() =>
    evaluationSteps.value.map((step) => ({
      ...step,
      description: EVALUATION_STEP_DESCRIPTIONS[step.key] || ''
    }))
  )
  const tenderFiles = computed(() => files.value.filter((f) => f.file_type === 'tender'))
  const bidFiles = computed(() => files.value.filter((f) => f.file_type === 'bid'))
  const firstTenderFile = computed(() => tenderFiles.value[0] || null)
  const hasEvaluationFiles = computed(() => tenderFiles.value.length > 0 && bidFiles.value.length > 0)

  const evidenceViewTenderText = computed(() => {
    const ids = evidenceViewScope.value?.tenderFileIds || []
    const names = ids
      .map((id) => tenderFiles.value.find((f) => f.id === id)?.original_filename)
      .filter(Boolean)
    return names.length ? names.join('、') : '-'
  })

  const evidenceViewBidText = computed(() => {
    const ids = evidenceViewScope.value?.bidFileIds || []
    const names = ids
      .map((id) => bidFiles.value.find((f) => f.id === id)?.original_filename)
      .filter(Boolean)
    return names.length ? names.join('、') : '-'
  })

  const selectedTenderFileText = computed(() => {
    const ids = selectedTenderFileIds.value || []
    const names = ids
      .map((id) => tenderFiles.value.find((f) => f.id === id)?.original_filename)
      .filter(Boolean)
    return names.length ? names.join('、') : '-'
  })

  const selectedBidFileText = computed(() => {
    const ids = selectedBidFileIds.value || []
    const names = ids
      .map((id) => bidFiles.value.find((f) => f.id === id)?.original_filename)
      .filter(Boolean)
    return names.length ? names.join('、') : '-'
  })
  const pruneEvaluationFileSelection = () => {
    const tenderIdSet = new Set(tenderFiles.value.map((file) => file.id))
    const bidIdSet = new Set(bidFiles.value.map((file) => file.id))
    selectedTenderFileIds.value = selectedTenderFileIds.value.filter((id) => tenderIdSet.has(id))
    selectedBidFileIds.value = selectedBidFileIds.value.filter((id) => bidIdSet.has(id))
  }

  const hasValidEvaluationSelection = computed(() => {
    if (!hasEvaluationFiles.value) return false
    if (selectedTenderFileIds.value.length === 0 || selectedBidFileIds.value.length === 0) {
      return false
    }
    const tenderIdSet = new Set(tenderFiles.value.map((file) => file.id))
    const bidIdSet = new Set(bidFiles.value.map((file) => file.id))
    return (
      selectedTenderFileIds.value.every((id) => tenderIdSet.has(id)) &&
      selectedBidFileIds.value.every((id) => bidIdSet.has(id))
    )
  })

  const canStartEvaluation = computed(() => hasValidEvaluationSelection.value)

  const arraysEqual = (a, b) => a.length === b.length && a.every((item, index) => item === b[index])

  const selectionMatchesEvaluationTask = computed(() => {
    if (!hasValidEvaluationSelection.value || !evaluationTask.value) {
      return false
    }
    // Backend already returns not_started for model-config mismatch; still require file IDs.
    const taskTenderIds = [...(evaluationTask.value.tender_file_ids || [])].sort((a, b) => a - b)
    const taskBidIds = [...(evaluationTask.value.bid_file_ids || [])].sort((a, b) => a - b)
    const currentTenderIds = [...selectedTenderFileIds.value].sort((a, b) => a - b)
    const currentBidIds = [...selectedBidFileIds.value].sort((a, b) => a - b)
    return arraysEqual(currentTenderIds, taskTenderIds) && arraysEqual(currentBidIds, taskBidIds)
  })

  const liveEvaluationRawStatus = computed(() => {
    if (!selectionMatchesEvaluationTask.value) {
      return 'not_started'
    }
    // Extra guard: never treat another model config's completed task as current draft completed.
    if (evaluationTask.value?.config_mismatch || evaluationTask.value?.is_draft_pending) {
      return 'not_started'
    }
    return evaluationTask.value?.raw_status || evaluationTask.value?.status || 'not_started'
  })

  const evaluationRawStatus = computed(() => {
    if (isViewingHistory.value && historyTaskView.value) {
      return historyTaskView.value.raw_status || historyTaskView.value.status || 'completed'
    }
    return liveEvaluationRawStatus.value
  })

  const isLiveEvaluationRunning = computed(() => liveEvaluationRawStatus.value === 'running')
  const isEvaluationRunning = computed(() => evaluationRawStatus.value === 'running')

  const isEvaluationAwaitingConfirmation = computed(
    () => evaluationRawStatus.value === 'awaiting_confirmation'
  )

  const isEvaluationCompleted = computed(() => evaluationRawStatus.value === 'completed')

  const canConfirmEvaluation = computed(() => {
    const status = isViewingHistory.value
      ? evaluationRawStatus.value
      : liveEvaluationRawStatus.value
    if (status !== 'awaiting_confirmation') return false
    if (!isViewingHistory.value) return true
    const viewingId = selectedHistoryRunId.value
    const activeId = liveHistoryRunId.value
    return Boolean(viewingId && activeId && Number(viewingId) === Number(activeId))
  })

  const canStartOneClickEvaluation = computed(() => {
    if (!hasValidEvaluationSelection.value) return false
    if (isLiveEvaluationRunning.value) return false
    if (liveEvaluationRawStatus.value === 'awaiting_confirmation') return false
    // Allow re-run of same/different model configs; confirm dialog handles history.
    return true
  })

  const canRerunAllEvaluation = computed(() => {
    if (!hasValidEvaluationSelection.value) return false
    return !isLiveEvaluationRunning.value
  })

  const evaluationFileHistoryHint = computed(() => {
    const match = evaluationHistoryMatch.value
    const executionCount = match?.execution_count || match?.match_count || 0
    if (!match?.matched || !executionCount) return ''
    if (match.hint) return match.hint
    const summaries = match.llm_summaries || []
    const parts = summaries.map((item) => {
      const label = normalizeModelDisplayName(item.llm_label || item.llm_model_id || '未知模型')
      const count = Number(item.count || 0)
      return count > 1 ? `${label}（${count}次）` : label
    })
    const combo = match.file_combo_no
      ? `历史评标组合#${String(match.file_combo_no).padStart(3, '0')}`
      : '该文件组合'
    const configCount = match.model_config_count || parts.length || 0
    let modelPart = ''
    if (parts.length === 1) modelPart = `，使用${parts[0]}`
    else if (parts.length > 1) modelPart = `，分别使用${parts.join('、')}`
    return `${combo}已有${executionCount}次历史评标（${configCount}种模型配置）${modelPart}。`
  })

  const evaluationStatusHint = computed(() => {
    if (isViewingHistory.value) {
      const summary = selectedHistorySummary.value
      const title = summary?.title || '历史评标'
      const combo =
        summary?.combo_title ||
        (summary?.file_combo_no
          ? `历史评标组合 #${String(summary.file_combo_no).padStart(3, '0')}`
          : '')
      const prefix = combo ? `${combo} · ${title}` : title
      return `正在查看${prefix}（只读）。再次点击同一条可取消选中。流程控制 / 总进度 / 步骤详情均来自该次历史执行。`
    }
    if (!hasValidEvaluationSelection.value) {
      return '请至少选择1个招标文件和1个投标文件'
    }
    if (!selectionMatchesEvaluationTask.value) {
      return '当前文件组合尚未执行AI评标。'
    }
    const status = liveEvaluationRawStatus.value
    if (status === 'not_started') {
      return evaluationTask.value?.status_hint || '当前待执行配置尚未开始AI评标。'
    }
    if (status === 'completed') {
      return (
        evaluationTask.value?.status_hint ||
        '当前模型配置下该文件组合已完成AI评标。再次执行将生成新的独立历史记录。'
      )
    }
    if (status === 'running') {
      return evaluationTask.value?.status_hint || '当前文件组合正在执行AI评标。'
    }
    if (status === 'awaiting_confirmation') {
      return (
        evaluationTask.value?.status_hint ||
        '请先确认文档大纲与切片策略，再继续执行后续评标流程。'
      )
    }
    if (status === 'failed') {
      return evaluationTask.value?.error_message || '当前文件组合执行失败，可重新执行。'
    }
    if (status === 'cancelled') {
      return '当前文件组合流程已重置，可重新开始。'
    }
    return evaluationTask.value?.status_hint || ''
  })

  const effectiveEvaluationStatus = computed(() => evaluationRawStatus.value)

  const canOpenScorePreview = computed(() => {
    if (isViewingHistory.value && selectedHistoryRunId.value) return true
    if (liveEvaluationRawStatus.value === 'completed' && selectionMatchesEvaluationTask.value) {
      return true
    }
    // Allow opening once history snapshot exists (AI scores done; improvement may still run).
    const historyId = evaluationTask.value?.context?.history_run_id
    return Boolean(historyId) && selectionMatchesEvaluationTask.value
  })

  const projectCode = computed(() => {
    const id = String(project.value?.id || projectId || '')
    return id ? `XM${id.padStart(7, '0')}` : '-'
  })

  const projectStatusText = computed(() => {
    const status = effectiveEvaluationStatus.value
    if (status === 'not_started') return '未开始'
    if (status === 'running') return '评标进行中'
    if (status === 'awaiting_confirmation') return '待确认切片策略'
    if (status === 'completed') return '评标已完成'
    if (status === 'failed') return '评标异常'
    if (status === 'cancelled') return '已取消'
    return '进行中'
  })

  const projectStatusType = computed(() => {
    const status = effectiveEvaluationStatus.value
    if (status === 'not_started') return 'info'
    if (status === 'running') return 'primary'
    if (status === 'awaiting_confirmation') return 'warning'
    if (status === 'completed') return 'success'
    if (status === 'failed') return 'danger'
    if (status === 'cancelled') return 'info'
    return 'success'
  })

  const workflowProgressStatus = computed(() => {
    const status = effectiveEvaluationStatus.value
    if (status === 'completed') return 'success'
    if (status === 'awaiting_confirmation') return 'warning'
    if (status === 'failed' || status === 'cancelled') return 'exception'
    return undefined
  })

  const reviewWorkbenchStatus = computed(
    () => reviewWorkbench.value?.status || (hasValidEvaluationSelection.value ? 'loading' : 'no_selection')
  )

  const reviewWorkbenchMessage = computed(() => reviewWorkbench.value?.message || '')

  const canExportReviewReports = computed(() => reviewWorkbenchStatus.value === 'completed')

  const scoreSummary = computed(() => {
    if (reviewWorkbenchStatus.value !== 'completed') {
      return { suggested: '0.00', final: '0.00', risks: 0, count: 0 }
    }
    const summary = reviewWorkbench.value?.summary
    if (summary) {
      return {
        suggested: Number(summary.ai_total_score || 0).toFixed(2),
        final: Number(summary.final_total_score || 0).toFixed(2),
        risks: summary.risk_count || 0,
        count: summary.item_count || aiScoreResults.value.length
      }
    }
    let suggested = 0
    let final = 0
    let risks = 0
    for (const item of aiScoreResults.value) {
      suggested += Number(item.suggested_score || 0)
      const f = item.final_score != null && item.final_score !== '' ? item.final_score : item.suggested_score
      final += Number(f || 0)
      if (item.risk_warning && String(item.risk_warning).trim()) risks += 1
    }
    return {
      suggested: suggested.toFixed(2),
      final: final.toFixed(2),
      risks,
      count: aiScoreResults.value.length
    }
  })

  const evidenceGroups = computed(() => {
    const groups = new Map()
    for (const item of evidenceCandidates.value) {
      if (!groups.has(item.score_item_id)) {
        groups.set(item.score_item_id, {
          score_item_id: item.score_item_id,
          score_item: item.score_item,
          candidates: []
        })
      }
      groups.get(item.score_item_id).candidates.push(item)
    }
    return Array.from(groups.values()).map((group) => {
      const sorted = [...group.candidates].sort(
        (a, b) => Number(b.rerank_score || b.match_score || 0) - Number(a.rerank_score || a.match_score || 0)
      )
      const hasValidEvidence = sorted.some((row) => row.is_valid_evidence)
      return {
        ...group,
        candidates: sorted,
        hasValidEvidence
      }
    })
  })

  const confidenceLevelText = (level) => {
    const map = { strong: '强相关', medium: '疑似相关', low: '低相关' }
    return map[level] || level || '-'
  }

  const confidenceTagType = (level) => {
    const map = { strong: 'success', medium: 'warning', low: 'info' }
    return map[level] || 'info'
  }

  const formatSize = (size) => {
    if (!size) return '0 B'
    if (size < 1024) return `${size} B`
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
    return `${(size / 1024 / 1024).toFixed(1)} MB`
  }

  const parseStatusText = (status) => {
    const statusMap = {
      not_parsed: '未解析',
      pending: '待解析',
      parsing: '解析中',
      success: '成功',
      failed: '失败'
    }
    return statusMap[status] || '未解析'
  }

  const parseStatusType = (status) => {
    const typeMap = {
      not_parsed: 'info',
      pending: 'info',
      parsing: 'warning',
      success: 'success',
      failed: 'danger'
    }
    return typeMap[status] || 'info'
  }

  const documentTypeText = (type) => {
    const typeMap = {
      electronic_pdf: '电子版PDF',
      scanned_pdf: '扫描版PDF',
      mixed_pdf: '混合型PDF'
    }
    return typeMap[type] || type || '-'
  }

  const previewContent = (content) => {
    if (!content) return '-'
    return content.length > 120 ? `${content.slice(0, 120)}...` : content
  }

  const chunkFallbackText = (chunk) => {
    if (!chunk) return '-'
    let metadata = chunk.metadata
    if (!metadata && chunk.metadata_json) {
      try {
        metadata = JSON.parse(chunk.metadata_json)
      } catch {
        metadata = null
      }
    }
    if (metadata?.is_fallback_section) {
      return metadata.fallback_reason ? `是（${metadata.fallback_reason}）` : '是'
    }
    return '否'
  }

  const evidenceTextMissingTip = '未返回证据正文，请检查后端 evidence_text 保存逻辑。'

  const getEvidenceText = (row) => row?.evidence_text || row?.content_preview || ''

  const previewEvidence = (row) => {
    const text = getEvidenceText(row)
    if (!text) return evidenceTextMissingTip
    return text.length > 150 ? `${text.slice(0, 150)}...` : text
  }

  const evidenceFullText = (row) => row?.evidence_text || evidenceTextMissingTip

  const formatEvidencePages = (row) => {
    if (!row?.page_start && !row?.page_end) return '-'
    return `${row.page_start || '-'}-${row.page_end || '-'}`
  }

  const searchMethodText = (method) => {
    const methodMap = {
      keyword: '关键词检索',
      vector: '向量检索',
      vector_rerank: '向量+精排'
    }
    return methodMap[method] || method || '-'
  }

  const reviewStatusText = (status) => {
    const statusMap = {
      pending: '待确认',
      confirmed: '已确认',
      adjusted: '已调整'
    }
    return statusMap[status] || status || '-'
  }

  const scoreStatusText = (status) => {
    const map = {
      success: '评分完成',
      success_no_evidence: '未找到有效证据，建议人工复核',
      parse_failed: 'AI返回格式异常，建议人工复核',
      model_failed: 'AI模型调用异常，建议人工复核',
      need_review: '需人工复核'
    }
    return map[status] || status || '-'
  }

  const scoreStatusType = (status) => {
    const map = {
      success: 'success',
      success_no_evidence: 'warning',
      parse_failed: 'warning',
      model_failed: 'warning',
      need_review: 'warning'
    }
    return map[status] || 'info'
  }

  const scoreNodeTypeText = (type) => {
    const typeMap = { category: '分类', item: '评分项', sub_item: '子项' }
    return typeMap[type] || type || '-'
  }

  const formatSourcePages = (row) => {
    if (!row?.source_page_start && !row?.source_page_end) return '-'
    return `${row.source_page_start || '-'}-${row.source_page_end || '-'}`
  }

  const workflowStatusText = (status) => {
    const map = {
      not_started: '未开始',
      pending: '未开始',
      running: '执行中',
      awaiting_confirmation: '待确认',
      completed: '已完成',
      failed: '已失败',
      cancelled: '已取消'
    }
    return map[status] || status || '未开始'
  }

  const workflowStatusType = (status) => {
    const map = {
      not_started: 'info',
      pending: 'info',
      running: 'warning',
      awaiting_confirmation: 'warning',
      completed: 'success',
      failed: 'danger',
      cancelled: 'info'
    }
    return map[status] || 'info'
  }

  const resolveStepDisplayStatus = (stepOrStatus) => {
    if (typeof stepOrStatus === 'object' && stepOrStatus?.result?.partial_failure) {
      return 'partial_failure'
    }
    return typeof stepOrStatus === 'object' ? stepOrStatus?.status : stepOrStatus
  }

  const stepStatusText = (stepOrStatus) => {
    const status = resolveStepDisplayStatus(stepOrStatus)
    const map = {
      pending: '未开始',
      running: '执行中',
      success: '成功',
      waiting_confirmation: '等待人工确认',
      failed: '失败',
      partial_failure: '部分失败，需人工处理'
    }
    return map[status] || '未开始'
  }

  const stepStatusType = (stepOrStatus) => {
    const status = resolveStepDisplayStatus(stepOrStatus)
    const map = {
      pending: 'info',
      running: 'primary',
      success: 'success',
      waiting_confirmation: 'warning',
      failed: 'danger',
      partial_failure: 'warning'
    }
    return map[status] || 'info'
  }

  const stepStatusClass = (stepOrStatus) => {
    const status = resolveStepDisplayStatus(stepOrStatus)
    const map = {
      pending: 'step-pending',
      running: 'step-running',
      success: 'step-success',
      waiting_confirmation: 'step-partial-failure',
      failed: 'step-failed',
      partial_failure: 'step-partial-failure'
    }
    return map[status] || 'step-pending'
  }

  const goBack = () => router.push({ name: 'projects' })

  const fetchProject = async () => {
    projectLoading.value = true
    try {
      const result = await getProject(projectId)
      project.value = result.data
      if (!result.data) {
        const message = '项目不存在或无权访问'
        if (typeof onProjectLoadError === 'function') {
          onProjectLoadError(message)
        } else {
          ElMessage.error(message)
        }
        return false
      }
      return true
    } catch (error) {
      project.value = null
      const status = error?.response?.status
      const message =
        error?.response?.data?.message ||
        (status === 404 ? '项目不存在或无权访问' : null) ||
        error?.message ||
        '加载项目失败'
      if (typeof onProjectLoadError === 'function') {
        onProjectLoadError(message)
      } else {
        ElMessage.error(message)
      }
      return false
    } finally {
      projectLoading.value = false
    }
  }

  const syncEvaluationFileSelection = () => {
    pruneEvaluationFileSelection()

    const tenderIdSet = new Set(tenderFiles.value.map((file) => file.id))
    const bidIdSet = new Set(bidFiles.value.map((file) => file.id))

    const taskTenderIds = (evaluationTask.value?.tender_file_ids || []).filter((id) => tenderIdSet.has(id))
    const taskBidIds = (evaluationTask.value?.bid_file_ids || []).filter((id) => bidIdSet.has(id))
    const taskStatus = evaluationTask.value?.status

    const selectionMatchesTask =
      taskStatus &&
      taskStatus !== 'not_started' &&
      arraysEqual(
        [...selectedTenderFileIds.value].sort((a, b) => a - b),
        [...taskTenderIds].sort((a, b) => a - b)
      ) &&
      arraysEqual(
        [...selectedBidFileIds.value].sort((a, b) => a - b),
        [...taskBidIds].sort((a, b) => a - b)
      )

    if (!selectionMatchesTask && taskTenderIds.length && selectedTenderFileIds.value.length === 0) {
      selectedTenderFileIds.value = [...taskTenderIds]
    }
    if (!selectionMatchesTask && taskBidIds.length && selectedBidFileIds.value.length === 0) {
      selectedBidFileIds.value = [...taskBidIds]
    }

    if (selectedTenderFileIds.value.length === 0 && tenderFiles.value.length === 1) {
      selectedTenderFileIds.value = [tenderFiles.value[0].id]
    }
    if (selectedBidFileIds.value.length === 0 && bidFiles.value.length === 1) {
      selectedBidFileIds.value = [bidFiles.value[0].id]
    }

    pruneEvaluationFileSelection()
  }

  const isTenderSelected = (fileId) => selectedTenderFileIds.value.includes(fileId)
  const isBidSelected = (fileId) => selectedBidFileIds.value.includes(fileId)

  const refreshEvaluationTaskForSelection = () => {
    if (!projectId) return
    refreshEvaluationHistoryMatch({ silent: true })
    if (activeTab.value === 'evaluation') {
      loadEvaluationStatus({ silent: true })
      return
    }
    fetchEvaluationTask()
  }

  const refreshEvaluationHistoryMatch = async ({ silent = true } = {}) => {
    if (!projectId) return null
    const seq = ++historyMatchSeq
    if (!hasValidEvaluationSelection.value) {
      evaluationHistoryMatch.value = {
        matched: false,
        match_count: 0,
        items: [],
        groups: [],
        llm_summaries: [],
        same_model_config: false,
        different_model_config: false,
        historical_llm_labels: [],
        requested_models: {},
        hint: ''
      }
      return evaluationHistoryMatch.value
    }
    try {
      const result = await matchEvaluationHistory(
        projectId,
        {
          tenderFileIds: selectedTenderFileIds.value,
          bidFileIds: selectedBidFileIds.value,
          modelSelection: evaluationModelSelection.value
        },
        { silent, skipErrorToast: true }
      )
      if (seq !== historyMatchSeq) return evaluationHistoryMatch.value
      evaluationHistoryMatch.value = result.data || {
        matched: false,
        match_count: 0,
        items: [],
        groups: [],
        llm_summaries: [],
        same_model_config: false,
        different_model_config: false,
        historical_llm_labels: [],
        requested_models: {},
        hint: ''
      }
      return evaluationHistoryMatch.value
    } catch (error) {
      if (!isRequestCanceled(error) && !silent) {
        logRequestError(error, '匹配历史评标失败')
      }
      return evaluationHistoryMatch.value
    }
  }

  const refreshResultsForSelection = () => {
    if (activeTab.value === 'results') {
      loadScoreResults()
    }
  }

  const clearParseResultCache = () => {
    resultDialogVisible.value = false
    parseResult.value = null
    currentPreviewFileId.value = null
    parseResultFileName.value = ''
    tableValidationDialogVisible.value = false
    tableValidationLoading.value = false
    tableValidationFileName.value = ''
    tableValidationTables.value = []
    parseFilePickDialogVisible.value = false
    parseFilePickTenderFiles.value = []
    parseFilePickBidFiles.value = []
  }

  const onTenderSelectionChange = (ids, { source = 'user' } = {}) => {
    clearParseResultCache()
    selectedTenderFileIds.value = [...ids]
    if (source === 'user') {
      suppressHistoryAutoMatch = false
    }
    refreshEvaluationTaskForSelection()
    refreshResultsForSelection()
    if (source === 'user' && historyConfigSyncDepth === 0) {
      rematchHistoryForCurrentConfig({ reason: 'user_file_change' })
    }
  }

  const onBidSelectionChange = (ids, { source = 'user' } = {}) => {
    clearParseResultCache()
    selectedBidFileIds.value = [...ids]
    if (source === 'user') {
      suppressHistoryAutoMatch = false
    }
    refreshEvaluationTaskForSelection()
    refreshResultsForSelection()
    if (source === 'user' && historyConfigSyncDepth === 0) {
      rematchHistoryForCurrentConfig({ reason: 'user_file_change' })
    }
  }

  const toggleTenderFile = (fileId) => {
    if (isTenderSelected(fileId)) {
      onTenderSelectionChange(selectedTenderFileIds.value.filter((id) => id !== fileId))
    } else {
      onTenderSelectionChange([...selectedTenderFileIds.value, fileId])
    }
  }

  const toggleBidFile = (fileId) => {
    if (isBidSelected(fileId)) {
      onBidSelectionChange(selectedBidFileIds.value.filter((id) => id !== fileId))
    } else {
      onBidSelectionChange([...selectedBidFileIds.value, fileId])
    }
  }

  const openFilePreviewPage = (file) => {
    // Must stay synchronous inside the click handler so browsers allow a new tab.
    // Never router.push / replace here — the workbench tab must not navigate.
    const result = openFilePreviewWindow(file)
    if (!result.path) {
      ElMessage.warning('无法打开附件预览：文件信息不完整')
      return
    }
    if (result.blocked) {
      ElMessage.warning('浏览器拦截了新标签页。请允许本站打开新标签后重试；当前工作台页面不会被切换。')
    }
  }

  const pickFileFromCandidates = (candidates, title) => {
    if (!candidates.length) {
      ElMessage.warning('没有可查看的文件')
      return Promise.resolve(null)
    }
    if (candidates.length === 1) {
      return Promise.resolve(candidates[0])
    }
    stepFilePickCandidates.value = candidates
    stepFilePickTitle.value = title
    stepFilePickDialogVisible.value = true
    return new Promise((resolve) => {
      stepFilePickResolver = resolve
    })
  }

  const confirmStepFilePick = (file) => {
    stepFilePickDialogVisible.value = false
    if (stepFilePickResolver) {
      stepFilePickResolver(file)
      stepFilePickResolver = null
    }
  }

  const cancelStepFilePick = () => {
    stepFilePickDialogVisible.value = false
    if (stepFilePickResolver) {
      stepFilePickResolver(null)
      stepFilePickResolver = null
    }
  }

  const getStepCandidateFiles = (step, actionKey) => {
    pruneEvaluationFileSelection()
    const tenderIds = selectedTenderFileIds.value
    const bidIds = selectedBidFileIds.value

    if (step.key === 'parse_files') {
      return files.value.filter((file) => [...tenderIds, ...bidIds].includes(file.id))
    }
    if (step.key === 'generate_chunks') {
      return files.value.filter((file) => [...tenderIds, ...bidIds].includes(file.id))
    }
    if (step.key === 'extract_score_rules') {
      return files.value.filter((file) => tenderIds.includes(file.id))
    }
    return []
  }

  const findFileById = (fileId) => files.value.find((file) => file.id === fileId) || null

  const fetchFiles = async (options = {}) => {
    filesLoading.value = true
    try {
      const result = await getProjectFiles(projectId, options)
      files.value = result.data || []
      syncEvaluationFileSelection()
    } catch (error) {
      if (!options.silent) {
        logRequestError(error, '刷新文件列表失败')
      }
      throw error
    } finally {
      filesLoading.value = false
    }
  }

  const handleDeleteFile = async (file) => {
    try {
      await ElMessageBox.confirm(
        '删除该文件会同步删除其解析结果、切片、证据、AI评分结果和相关报告，是否继续？',
        '确认删除',
        { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
      )
    } catch {
      return
    }
    try {
      await deleteFile(file.id)
      ElMessage.success('文件已删除')
      stopEvaluationPolling()
      evaluationStuckWarning.value = false
      selectedTenderFileIds.value = selectedTenderFileIds.value.filter((id) => id !== file.id)
      selectedBidFileIds.value = selectedBidFileIds.value.filter((id) => id !== file.id)
      if (currentPreviewFileId.value === file.id) {
        clearParseResultCache()
      } else {
        resultDialogVisible.value = false
        parseResult.value = null
        parseResultFileName.value = ''
      }
      evaluationTask.value = null
      reviewWorkbench.value = null
      aiScoreResults.value = []
      await fetchFiles()
      pruneEvaluationFileSelection()
      await fetchEvaluationTask()
      if (activeTab.value === 'evaluation') {
        await loadEvaluationStatus({ silent: true, skipFilesRefresh: true })
      }
      if (activeTab.value === 'results') {
        await loadScoreResults()
      }
    } catch {
      /* handled by interceptor */
    }
  }

  const submitUpload = async () => {
    if (!uploadSelectedFiles.value.length) {
      ElMessage.warning('请先选择文件')
      return
    }
    uploading.value = true
    try {
      const filesToUpload = [...uploadFileList.value]
      for (const uploadFile of filesToUpload) {
        const raw = uploadFile?.raw
        if (!raw) continue
        const fileName = uploadFile?.name || uploadFile?.uid || '文件'
        const localError = validateUploadFile(uploadFileType.value, fileName)
        if (localError) {
          ElMessage.error(`${fileName}：${localError}`)
          continue
        }
        ElMessage.info(`上传中... ${fileName}`)
        try {
          await uploadProjectFile({
            projectId,
            fileType: uploadFileType.value,
            file: raw
          })
          ElMessage.success(`上传成功 ${fileName}`)
        } catch (e) {
          // 单文件失败不影响其它文件
          const serverMessage =
            e?.response?.data?.message ||
            e?.response?.data?.detail ||
            e?.message ||
            ''
          ElMessage.error(`上传失败 ${fileName}：${serverMessage}`.trim())
        }

        // 每个文件上传完成后刷新文件列表
        await fetchFiles({ silent: true }).catch(() => {})
        pruneEvaluationFileSelection()
      }

      // 上传完成后清空文件列表，允许立即继续上传
      uploadFileList.value = []

      // 让评标任务/演示数据跟随当前选择实时变化
      if (uploadFileType.value === 'tender' && tenderFiles.value.length === 1) {
        selectedTenderFileIds.value = [tenderFiles.value[0].id]
      }
      if (uploadFileType.value === 'bid' && bidFiles.value.length === 1) {
        selectedBidFileIds.value = [bidFiles.value[0].id]
      }
      await fetchEvaluationTask()
      if (activeTab.value === 'evaluation') {
        await loadEvaluationStatus({ silent: true, skipFilesRefresh: true })
      }
    } finally {
      uploading.value = false
    }
  }

  const handleParse = async (row) => {
    parseLoadingMap.value = { ...parseLoadingMap.value, [row.id]: true }
    try {
      const result = await parseFile(row.id)
      if (result.data?.parse_status === 'success') {
        ElMessage.success('文件解析成功')
      } else {
        ElMessage.error(result.data?.error_message || '文件解析失败')
      }
      await fetchFiles()
    } finally {
      parseLoadingMap.value = { ...parseLoadingMap.value, [row.id]: false }
    }
  }

  const buildParseFilePickItem = (file) => ({
    file_id: file.id,
    file_type: file.file_type,
    original_filename: file.original_filename,
    filename: file.original_filename,
    parse_status: file.parse_status
  })

  const getParseStepFiles = (step) => {
    pruneEvaluationFileSelection()
    const parsedFromStep = step?.result?.parsed_files
    if (Array.isArray(parsedFromStep) && parsedFromStep.length) {
      return parsedFromStep.map((item) => ({
        file_id: item.file_id,
        file_type: item.file_type,
        original_filename: item.filename || item.original_filename || `文件#${item.file_id}`,
        filename: item.filename || item.original_filename || `文件#${item.file_id}`,
        parse_status: item.parse_status
      }))
    }

    const tenderIds = selectedTenderFileIds.value
    const bidIds = selectedBidFileIds.value
    return [
      ...files.value.filter((file) => tenderIds.includes(file.id)).map(buildParseFilePickItem),
      ...files.value.filter((file) => bidIds.includes(file.id)).map(buildParseFilePickItem)
    ]
  }

  const showParseResultByFileId = async (fileId, fileName) => {
    const resolvedName = fileName || findFileById(fileId)?.original_filename || ''
    parseFilePickDialogVisible.value = false
    currentPreviewFileId.value = fileId
    parseResultFileName.value = resolvedName
    parseResult.value = null
    resultDialogVisible.value = true
    try {
      const result = await getParseResult(fileId)
      parseResult.value = result.data
    } catch (error) {
      logRequestError(error, `加载解析结果失败：file_id=${fileId}`)
      resultDialogVisible.value = false
    }
  }

  const showParseResultPicker = async (step) => {
    parseResult.value = null
    currentPreviewFileId.value = null
    parseResultFileName.value = ''
    resultDialogVisible.value = false

    const items = getParseStepFiles(step)
    if (!items.length) {
      ElMessage.warning('当前文件组合没有可查看的解析文件')
      return
    }

    parseFilePickTenderFiles.value = items.filter((item) => item.file_type === 'tender')
    parseFilePickBidFiles.value = items.filter((item) => item.file_type === 'bid')
    parseFilePickDialogVisible.value = true
  }

  const showParseResult = async (row) => {
    await showParseResultByFileId(row.id, row.original_filename)
  }

  const columnLettersToIndex = (letters) => {
    let value = 0
    const text = String(letters || '').toUpperCase()
    for (const char of text) {
      if (char < 'A' || char > 'Z') continue
      value = value * 26 + (char.charCodeAt(0) - 64)
    }
    return value
  }

  const parseCellRange = (range) => {
    const matched = String(range || '').toUpperCase().match(/^([A-Z]+)(\d+):([A-Z]+)(\d+)$/)
    if (!matched) return null
    const startCol = columnLettersToIndex(matched[1])
    const startRow = Number(matched[2])
    const endCol = columnLettersToIndex(matched[3])
    const endRow = Number(matched[4])
    if (!startCol || !startRow || !endCol || !endRow) return null
    return { startCol, startRow, endCol, endRow }
  }

  const normalizeTableForPreview = (table) => {
    const headers = Array.isArray(table?.headers) ? table.headers : []
    const rows = Array.isArray(table?.rows) ? table.rows : []
    const mergedCells = Array.isArray(table?.merged_cells) ? table.merged_cells : []
    const headerRows = headers.map((row) => [...row])
    const bodyRows = rows
      .map((row) => {
        const byCol = {}
        for (const cell of row?.cells || []) {
          const col = Number(cell?.col_index || 0)
          if (col > 0) {
            byCol[col] = {
              value: String(cell?.value || ''),
              images: Array.isArray(cell?.images) ? cell.images : []
            }
          }
        }
        return {
          rowIndex: Number(row?.row_index || 0),
          byCol
        }
      })
      .sort((a, b) => a.rowIndex - b.rowIndex)

    let maxCol = 1
    for (const hr of headerRows) maxCol = Math.max(maxCol, hr.length)
    for (const row of bodyRows) {
      for (const colKey of Object.keys(row.byCol)) {
        maxCol = Math.max(maxCol, Number(colKey))
      }
    }
    for (const merged of mergedCells) {
      const parsed = parseCellRange(merged?.range)
      if (parsed) maxCol = Math.max(maxCol, parsed.endCol)
    }

    const displayRows = []
    for (const hr of headerRows) {
      const values = Array.from({ length: maxCol }, (_, idx) => String(hr[idx] || ''))
      displayRows.push({
        kind: 'header',
        sourceRowNo: displayRows.length + 1,
        cells: values.map((value, colIdx) => ({
          value,
          colIndex: colIdx + 1,
          hidden: false,
          rowspan: 1,
          colspan: 1
        }))
      })
    }
    for (const row of bodyRows) {
      displayRows.push({
        kind: 'body',
        sourceRowNo: row.rowIndex || null,
        cells: Array.from({ length: maxCol }, (_, colIdx) => {
          const cellData = row.byCol[colIdx + 1] || { value: '' }
          return {
            value: String(cellData.value || ''),
            colIndex: colIdx + 1,
            hidden: false,
            rowspan: 1,
            colspan: 1
          }
        })
      })
    }

    const sourceRowToDisplay = new Map()
    displayRows.forEach((row, idx) => {
      if (row.sourceRowNo != null) sourceRowToDisplay.set(Number(row.sourceRowNo), idx + 1)
    })

    for (const merged of mergedCells) {
      const parsed = parseCellRange(merged?.range)
      if (!parsed) continue
      const startDisplayRow = sourceRowToDisplay.get(parsed.startRow)
      const endDisplayRow = sourceRowToDisplay.get(parsed.endRow)
      if (!startDisplayRow || !endDisplayRow) continue
      if (startDisplayRow < 1 || endDisplayRow > displayRows.length || parsed.startCol > maxCol) continue
      const anchor = displayRows[startDisplayRow - 1]?.cells?.[parsed.startCol - 1]
      if (!anchor) continue
      anchor.rowspan = Math.max(1, endDisplayRow - startDisplayRow + 1)
      anchor.colspan = Math.max(1, parsed.endCol - parsed.startCol + 1)
      for (let r = startDisplayRow; r <= endDisplayRow; r += 1) {
        for (let c = parsed.startCol; c <= parsed.endCol; c += 1) {
          if (r === startDisplayRow && c === parsed.startCol) continue
          const cell = displayRows[r - 1]?.cells?.[c - 1]
          if (cell) cell.hidden = true
        }
      }
    }

    return {
      ...table,
      previewRows: displayRows,
      previewColCount: maxCol
    }
  }

  const copyTableJson = async (table) => {
    const text = JSON.stringify(table?.structured_table_json || table, null, 2)
    try {
      await navigator.clipboard.writeText(text)
      ElMessage.success('结构化JSON已复制')
    } catch {
      ElMessage.warning('复制失败，请手动复制')
    }
  }

  const showTableValidationByFileId = async (fileId, fileName) => {
    if (!fileId) return
    tableValidationDialogVisible.value = true
    tableValidationLoading.value = true
    tableValidationFileName.value = fileName || findFileById(fileId)?.original_filename || ''
    tableValidationTables.value = []
    try {
      const result = await getFileTables(fileId)
      const tables = (result.data?.tables || []).map(normalizeTableForPreview)
      tableValidationTables.value = tables
    } catch (error) {
      logRequestError(error, `加载表格结构化结果失败：file_id=${fileId}`)
      tableValidationDialogVisible.value = false
    } finally {
      tableValidationLoading.value = false
    }
  }

  const showTableValidationFromParseDialog = async () => {
    const fileId = currentPreviewFileId.value
    if (!fileId) {
      ElMessage.warning('请先选择一个文件查看解析结果')
      return
    }
    await showTableValidationByFileId(fileId, parseResultFileName.value)
  }

  const handleGenerateChunks = async (row) => {
    chunkLoadingMap.value = { ...chunkLoadingMap.value, [row.id]: true }
    try {
      const result = await generateChunks(row.id)
      ElMessage.success(`切片生成成功，共 ${result.data?.chunk_count || 0} 个`)
    } finally {
      chunkLoadingMap.value = { ...chunkLoadingMap.value, [row.id]: false }
    }
  }

  const showChunks = async (row) => {
    chunksDialogVisible.value = true
    chunksLoading.value = true
    try {
      const result = await getFileChunks(row.id)
      chunks.value = result.data || []
    } finally {
      chunksLoading.value = false
    }
  }

  const showChunkDetail = (row) => {
    selectedChunk.value = row
    chunkDetailDialogVisible.value = true
  }

  const CHINESE_ORDINALS = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十']

  const chineseOrdinal = (num) => {
    const value = Number(num) || 0
    if (value <= 0) return String(value)
    if (value <= 10) return CHINESE_ORDINALS[value]
    if (value < 20) return `十${CHINESE_ORDINALS[value - 10]}`
    if (value % 10 === 0 && value < 100) return `${CHINESE_ORDINALS[Math.floor(value / 10)]}十`
    if (value < 100) return `${CHINESE_ORDINALS[Math.floor(value / 10)]}十${CHINESE_ORDINALS[value % 10]}`
    return String(value)
  }

  const normalizeRulesForEdit = (rules) =>
    (rules || []).map((rule, index) => ({
      level_index: Number(rule?.level_index || index + 1),
      pattern_key: rule?.pattern_key || '',
      label: rule?.label || rule?.pattern_key || ''
    }))

  const outlineStatusText = (status) => {
    const map = {
      not_configured: '未配置',
      rules_saved: '规则已保存',
      strategy_pending: '规则已确认',
      completed: '已完成'
    }
    return map[status] || status || '未配置'
  }

  const outlineStatusTagType = (status) => {
    if (status === 'completed') return 'success'
    if (status === 'strategy_pending') return 'warning'
    if (status === 'rules_saved') return 'info'
    return 'info'
  }

  const syncActiveFileEditorState = (profile = {}) => {
    outlineLevelRules.value = normalizeRulesForEdit(profile.level_rules || profile.default_level_rules || [])
    outlineSelectedChunkLevel.value =
      profile.selected_chunk_level || profile.default_chunk_level || outlineLevelRules.value[0]?.level_index || 1
    outlineRegion3Visible.value = !!profile.outline_rules_confirmed
    outlineRegion4Visible.value = !!profile.chunk_strategy_confirmed
    outlineSelectedPreview.value = profile.preview_result || null
    outlineEstimationByLevel.value = {}
  }

  const applyOutlineProfileUpdate = (updatedProfile = {}) => {
    const fileId = Number(updatedProfile.file_id)
    const profileIndex = outlineProfiles.value.findIndex((item) => Number(item.file_id) === fileId)
    if (profileIndex >= 0) {
      outlineProfiles.value[profileIndex] = updatedProfile
    } else {
      outlineProfiles.value.push(updatedProfile)
    }
    const fileIndex = outlineConfirmFiles.value.findIndex((item) => Number(item.file_id) === fileId)
    if (fileIndex >= 0) {
      outlineConfirmFiles.value[fileIndex] = {
        ...outlineConfirmFiles.value[fileIndex],
        confirmation_status: updatedProfile.confirmation_status,
        outline_rules_confirmed: updatedProfile.outline_rules_confirmed,
        chunk_strategy_confirmed: updatedProfile.chunk_strategy_confirmed,
        selected_chunk_level: updatedProfile.selected_chunk_level,
        level_rules: updatedProfile.level_rules,
        preview_result: updatedProfile.preview_result
      }
    }
    if (Number(outlineActiveFileId.value) === fileId) {
      syncActiveFileEditorState(updatedProfile)
    }
  }

  const activeOutlineProfile = computed(() =>
    outlineProfiles.value.find((item) => Number(item.file_id) === Number(outlineActiveFileId.value)) || null
  )

  const outlineBidConfirmFiles = computed(() =>
    outlineConfirmFiles.value.filter((item) => item.requires_confirmation)
  )

  const outlineAllBidFilesConfirmed = computed(() => !outlinePendingFiles.value.length)

  const outlineActiveFileIndex = computed(() =>
    outlineBidConfirmFiles.value.findIndex((item) => Number(item.file_id) === Number(outlineActiveFileId.value))
  )

  const renumberOutlineRules = () => {
    outlineLevelRules.value.forEach((rule, index) => {
      rule.level_index = index + 1
    })
  }

  const resetOutlineDownstream = () => {
    outlineRegion3Visible.value = false
    outlineRegion4Visible.value = false
    outlineEstimationByLevel.value = {}
    outlineSelectedPreview.value = null
  }

  const validOutlineLevelRules = () =>
    outlineLevelRules.value.filter((rule) => rule.pattern_key)

  const outlineLevelOptions = computed(() =>
    outlineLevelRules.value
      .filter((item) => item.pattern_key)
      .map((item) => ({
        value: item.level_index,
        label: `第${chineseOrdinal(item.level_index)}层级（${item.label || item.pattern_key}）`
      }))
  )

  const outlineProfileNameMap = computed(() => {
    const map = {}
    for (const profile of outlineProfiles.value) {
      map[profile.file_id] = profile.file_name || `文件#${profile.file_id}`
    }
    return map
  })

  const outlineSelectedLevelText = computed(() => {
    const level = Number(outlineSelectedChunkLevel.value) || 1
    const matched = outlineLevelRules.value.find((item) => Number(item.level_index) === level)
    if (matched?.label) {
      return `第${chineseOrdinal(level)}层级（${matched.label}）`
    }
    return `第${chineseOrdinal(level)}层级`
  })

  const onOutlineRuleFormatChange = (rule, patternKey) => {
    const option = outlineTitleFormatOptions.value.find((item) => item.pattern_key === patternKey)
    rule.pattern_key = patternKey
    rule.label = option?.label || patternKey
    resetOutlineDownstream()
  }

  const handleAddOutlineLevel = () => {
    const firstOption = outlineTitleFormatOptions.value[0] || { pattern_key: '', label: '' }
    outlineLevelRules.value.push({
      level_index: outlineLevelRules.value.length + 1,
      pattern_key: firstOption.pattern_key,
      label: firstOption.label
    })
    renumberOutlineRules()
    resetOutlineDownstream()
  }

  const handleRemoveOutlineLevel = (index) => {
    outlineLevelRules.value.splice(index, 1)
    renumberOutlineRules()
    resetOutlineDownstream()
  }

  const switchOutlineFile = (fileId) => {
    outlineActiveFileId.value = Number(fileId)
    syncActiveFileEditorState(activeOutlineProfile.value || {})
  }

  const handlePrevOutlineFile = () => {
    const index = outlineActiveFileIndex.value
    if (index <= 0) return
    switchOutlineFile(outlineBidConfirmFiles.value[index - 1].file_id)
  }

  const handleNextOutlineFile = () => {
    const index = outlineActiveFileIndex.value
    if (index < 0 || index >= outlineBidConfirmFiles.value.length - 1) return
    switchOutlineFile(outlineBidConfirmFiles.value[index + 1].file_id)
  }

  const refreshOutlinePendingFiles = async () => {
    if (!outlineCurrentTaskId.value) return
    const result = await getTaskOutlineFiles(outlineCurrentTaskId.value)
    const payload = result.data || {}
    outlineConfirmFiles.value = payload.files || outlineConfirmFiles.value
    outlinePendingFiles.value = payload.pending_files || []
  }

  const openOutlineDialogFromSnapshot = (payload = {}) => {
    outlineViewReadonly.value = true
    outlineCurrentTaskId.value = null
    outlineProfiles.value = payload.profiles || []
    outlineConfirmFiles.value = payload.files || []
    outlinePendingFiles.value = payload.pending_files || []
    outlineTitleFormatOptions.value = payload.title_format_options || []
    const defaultFile =
      outlineBidConfirmFiles.value[0] ||
      outlineConfirmFiles.value.find((item) => item.file_type === 'bid') ||
      outlineConfirmFiles.value[0]
    outlineActiveFileId.value = defaultFile?.file_id || outlineProfiles.value[0]?.file_id || null
    const activeProfile =
      outlineProfiles.value.find((item) => Number(item.file_id) === Number(outlineActiveFileId.value)) ||
      outlineProfiles.value[0] ||
      {}
    syncActiveFileEditorState(activeProfile)
    // History confirm view should expose strategy/preview regions when present.
    outlineRegion3Visible.value = true
    outlineRegion4Visible.value = !!activeProfile?.preview_result
    outlineSelectedPreview.value = activeProfile?.preview_result || null
    outlineConfirmDialogVisible.value = true
  }

  const loadOutlineDialogData = async () => {
    const taskId = evaluationTask.value?.task_id || evaluationTask.value?.id
    if (!taskId) {
      ElMessage.warning('当前任务尚未创建，无法查看大纲识别结果')
      return
    }
    outlineViewReadonly.value = false
    outlineCurrentTaskId.value = taskId
    outlineDialogLoading.value = true
    try {
      const [outlineResult, filesResult] = await Promise.all([
        getTaskOutline(taskId),
        getTaskOutlineFiles(taskId)
      ])
      const payload = outlineResult.data || {}
      const filesPayload = filesResult.data || {}
      outlineProfiles.value = payload.profiles || []
      outlineConfirmFiles.value = filesPayload.files || []
      outlinePendingFiles.value = filesPayload.pending_files || payload.pending_files || []
      outlineTitleFormatOptions.value = payload.title_format_options || []
      const defaultFile =
        outlineBidConfirmFiles.value[0] ||
        outlineConfirmFiles.value.find((item) => item.file_type === 'bid') ||
        outlineConfirmFiles.value[0]
      outlineActiveFileId.value = defaultFile?.file_id || outlineProfiles.value[0]?.file_id || null
      const activeProfile =
        outlineProfiles.value.find((item) => Number(item.file_id) === Number(outlineActiveFileId.value)) ||
        outlineProfiles.value[0] ||
        {}
      syncActiveFileEditorState(activeProfile)
      outlineConfirmDialogVisible.value = true
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleReRecognizeOutline = async () => {
    if (!outlineCurrentTaskId.value) return
    outlineDialogLoading.value = true
    try {
      const result = await recognizeTaskOutline(outlineCurrentTaskId.value)
      const payload = result.data || {}
      outlineProfiles.value = payload.profiles || []
      if (payload.title_format_options?.length) {
        outlineTitleFormatOptions.value = payload.title_format_options
      }
      await refreshOutlinePendingFiles()
      const activeProfile =
        outlineProfiles.value.find((item) => Number(item.file_id) === Number(outlineActiveFileId.value)) ||
        outlineProfiles.value[0] ||
        {}
      syncActiveFileEditorState(activeProfile)
      ElMessage.success('标题重新识别完成，已刷新当前文件大纲与默认层级规则')
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleSaveOutlineRules = async () => {
    if (!outlineCurrentTaskId.value || !outlineActiveFileId.value) return
    const rules = validOutlineLevelRules()
    if (!rules.length) {
      ElMessage.warning('请至少配置1条标题层级规则')
      return
    }
    outlineDialogLoading.value = true
    try {
      const result = await saveFileOutlineRules(outlineCurrentTaskId.value, outlineActiveFileId.value, {
        level_rules: rules
      })
      const payload = result.data || {}
      if (payload.profile) {
        applyOutlineProfileUpdate(payload.profile)
      }
      await refreshOutlinePendingFiles()
      resetOutlineDownstream()
      ElMessage.success('已保存当前文件规则并重新生成大纲')
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleConfirmLevelRules = async () => {
    if (!outlineCurrentTaskId.value || !outlineActiveFileId.value) return
    const rules = validOutlineLevelRules()
    if (!rules.length) {
      ElMessage.warning('请至少配置1条标题层级规则')
      return
    }
    outlineDialogLoading.value = true
    try {
      const result = await confirmFileOutlineRules(outlineCurrentTaskId.value, outlineActiveFileId.value, {
        level_rules: rules
      })
      const payload = result.data || {}
      if (payload.profile) {
        applyOutlineProfileUpdate(payload.profile)
      }
      await refreshOutlinePendingFiles()
      if (!rules.some((rule) => Number(rule.level_index) === Number(outlineSelectedChunkLevel.value))) {
        outlineSelectedChunkLevel.value = rules[0].level_index
      }
      outlineRegion3Visible.value = true
      outlineRegion4Visible.value = false
      outlineSelectedPreview.value = null
      ElMessage.success('已确认当前文件标题层级规则，请选择切片层级')
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleConfirmChunkStrategy = async () => {
    if (!outlineCurrentTaskId.value || !outlineActiveFileId.value) return
    const rules = validOutlineLevelRules()
    if (!rules.length) {
      ElMessage.warning('请至少配置1条标题层级规则')
      return
    }
    if (!outlineRegion3Visible.value) {
      ElMessage.warning('请先确认当前文件的标题层级规则')
      return
    }
    outlineDialogLoading.value = true
    try {
      const result = await confirmFileChunkStrategy(outlineCurrentTaskId.value, outlineActiveFileId.value, {
        level_rules: rules,
        selected_chunk_level: outlineSelectedChunkLevel.value
      })
      const payload = result.data || {}
      if (payload.profile) {
        applyOutlineProfileUpdate(payload.profile)
      }
      outlineSelectedPreview.value = payload.preview || payload.profile?.preview_result || null
      outlineRegion4Visible.value = true
      await refreshOutlinePendingFiles()
      ElMessage.success('已确认当前文件切片策略')
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleContinueEvaluation = async () => {
    if (!outlineCurrentTaskId.value) return
    if (!outlineAllBidFilesConfirmed.value) {
      const lines = (outlinePendingFiles.value || []).map(
        (item) => `${item.file_name || `文件#${item.file_id}`}：${item.reason || '未完成确认'}`
      )
      ElMessage.warning(
        lines.length
          ? `以下投标文件尚未完成大纲与切片策略确认：\n${lines.join('\n')}`
          : '请先完成所有投标文件的标题层级规则与切片策略确认'
      )
      return
    }
    outlineDialogLoading.value = true
    try {
      await confirmAllOutlineStrategies(outlineCurrentTaskId.value, {})
      const resumeResult = await resumeEvaluation(projectId, {
        tenderFileIds: selectedTenderFileIds.value,
        bidFileIds: selectedBidFileIds.value,
        historyRunId: liveHistoryRunId.value || selectedHistoryRunId.value || null
      })
      evaluationTask.value = resumeResult.data
      outlineConfirmDialogVisible.value = false
      resetOutlineDownstream()
      outlineAutoOpenedKey.value = `${outlineCurrentTaskId.value}`
      ElMessage.success('已继续执行评标流程')
      startEvaluationPolling()
    } catch (error) {
      const pending = error?.response?.data?.data?.pending_files || []
      if (pending.length) {
        outlinePendingFiles.value = pending
        const lines = pending.map(
          (item) => `${item.file_name || `文件#${item.file_id}`}：${item.reason || '未完成确认'}`
        )
        ElMessage.warning(`以下投标文件尚未完成大纲与切片策略确认：\n${lines.join('\n')}`)
      }
    } finally {
      outlineDialogLoading.value = false
    }
  }

  const handleExtractScoreItems = async (row) => {
    const target = row || firstTenderFile.value
    if (!target) {
      ElMessage.warning('请先上传招标文件')
      return
    }
    scoreItemLoadingMap.value = { ...scoreItemLoadingMap.value, [target.id]: true }
    try {
      const result = await extractScoreItems(target.id)
      const warnings = result.data?.cleanup?.quality_warnings || []
      if (warnings.length) {
        ElMessage.warning(`提取到 ${result.data?.total || 0} 个评分单元，另有 ${warnings.length} 条质量提示；可继续评标，请核对原表格`)
      } else {
        ElMessage.success(`评分规则提取成功，共 ${result.data?.total || 0} 个最小评分单元`)
      }
    } finally {
      scoreItemLoadingMap.value = { ...scoreItemLoadingMap.value, [target.id]: false }
    }
  }

  const showScoreRuleTree = async (row) => {
    // With a row: that tender Excel only. Without: all selected tender Excels as separate aspects.
    if (!row && !firstTenderFile.value) {
      ElMessage.warning('请先上传招标文件')
      return
    }
    pruneEvaluationFileSelection()
    const taskId = evaluationTask.value?.task_id || evaluationTask.value?.id
    const selectionHash = evaluationTask.value?.selection_hash
    if (!taskId && !selectionHash) {
      if (!hasValidEvaluationSelection.value) {
        ElMessage.warning('请先选择招标文件和投标文件组合后再查看评分规则')
        return
      }
      ElMessage.warning('当前文件组合尚未执行评标，暂无评分规则可查看')
      return
    }
    if (!selectionMatchesEvaluationTask.value) {
      ElMessage.warning('当前所选文件组合与评标任务不一致，请刷新页面后再查看')
      return
    }

    scoreItemsDialogVisible.value = true
    scoreItemsLoading.value = true
    try {
      const query = row?.id ? { fileId: row.id } : {}
      const result = taskId
        ? await getScoreRuleTreeByTask(taskId, query)
        : await getScoreRuleTreeByProject(projectId, {
            selectionHash,
            ...query
          })
      scoreRuleTree.value = result.data || []
      if (!scoreRuleTree.value.length) {
        ElMessage.warning('当前任务暂无评分规则，请先执行提取评分规则步骤')
      }
    } finally {
      scoreItemsLoading.value = false
    }
  }

  const aspectNodeMaxScore = (node) => {
    if (!node) return 0
    if (node.max_score != null && node.max_score !== '' && (Number(node.max_score) !== 0 || node.min_score != null)) {
      return Number(node.max_score)
    }
    return (node.children || []).reduce((sum, child) => sum + aspectNodeMaxScore(child), 0)
  }

  const aspectNodeMinScore = (node) => {
    if (!node) return 0
    if (node.min_score != null && node.min_score !== '') return Number(node.min_score)
    return (node.children || []).reduce((sum, child) => sum + aspectNodeMinScore(child), 0)
  }

  const handleExtractStructuredRules = async (row) => {
    const target = row || firstTenderFile.value
    if (!target) {
      ElMessage.warning('请先上传招标文件')
      return
    }
    scoreItemLoadingMap.value = { ...scoreItemLoadingMap.value, [target.id]: true }
    try {
      const selectionHash = evaluationTask.value?.selection_hash || null
      const evaluationTaskId = evaluationTask.value?.task_id || evaluationTask.value?.id || null
      const result = await extractStructuredRules(target.id, { selectionHash, evaluationTaskId })
      ElMessage.success(`结构化规则解析完成，共 ${result.data?.total || 0} 条`)
    } finally {
      scoreItemLoadingMap.value = { ...scoreItemLoadingMap.value, [target.id]: false }
    }
  }

  const showStructuredRules = async (row) => {
    const target = row || firstTenderFile.value
    if (!target) {
      ElMessage.warning('请先上传招标文件')
      return
    }
    structuredRulesDialogVisible.value = true
    structuredRulesLoading.value = true
    try {
      const selectionHash = evaluationTask.value?.selection_hash || null
      const evaluationTaskId = evaluationTask.value?.task_id || evaluationTask.value?.id || null
      const result = await getFileStructuredRules(target.id, { selectionHash, evaluationTaskId })
      structuredRules.value = result.data || []
      if (!structuredRules.value.length) {
        ElMessage.warning('暂无结构化评分规则，请先执行“提取结构化规则”')
      }
    } finally {
      structuredRulesLoading.value = false
    }
  }

  const showStructuredRuleEdit = (row) => {
    selectedStructuredRule.value = {
      ...row,
      max_score: Number(row.max_score || 0)
    }
    structuredRuleEditDialogVisible.value = true
  }

  const saveStructuredRuleEdit = async () => {
    if (!selectedStructuredRule.value?.id) return
    structuredRuleSaving.value = true
    try {
      const payload = {
        item_name: selectedStructuredRule.value.item_name,
        category: selectedStructuredRule.value.category,
        sub_category: selectedStructuredRule.value.sub_category,
        score_mode: selectedStructuredRule.value.score_mode,
        is_objective: selectedStructuredRule.value.is_objective,
        max_score: selectedStructuredRule.value.max_score,
        rule_text: selectedStructuredRule.value.rule_text,
        evidence_required: selectedStructuredRule.value.evidence_required,
        structured_json: selectedStructuredRule.value.structured_json,
        correction_note: selectedStructuredRule.value.correction_note,
        mapping_status: 'manual_confirmed'
      }
      const result = await updateStructuredRule(selectedStructuredRule.value.id, payload)
      const updated = result.data
      structuredRules.value = structuredRules.value.map((item) =>
        item.id === updated.id ? updated : item
      )
      structuredRuleEditDialogVisible.value = false
      ElMessage.success('结构化规则已保存')
    } finally {
      structuredRuleSaving.value = false
    }
  }

  const handleSearchEvidence = async () => {
    evidenceSearching.value = true
    try {
      const result = await searchProjectEvidence(projectId)
      ElMessage.success(
        result.message === 'success' ? `证据检索完成，共 ${result.data?.total || 0} 条` : result.message
      )
    } finally {
      evidenceSearching.value = false
    }
  }

  const handleIndexVectors = async () => {
    vectorIndexing.value = true
    try {
      ElMessage.info({
        message: '正在建立向量索引，首次运行需要下载和加载模型，可能需要数分钟，请勿关闭页面。',
        duration: 8000
      })
      const result = await indexProjectBidChunks(projectId)
      ElMessage.success(`向量索引完成，共 ${result.data?.indexed_count || 0} 个切片`)
    } catch (error) {
      if (error.code === 'ECONNABORTED' || error.message?.includes('timeout')) return
    } finally {
      vectorIndexing.value = false
    }
  }

  const handleVectorSearchEvidence = async () => {
    vectorSearching.value = true
    try {
      const result = await searchProjectVector(projectId, true)
      ElMessage.success(
        result.message === 'success' ? `Reranker精排检索完成，共 ${result.data?.total || 0} 条` : result.message
      )
    } finally {
      vectorSearching.value = false
    }
  }

  const showEvidenceResults = async () => {
    evidenceLoading.value = true
    try {
      const selectionHash = evaluationTask.value?.selection_hash || null
      const evaluationTaskId = evaluationTask.value?.task_id || evaluationTask.value?.id || null

      if (!selectionHash && !evaluationTaskId) {
        ElMessage.warning('当前文件组合尚未执行 Reranker 精排检索，暂无证据结果可查看')
        evidenceCandidates.value = []
        evidenceDialogVisible.value = false
        return
      }

      evidenceDialogVisible.value = true
      evidenceViewScope.value = {
        selectionHash,
        evaluationTaskId,
        tenderFileIds: [...selectedTenderFileIds.value],
        bidFileIds: [...selectedBidFileIds.value]
      }

      const result = await getProjectEvidenceScoped(projectId, {
        selectionHash,
        evaluationTaskId
      })
      evidenceCandidates.value = result.data || []
    } finally {
      evidenceLoading.value = false
    }
  }

  const showEvidenceDetail = (row) => {
    selectedEvidence.value = row
    evidenceDetailDialogVisible.value = true
  }

  const loadScoreResults = async () => {
    scoreResultsLoading.value = true
    try {
      if (isViewingHistory.value && selectedHistoryRunId.value) {
        const result = await getEvaluationHistoryResults(projectId, selectedHistoryRunId.value, {
          silent: true
        })
        reviewWorkbench.value = result.data || null
        aiScoreResults.value = result.data?.score_results || []
        return
      }
      // Results preview tab is history-driven; without a selected history run keep empty.
      if (activeTab.value === 'results') {
        reviewWorkbench.value = null
        aiScoreResults.value = []
        return
      }
      pruneEvaluationFileSelection()
      const result = await getReviewWorkbench(projectId, {
        tenderFileIds: selectedTenderFileIds.value,
        bidFileIds: selectedBidFileIds.value,
        light: true
      })
      reviewWorkbench.value = result.data || null
      aiScoreResults.value = result.data?.score_results || []
    } catch (error) {
      reviewWorkbench.value = null
      aiScoreResults.value = []
      logRequestError(error, '加载评审工作台失败')
    } finally {
      scoreResultsLoading.value = false
    }
  }

  const patchReviewWorkbenchResult = (updated) => {
    if (!reviewWorkbench.value) return
    const scoreResults = reviewWorkbench.value.score_results || []
    reviewWorkbench.value = {
      ...reviewWorkbench.value,
      score_results: scoreResults.map((item) => (item.id === updated.id ? updated : item))
    }
    const patchTree = (nodes) => {
      for (const node of nodes || []) {
        if (node.score_item_id === updated.score_item_id) {
          node.ai_score_result = updated
          node.review_status = updated.risk_warning ? 'risk' : updated.review_status || 'pending'
          if (updated.review_status === 'confirmed') node.review_status = 'confirmed'
          if (updated.review_status === 'adjusted') node.review_status = 'adjusted'
        }
        if (node.children?.length) patchTree(node.children)
      }
    }
    patchTree(reviewWorkbench.value.score_tree)
    let aiTotal = 0
    let finalTotal = 0
    let riskCount = 0
    for (const item of reviewWorkbench.value.score_results) {
      aiTotal += Number(item.suggested_score || 0)
      const f = item.final_score != null && item.final_score !== '' ? item.final_score : item.suggested_score
      finalTotal += Number(f || 0)
      if (item.risk_warning && String(item.risk_warning).trim()) riskCount += 1
    }
    reviewWorkbench.value.summary = {
      ...reviewWorkbench.value.summary,
      ai_total_score: aiTotal,
      final_total_score: finalTotal,
      risk_count: riskCount
    }
  }

  const handleGenerateAIScore = async () => {
    aiScoringLoading.value = true
    try {
      ElMessage.info({
        message: '正在调用内网大模型生成AI评分建议，请勿关闭页面。',
        duration: 8000
      })
      const result = await scoreProject(projectId)
      const failedItems = result.data?.failed_items || []
      const failedCount = failedItems.length
      if (failedCount > 0) {
        const successCount = result.data?.success_count ?? (result.data?.total || 0) - failedCount
        ElMessage.warning(
          `部分失败，需人工处理：成功 ${successCount} 项，失败 ${failedCount} 项。可点击「查看失败明细」查看详情。`
        )
      } else {
        ElMessage.success(`AI评分完成，共 ${result.data?.total || 0} 项`)
      }
      await loadScoreResults()
    } finally {
      aiScoringLoading.value = false
    }
  }

  const resolveExportFileIds = () => {
    const historyRunId = viewHistoryRunId.value || null
    if (historyRunId && selectedHistorySummary.value) {
      return {
        tenderFileIds: [...(selectedHistorySummary.value.tender_file_ids || [])],
        bidFileIds: [...(selectedHistorySummary.value.bid_file_ids || [])],
        selectionHash:
          selectedHistorySummary.value.selection_hash || reviewWorkbench.value?.selection_hash,
        historyRunId
      }
    }
    if (historyRunId) {
      return {
        tenderFileIds: [...selectedTenderFileIds.value],
        bidFileIds: [...selectedBidFileIds.value],
        selectionHash: reviewWorkbench.value?.selection_hash,
        historyRunId
      }
    }
    return {
      tenderFileIds: [...selectedTenderFileIds.value],
      bidFileIds: [...selectedBidFileIds.value],
      selectionHash: reviewWorkbench.value?.selection_hash,
      historyRunId: null
    }
  }

  const handleExportExcel = async () => {
    const { tenderFileIds, bidFileIds, selectionHash, historyRunId } = resolveExportFileIds()
    if (!historyRunId) {
      ElMessage.warning('请先选择一条历史评标记录后再导出')
      return
    }
    excelExporting.value = true
    try {
      await downloadProjectExcel(projectId, {
        tenderFileIds,
        bidFileIds,
        selectionHash,
        historyRunId
      })
      ElMessage.success('Excel 评分表已下载')
    } finally {
      excelExporting.value = false
    }
  }

  const handleExportWord = async () => {
    const { tenderFileIds, bidFileIds, selectionHash, historyRunId } = resolveExportFileIds()
    if (!historyRunId) {
      ElMessage.warning('请先选择一条历史评标记录后再导出')
      return
    }
    wordExporting.value = true
    try {
      await downloadProjectWord(projectId, {
        tenderFileIds,
        bidFileIds,
        selectionHash,
        historyRunId
      })
      ElMessage.success('Word 评标报告已下载')
    } finally {
      wordExporting.value = false
    }
  }

  const goToEvaluationTab = () => {
    activeTab.value = 'evaluation'
  }

  const openReportFromResults = async () => {
    const targetId = viewHistoryRunId.value || selectedHistoryRunId.value
    if (targetId) {
      await selectHistoryRun(targetId, { force: true, reason: 'open_report' })
    }
    activeTab.value = 'report'
  }

  const findHistorySummaryById = (historyRunId) => {
    const id = Number(historyRunId)
    if (!id) return null
    const flat = evaluationHistoryItems.value.find((item) => item.history_run_id === id)
    if (flat) return flat
    for (const group of evaluationHistoryGroups.value || []) {
      for (const item of group.runs || []) {
        if (item.history_run_id === id) return item
        const peer = (item.same_config_runs || []).find((row) => row.history_run_id === id)
        if (peer) return peer
      }
    }
    return (activeRunningRuns.value || []).find((item) => item.history_run_id === id) || null
  }

  const findLatestHistoryForCurrentConfig = () => {
    const tenderSet = new Set((selectedTenderFileIds.value || []).map(Number))
    const bidSet = new Set((selectedBidFileIds.value || []).map(Number))
    if (!tenderSet.size || !bidSet.size) return null
    const selectedModels = evaluationModelSelection.value?.selected || {}
    const wanted = ['llm', 'document_parse', 'embedding', 'reranker']
      .map((key) => `${key}=${selectedModels[key] || ''}`)
      .join('|')

    const candidates = []
    for (const group of evaluationHistoryGroups.value || []) {
      const groupTender = new Set((group.tender_file_ids || []).map(Number))
      const groupBid = new Set((group.bid_file_ids || []).map(Number))
      if (groupTender.size !== tenderSet.size || groupBid.size !== bidSet.size) continue
      let sameFiles = true
      for (const id of tenderSet) {
        if (!groupTender.has(id)) {
          sameFiles = false
          break
        }
      }
      if (!sameFiles) continue
      for (const id of bidSet) {
        if (!groupBid.has(id)) {
          sameFiles = false
          break
        }
      }
      if (!sameFiles) continue
      for (const run of group.runs || []) {
        const runModels = run?.model_selection?.effective || run?.model_selection?.selected || {}
        const fingerprint =
          run.model_fingerprint ||
          ['llm', 'document_parse', 'embedding', 'reranker']
            .map((key) => `${key}=${runModels[key] || ''}`)
            .join('|')
        if (fingerprint === wanted) {
          candidates.push(run)
        }
      }
    }
    if (!candidates.length) return null
    // Latest execution wins (by history_run_id), including running/failed records.
    candidates.sort(
      (a, b) => Number(b.history_run_id || 0) - Number(a.history_run_id || 0)
    )
    return candidates[0]
  }

  const applyHistoryFilesToDraft = (summary) => {
    const tenderIds = (summary?.tender_file_ids || []).map(Number).filter(Boolean)
    const bidIds = (summary?.bid_file_ids || []).map(Number).filter(Boolean)
    const tenderIdSet = new Set(tenderFiles.value.map((file) => file.id))
    const bidIdSet = new Set(bidFiles.value.map((file) => file.id))
    const existingTender = tenderIds.filter((id) => tenderIdSet.has(id))
    const existingBid = bidIds.filter((id) => bidIdSet.has(id))
    const missingTender = tenderIds.length - existingTender.length
    const missingBid = bidIds.length - existingBid.length
    selectedTenderFileIds.value = [...existingTender]
    selectedBidFileIds.value = [...existingBid]
    if (missingTender > 0 || missingBid > 0) {
      ElMessage.warning(
        `该历史记录中有 ${missingTender + missingBid} 个文件当前项目已不可用，已按可访问文件同步勾选；历史评分结果仍完整可见。`
      )
    }
  }

  const applyHistoryModelsToDraft = (summaryOrDetail) => {
    const selection =
      summaryOrDetail?.model_selection ||
      summaryOrDetail?.context?.model_selection ||
      null
    if (!selection) return
    historyModelApplySeq += 1
    historyModelApplyRequest.value = {
      seq: historyModelApplySeq,
      source: 'history',
      selection
    }
    const effective = selection.effective || selection.selected || {}
    evaluationModelSelection.value = {
      selected: { ...effective },
      sources: { ...(selection.sources || {}) },
      manual_overrides: { ...effective }
    }
  }

  const clearHistorySelectionForConfigMismatch = () => {
    selectedHistoryRunId.value = null
    historyTaskView.value = null
    workbenchBoundHistoryRunId.value = null
    boundRunDetail.value = null
    reviewWorkbench.value = null
    aiScoreResults.value = []
    try {
      sessionStorage.removeItem(HISTORY_STORAGE_KEY)
    } catch {
      /* ignore */
    }
  }

  /**
   * Rule D: user changed files/models → drop mismatched checkmark, rematch latest
   * combo (files + model fingerprint), auto-select if found, else show not-started.
   *
   * Rule C deselect sets suppressHistoryAutoMatch so we do NOT immediately
   * re-check the same combo; user file/model edits clear that suppress first.
   */
  const rematchHistoryForCurrentConfig = async ({ reason = 'user_config_change' } = {}) => {
    if (historyConfigSyncDepth > 0) return
    const userDriven =
      reason === 'user_file_change' ||
      reason === 'user_model_change' ||
      reason === 'user_config_change'
    if (userDriven) {
      suppressHistoryAutoMatch = false
    } else if (suppressHistoryAutoMatch) {
      return
    }

    if (!hasValidEvaluationSelection.value) {
      clearHistorySelectionForConfigMismatch()
      return
    }

    const match = await refreshEvaluationHistoryMatch({ silent: true })
    const latestSameId = match?.latest_same_config_history_run_id
      ? Number(match.latest_same_config_history_run_id)
      : null
    const latest =
      (latestSameId && findHistorySummaryById(latestSameId)) || findLatestHistoryForCurrentConfig()
    const targetId = latest?.history_run_id ? Number(latest.history_run_id) : latestSameId

    // Current checkmark belongs to a different files+model combo → clear it.
    if (selectedHistoryRunId.value && Number(selectedHistoryRunId.value) !== Number(targetId || 0)) {
      clearHistorySelectionForConfigMismatch()
    }

    if (targetId) {
      if (Number(selectedHistoryRunId.value) === Number(targetId)) {
        // Already the correct latest combo; refresh bound detail if needed.
        if (!boundRunDetail.value || Number(boundRunDetail.value.history_run_id) !== Number(targetId)) {
          await selectHistoryRun(targetId, {
            force: true,
            skipConfigSync: true,
            reason: `auto_rematch:${reason}`
          })
        }
        return
      }
      await selectHistoryRun(targetId, {
        force: true,
        skipConfigSync: true,
        reason: `auto_rematch:${reason}`
      })
      return
    }

    // No history for this exact combo — keep files/models, show not-started live state.
    clearHistorySelectionForConfigMismatch()
    await fetchEvaluationTask({ silent: true })
  }

  const stopHistoryPolling = () => {
    if (!historyPollTimer) return
    window.clearInterval(historyPollTimer)
    historyPollTimer = null
  }

  const startHistoryPolling = () => {
    if (historyPollTimer) return
    historyPollTimer = window.setInterval(() => {
      loadEvaluationHistory({ silent: true, refreshSelected: true })
    }, 2500)
  }

  const loadEvaluationHistory = async ({ silent = true, refreshSelected = false } = {}) => {
    evaluationHistoryLoading.value = !silent
    try {
      const result = await listEvaluationHistory(projectId, { silent })
      const groups = result.data?.groups || []
      const items = result.data?.items || []
      evaluationHistoryGroups.value = groups
      evaluationHistoryItems.value = items.length
        ? items
        : groups.flatMap((group) => group.runs || [])
      activeRunningRuns.value = result.data?.active_runs || evaluationHistoryItems.value.filter(
        (item) => item.is_active
      )
      evaluationHistoryError.value = ''
      if (activeRunningRuns.value.length) {
        startHistoryPolling()
      } else {
        stopHistoryPolling()
      }
      if (refreshSelected && selectedHistoryRunId.value) {
        try {
          const detailResult = await getEvaluationHistoryDetail(
            projectId,
            selectedHistoryRunId.value,
            { silent: true }
          )
          const detail = detailResult.data || {}
          const ctx = detail.context || {}
          historyTaskView.value = {
            ...detail,
            status: detail.status || historyTaskView.value?.status || 'completed',
            raw_status: detail.raw_status || detail.status || 'completed',
            progress_percent: detail.progress_percent ?? historyTaskView.value?.progress_percent,
            steps: detail.steps || historyTaskView.value?.steps || [],
            context: ctx,
            ai_score_progress:
              detail.ai_score_progress ||
              ctx.ai_score_progress ||
              historyTaskView.value?.ai_score_progress ||
              null,
            improvement_progress:
              detail.improvement_progress ||
              ctx.improvement_progress ||
              historyTaskView.value?.improvement_progress ||
              null,
            model_selection: detail.model_selection || null,
            is_history: true,
            is_active: Boolean(detail.is_active),
            history_run_id: detail.history_run_id || selectedHistoryRunId.value
          }
          rememberExecutionProgress(historyTaskView.value)
        } catch {
          /* keep previous view */
        }
      }
      const knownIds = new Set()
      for (const item of evaluationHistoryItems.value) {
        knownIds.add(item.history_run_id)
        for (const peer of item.same_config_runs || []) {
          knownIds.add(peer.history_run_id)
        }
      }
      if (selectedHistoryRunId.value && !knownIds.has(selectedHistoryRunId.value)) {
        // Selected row may have been superseded by a newer same-config run (display dedupe).
        // Keep selection if it is still an active run not in the latest-only cards.
        const stillActive = (activeRunningRuns.value || []).some(
          (item) => item.history_run_id === selectedHistoryRunId.value
        )
        if (stillActive) {
          return
        }
        let previous = historyTaskView.value
        if (!previous?.model_selection) {
          try {
            const detailResult = await getEvaluationHistoryDetail(
              projectId,
              selectedHistoryRunId.value,
              { silent: true }
            )
            previous = detailResult.data || null
          } catch {
            previous = null
          }
        }
        const previousModels =
          previous?.model_selection?.effective || previous?.model_selection?.selected || {}
        const previousFingerprint = ['llm', 'document_parse', 'embedding', 'reranker']
          .map((key) => `${key}=${previousModels[key] || ''}`)
          .join('|')
        const tenderIds = previous?.tender_file_ids || []
        const bidIds = previous?.bid_file_ids || []
        let replacement = null
        for (const group of groups) {
          const groupTender = new Set((group.tender_file_ids || []).map(Number))
          const groupBid = new Set((group.bid_file_ids || []).map(Number))
          const sameTender =
            groupTender.size === new Set(tenderIds.map(Number)).size &&
            tenderIds.every((id) => groupTender.has(Number(id)))
          const sameBid =
            groupBid.size === new Set(bidIds.map(Number)).size &&
            bidIds.every((id) => groupBid.has(Number(id)))
          if (!sameTender || !sameBid) continue
          replacement =
            (group.runs || []).find((run) => run.model_fingerprint === previousFingerprint) || null
          if (replacement) break
        }
        if (replacement?.history_run_id) {
          await selectHistoryRun(replacement.history_run_id, {
            force: true,
            skipConfigSync: true,
            reason: 'history_refreshed_latest'
          })
        } else if (!previous?.is_active) {
          selectedHistoryRunId.value = null
          historyTaskView.value = null
          try {
            sessionStorage.removeItem(HISTORY_STORAGE_KEY)
          } catch {
            /* ignore */
          }
        }
      }
    } catch (error) {
      evaluationHistoryError.value = '历史评标记录加载失败'
      if (!silent) {
        ElMessage.warning(evaluationHistoryError.value)
      }
    } finally {
      evaluationHistoryLoading.value = false
    }
  }

  const exitHistoryView = ({ reloadLiveResults = true, manualDeselect = false } = {}) => {
    const seq = ++historyLoadSeq
    // Capture full detail BEFORE clearing checkbox selection so Entry B (files/models)
    // continues showing the same execution's steps/progress/results.
    if (historyTaskView.value) {
      rememberExecutionProgress(historyTaskView.value)
      boundRunDetail.value = {
        ...historyTaskView.value,
        history_run_id:
          historyTaskView.value.history_run_id || workbenchBoundHistoryRunId.value
      }
    }
    selectedHistoryRunId.value = null
    historyTaskView.value = null
    historyStepViewDialogVisible.value = false
    historyStepViewMeta.value = null
    outlineConfirmDialogVisible.value = false
    outlineViewReadonly.value = false
    if (manualDeselect) {
      suppressHistoryAutoMatch = true
    }
    try {
      sessionStorage.removeItem(HISTORY_STORAGE_KEY)
    } catch {
      /* ignore */
    }
    // Results tab: keep bound run results if we still have the same execution id.
    const keepBoundResults = Boolean(workbenchBoundHistoryRunId.value && boundRunDetail.value)
    if (!keepBoundResults) {
      reviewWorkbench.value = null
      aiScoreResults.value = []
    }
    // Refresh live task so serialize_task hydrate (same history_run_id) fills gaps.
    Promise.resolve()
      .then(() => fetchEvaluationTask({ silent: true }))
      .then(() => {
        if (seq !== historyLoadSeq) return
        if (evaluationTask.value) {
          const liveId = Number(
            evaluationTask.value.history_run_id ||
              evaluationTask.value.context?.history_run_id ||
              0
          )
          // Only merge live into the same bound execution — never replace with another run.
          if (!workbenchBoundHistoryRunId.value || liveId === Number(workbenchBoundHistoryRunId.value)) {
            rememberExecutionProgress(evaluationTask.value)
          }
        }
        if (!reloadLiveResults || activeTab.value === 'results') return
        if (keepBoundResults && workbenchBoundHistoryRunId.value) {
          return getEvaluationHistoryResults(projectId, workbenchBoundHistoryRunId.value, {
            silent: true
          })
            .then((resultsResult) => {
              if (seq !== historyLoadSeq) return
              reviewWorkbench.value = resultsResult.data || null
              aiScoreResults.value = resultsResult.data?.score_results || []
            })
            .catch(() => loadScoreResults())
        }
        return loadScoreResults()
      })
      .catch(() => {
        /* live restore is best-effort */
      })
  }

  const closeHistoryBoundDialogs = () => {
    historyStepViewDialogVisible.value = false
    historyStepViewMeta.value = null
    outlineConfirmDialogVisible.value = false
    outlineViewReadonly.value = false
    scoreItemsDialogVisible.value = false
    evidenceDialogVisible.value = false
    scoreResultsDialogVisible.value = false
    resultDialogVisible.value = false
    chunksDialogVisible.value = false
  }

  const selectHistoryRun = async (
    historyRunId,
    { openResults = false, force = false, skipConfigSync = false, reason = 'history_selection' } = {}
  ) => {
    const normalizedId = historyRunId == null ? null : Number(historyRunId)
    if (!normalizedId) {
      exitHistoryView({ manualDeselect: true })
      return
    }
    // Click same record again → deselect (no business side effects beyond view state).
    if (!force && !openResults && selectedHistoryRunId.value === normalizedId) {
      exitHistoryView({ manualDeselect: true })
      return
    }

    const seq = ++historyLoadSeq
    selectedHistoryRunId.value = normalizedId
    // Manual selection must not be overwritten by auto-rematch / polling replacement.
    suppressHistoryAutoMatch = true
    closeHistoryBoundDialogs()
    try {
      sessionStorage.setItem(HISTORY_STORAGE_KEY, String(normalizedId))
    } catch {
      /* ignore */
    }
    try {
      const detailResult = await getEvaluationHistoryDetail(projectId, normalizedId, { silent: true })
      if (seq !== historyLoadSeq) return
      const detail = detailResult.data || {}
      const ctx = detail.context || {}
      historyTaskView.value = {
        ...detail,
        status: detail.status || detail.raw_status || 'completed',
        raw_status: detail.raw_status || detail.status || 'completed',
        progress_percent: detail.progress_percent ?? 0,
        steps: detail.steps || [],
        context: ctx,
        ai_score_progress: detail.ai_score_progress || ctx.ai_score_progress || null,
        improvement_progress:
          detail.improvement_progress || ctx.improvement_progress || null,
        model_selection: detail.model_selection || null,
        is_history: true,
        is_active: Boolean(detail.is_active),
        history_run_id: detail.history_run_id || normalizedId
      }
      rememberExecutionProgress(historyTaskView.value)
      // Keep refreshing an in-flight history card so AI/improvement bars update
      // even when the user stays on the selected history row.
      if (detail.is_active) {
        startHistoryPolling()
      }

      if (!skipConfigSync) {
        // Raise depth for the whole sync so file/model watchers do not treat
        // programmatic updates as user edits (prevents rematch loops).
        historyConfigSyncDepth += 1
        try {
          const summary = findHistorySummaryById(normalizedId) || detail
          clearParseResultCache()
          applyHistoryFilesToDraft(summary)
          applyHistoryModelsToDraft(detail)
          // Keep status/match hints in sync without treating this as a user edit.
          await refreshEvaluationHistoryMatch({ silent: true })
          if (seq !== historyLoadSeq) return
          if (activeTab.value === 'evaluation') {
            await loadEvaluationStatus({ silent: true, skipFilesRefresh: true })
          }
        } finally {
          // Flush nested watcher microtasks before releasing the guard.
          await Promise.resolve()
          await Promise.resolve()
          historyConfigSyncDepth = Math.max(0, historyConfigSyncDepth - 1)
        }
      }

      // Results snapshot is created only after AI scoring. Missing snapshot must NOT
      // clear selectedHistoryRunId — that was why checkmarks vanished until AI score finished.
      try {
        const resultsResult = await getEvaluationHistoryResults(projectId, normalizedId, {
          silent: true
        })
        if (seq !== historyLoadSeq) return
        reviewWorkbench.value = resultsResult.data || null
        aiScoreResults.value = resultsResult.data?.score_results || []
      } catch (resultsError) {
        if (seq !== historyLoadSeq) return
        const httpStatus = resultsError?.response?.status
        const payload = resultsError?.response?.data?.data || resultsError?.response?.data || {}
        const missing =
          httpStatus === 404 ||
          payload?.status === 'missing' ||
          /缺少评分结果快照/.test(String(payload?.message || resultsError?.message || ''))
        if (missing) {
          reviewWorkbench.value = {
            status: 'missing',
            message: '评分结果快照尚未生成（AI评分完成前属正常情况）',
            history_run_id: normalizedId,
            score_tree: [],
            score_results: [],
            summary: {}
          }
          aiScoreResults.value = []
        } else {
          throw resultsError
        }
      }

      if (openResults) {
        activeTab.value = 'results'
      }
    } catch (error) {
      if (seq !== historyLoadSeq) return
      ElMessage.warning('加载历史评标失败')
      // Only clear selection when history *detail* itself failed — keep checkmark otherwise.
      exitHistoryView({ reloadLiveResults: false, manualDeselect: false })
    }
  }

  const openScorePreviewFromEvaluation = async () => {
    if (isViewingHistory.value && selectedHistoryRunId.value) {
      await selectHistoryRun(selectedHistoryRunId.value, { openResults: true, force: true })
      return
    }
    const context = evaluationTask.value?.context || {}
    if (liveEvaluationRawStatus.value !== 'completed' && !context.history_run_id) {
      ElMessage.warning('当前评标尚未完成，暂无评分结果预览')
      return
    }
    await loadEvaluationHistory({ silent: true })
    const taskHistoryId = context.history_run_id
    const runInstanceId = context.run_instance_id
    let targetId = taskHistoryId ? Number(taskHistoryId) : null
    if (!targetId && runInstanceId) {
      const byRun = evaluationHistoryItems.value.find(
        (item) => item.run_instance_id && item.run_instance_id === runInstanceId
      )
      targetId = byRun?.history_run_id || null
    }
    if (!targetId) {
      ElMessage.warning('尚未生成可查看的历史评分结果，请稍后刷新')
      return
    }
    await selectHistoryRun(targetId, { openResults: true, force: true })
  }

  const showAIScoreResults = async () => {
    scoreResultsDialogVisible.value = true
    await loadScoreResults()
  }

  const showAIScoreDetail = (row) => {
    selectedScoreResult.value = row
    scoreResultDetailDialogVisible.value = true
  }

  const updateScoreResult = (updated) => {
    aiScoreResults.value = aiScoreResults.value.map((item) => (item.id === updated.id ? updated : item))
    if (selectedScoreResult.value?.id === updated.id) {
      selectedScoreResult.value = updated
    }
    patchReviewWorkbenchResult(updated)
  }

  const confirmAIScore = async (row) => {
    const finalScore = row.final_score || row.suggested_score
    const result = await confirmScoreResult(row.id, {
      final_score: finalScore,
      review_status: 'confirmed',
      reviewer_comment: '同意AI建议'
    })
    ElMessage.success('评分已确认')
    updateScoreResult(result.data)
  }

  const adjustAIScore = async (row) => {
    let value
    try {
      const result = await ElMessageBox.prompt('请输入人工最终确认分', '调整分数', {
        confirmButtonText: '保存',
        cancelButtonText: '取消',
        inputValue: row.final_score || row.suggested_score,
        inputPattern: /^-?\d+(\.\d{1,2})?$/,
        inputErrorMessage: '请输入非负数字，最多两位小数'
      })
      value = result.value
    } catch {
      return
    }
    const result = await confirmScoreResult(row.id, {
      final_score: value,
      review_status: 'adjusted',
      reviewer_comment: '人工调整AI建议分'
    })
    ElMessage.success('评分已调整')
    updateScoreResult(result.data)
  }

  const buildEvaluationProgressSignature = (task) => {
    if (!task) return ''
    const stepsSig = (task.steps || []).map((step) => `${step.key}:${step.status}`).join('|')
    return `${task.status}|${task.update_time || ''}|${stepsSig}`
  }

  const updateEvaluationStallWarning = (task) => {
    const signature = buildEvaluationProgressSignature(task)
    const now = Date.now()
    if (signature !== evaluationLastProgressSignature.value) {
      evaluationLastProgressSignature.value = signature
      evaluationProgressUnchangedSince.value = now
      evaluationStuckWarning.value = false
      return
    }
    if (
      task?.status === 'running' &&
      evaluationProgressUnchangedSince.value &&
      now - evaluationProgressUnchangedSince.value >= EVALUATION_STALL_MS
    ) {
      evaluationStuckWarning.value = true
    }
  }

  const fetchEvaluationTask = async ({ silent = false, isPolling = false } = {}) => {
    if (isPolling && evaluationPollInFlight) {
      return
    }
    if (isPolling) {
      evaluationPollInFlight = true
    }
    try {
      pruneEvaluationFileSelection()
      const previousStatus = liveEvaluationRawStatus.value
      const result = await getEvaluationTask(
        projectId,
        {
          tenderFileIds: selectedTenderFileIds.value,
          bidFileIds: selectedBidFileIds.value,
          modelSelection: evaluationModelSelection.value
        },
        { silent: silent || isPolling, skipErrorToast: silent || isPolling }
      )
      evaluationTask.value = result.data
      if (evaluationTask.value) {
        rememberExecutionProgress(evaluationTask.value)
      }
      updateEvaluationStallWarning(evaluationTask.value)
      evaluationPollWarningShown = false
      const pollStatus =
        result.data?.raw_status || result.data?.status || liveEvaluationRawStatus.value
      if (pollStatus === 'running') {
        startEvaluationPolling()
      } else {
        stopEvaluationPolling()
        if (EVALUATION_TERMINAL_STATUSES.has(pollStatus)) {
          evaluationStuckWarning.value = false
        }
        if (
          previousStatus === 'running' &&
          (pollStatus === 'completed' || pollStatus === 'failed')
        ) {
          loadEvaluationHistory({ silent: true })
          if (activeTab.value === 'evaluation' && !isViewingHistory.value) {
            loadEvaluationStatus({ silent: true, skipFilesRefresh: true })
          }
        }
      }
    } catch (error) {
      if (!isRequestCanceled(error)) {
        logRequestError(error, isPolling ? '评标状态轮询失败' : '获取评标状态失败')
        if (isPolling && (evaluationRawStatus.value === 'running' || evaluationTask.value?.status === 'running')) {
          if (!evaluationPollWarningShown) {
            evaluationPollWarningShown = true
            ElMessage.warning('任务已提交，状态刷新失败，请稍后刷新页面查看。')
          }
        }
      }
      if (!isPolling) {
        stopEvaluationPolling()
      }
    } finally {
      if (isPolling) {
        evaluationPollInFlight = false
      }
    }
  }

  const startEvaluationPolling = () => {
    if (evaluationPollTimer) return
    evaluationPollTimer = window.setInterval(() => {
      fetchEvaluationTask({ silent: true, isPolling: true })
    }, 2000)
  }

  const stopEvaluationPolling = () => {
    if (!evaluationPollTimer) return
    window.clearInterval(evaluationPollTimer)
    evaluationPollTimer = null
  }

  const resetEvaluationDemoStats = (tenderCount = 0, bidCount = 0) => {
    evaluationDemoStats.value = {
      ...EMPTY_EVALUATION_DEMO_STATS,
      tender_file_count: tenderCount,
      bid_file_count: bidCount
    }
  }

  const loadEvaluationStatus = async ({
    silent = true,
    force = false,
    skipFilesRefresh = false
  } = {}) => {
    if (!projectId) return null

    if (evaluationStatusLoadPromise && !force) {
      return evaluationStatusLoadPromise
    }

    const seq = ++evaluationStatusLoadSeq
    evaluationPreflightLoading.value = true
    evaluationPreflightError.value = ''

    evaluationStatusLoadPromise = (async () => {
      try {
        if (skipFilesRefresh) {
          syncEvaluationFileSelection()
        } else {
          await fetchFiles({ silent })
        }
        if (seq !== evaluationStatusLoadSeq) return null

        syncEvaluationFileSelection()
        const tenderIds = [...selectedTenderFileIds.value]
        const bidIds = [...selectedBidFileIds.value]

        if (tenderIds.length === 0 || bidIds.length === 0) {
          resetEvaluationDemoStats(tenderIds.length, bidIds.length)
          return null
        }

        await fetchEvaluationTask({ silent: true })
        if (seq !== evaluationStatusLoadSeq) return null

        const result = await getEvaluationPreflight(
          projectId,
          {
            tenderFileIds: tenderIds,
            bidFileIds: bidIds
          },
          { silent, skipErrorToast: silent }
        )
        evaluationDemoStats.value = {
          ...EMPTY_EVALUATION_DEMO_STATS,
          ...(result.data?.stats || {})
        }
        return result.data
      } catch (error) {
        const tenderCount = selectedTenderFileIds.value.length
        const bidCount = selectedBidFileIds.value.length
        resetEvaluationDemoStats(tenderCount, bidCount)
        evaluationPreflightError.value = '统计数据加载失败，可点击刷新'
        if (!silent) {
          logRequestError(error, '加载演示数据状态失败')
        }
        return null
      } finally {
        if (seq === evaluationStatusLoadSeq) {
          evaluationPreflightLoading.value = false
          evaluationStatusLoadPromise = null
        }
      }
    })()

    return evaluationStatusLoadPromise
  }

  const fetchEvaluationPreflight = async ({ silent = true } = {}) => {
    return loadEvaluationStatus({ silent, force: true, skipFilesRefresh: true })
  }

  const showFriendlyErrorDialog = async (friendly, detail, title = '提示') => {
    if (!detail) {
      ElMessage.warning(friendly)
      return
    }
    try {
      await ElMessageBox.confirm(friendly, title, {
        confirmButtonText: '查看错误详情',
        cancelButtonText: '知道了',
        type: 'warning'
      })
      await ElMessageBox.alert(detail, '错误详情', {
        confirmButtonText: '知道了',
        customClass: 'evaluation-error-dialog'
      })
    } catch {
      /* 用户点击「知道了」 */
    }
  }

  const buildHistoryConfirmMessage = (match) => {
    const currentLlm = normalizeModelDisplayName(match?.requested_models?.llm || '当前模型')
    const historical = (match?.historical_llm_labels || []).map((item) => normalizeModelDisplayName(item))
    const comboNo = match?.file_combo_no
      ? `历史评标组合#${String(match.file_combo_no).padStart(3, '0')}`
      : '该文件组合'
    const historyLines = (match?.items || []).slice(0, 8).map((item) => {
      const llm = normalizeModelDisplayName(item?.models?.llm || '未知模型')
      const seq = item.run_seq ? `第${item.run_seq}次` : `执行#${String(item.display_no || 0).padStart(3, '0')}`
      return `${llm}，${seq}，已完成`
    })
    const historyBlock = historyLines.length
      ? `\n\n${comboNo}下的历史评标记录：\n${historyLines.join('\n')}`
      : ''

    if (match?.same_model_config && !match?.different_model_config) {
      return {
        title: '确认重新评标',
        message:
          `该文件组合已经使用${currentLlm}完成过评标。是否重新执行一次新的评标？\n` +
          `历史使用的模型：${historical.join('、') || currentLlm}\n` +
          `当前选择的模型：${currentLlm}\n` +
          `本次将生成新的评标记录，不会覆盖旧历史。` +
          historyBlock
      }
    }

    if (match?.same_model_config && match?.different_model_config) {
      return {
        title: '确认使用当前模型重新评标',
        message:
          `该文件组合此前已使用${historical.join('、')}完成评标，其中也包含与当前相同的模型配置。\n` +
          `当前选择的大语言模型为${currentLlm}。\n` +
          `是否继续并生成新的独立评标记录？` +
          historyBlock
      }
    }

    if (historical.length > 1) {
      return {
        title: '确认使用新模型评标',
        message:
          `该文件组合此前已使用${historical.join('、')}完成评标。本次选择${currentLlm}，是否继续？\n` +
          `继续后将创建新的评标执行，不会复用旧模型评分结果。` +
          historyBlock
      }
    }

    return {
      title: '确认使用新模型评标',
      message:
        `检测到当前文件组合此前已经使用${historical[0] || '其他模型'}完成过评标。\n` +
        `当前选择的大语言模型为${currentLlm}，与历史使用的模型不同。\n` +
        `是否继续使用${currentLlm}对该文件组合重新进行AI评标？` +
        historyBlock
    }
  }

  const handleStartEvaluation = async (force) => {
    if (evaluationRunInFlight || evaluationStarting.value) {
      return
    }

    evaluationRunInFlight = true
    evaluationStarting.value = true
    let runSubmitted = false

    try {
      pruneEvaluationFileSelection()
      if (!canStartEvaluation.value) {
        ElMessage.warning('请至少选择1个招标文件和1个投标文件')
        return
      }
      if (!force && !canStartOneClickEvaluation.value) {
        if (isEvaluationAwaitingConfirmation.value) {
          ElMessage.warning('请先选择切片方式，或确认按章节切片的大纲')
        } else {
          ElMessage.warning('当前待执行配置暂不可启动，请检查文件与模型选择')
        }
        return
      }

      if (evaluationModelCatalog.value?.llmUnavailable || !evaluationModelSelection.value?.selected?.llm) {
        ElMessage.warning('当前没有可用的大语言模型，请先在评标模型选择中确认可用模型')
        return
      }

      const match = (await refreshEvaluationHistoryMatch({ silent: true })) || evaluationHistoryMatch.value
      let rerunAll = !!force

      if (match?.matched) {
        const { title, message } = buildHistoryConfirmMessage(match)
        try {
          await ElMessageBox.confirm(message, title, {
            type: 'warning',
            confirmButtonText: '继续',
            cancelButtonText: '取消',
            distinguishCancelAndClose: true
          })
        } catch {
          return
        }
        // History exists → always create a new independent execution.
        rerunAll = true
      } else if (force) {
        try {
          await ElMessageBox.confirm(
            '重新执行会清理当前文件组合下的：\n\n• 旧切片\n• 旧证据\n• 旧AI评分\n• 旧报告\n\n确认后继续。历史快照（如有）不会被删除。',
            '确认重新全部执行',
            { type: 'warning', confirmButtonText: '确认重新执行', cancelButtonText: '取消' }
          )
        } catch {
          return
        }
      } else if (liveEvaluationRawStatus.value === 'completed') {
        // Same live task completed but history match missed — still require explicit re-run.
        rerunAll = true
        try {
          await ElMessageBox.confirm(
            '当前模型配置下该文件组合已完成评标。是否重新执行一次新的评标？\n本次将生成新的评标记录。',
            '确认重新评标',
            { type: 'warning', confirmButtonText: '继续', cancelButtonText: '取消' }
          )
        } catch {
          return
        }
      }

      const preflight = await fetchEvaluationPreflight({ silent: true })
      if (!preflight?.ready) {
        const failedChecks = (preflight?.checks || [])
          .filter((item) => !item.passed)
          .map((item) => item.message)
        const reason = failedChecks.join('；') || preflight?.message || '前置校验未通过'
        ElMessage.warning(reason)
        return
      }

      const tenderFileIds = [...selectedTenderFileIds.value]
      const bidFileIds = [...selectedBidFileIds.value]
      const result = await runEvaluation(projectId, {
        tenderFileIds,
        bidFileIds,
        rerunAll,
        modelSelection: evaluationModelSelection.value
      })
      runSubmitted = true
      evaluationTask.value = {
        ...result.data,
        status: result.data?.status || 'running',
        raw_status: result.data?.raw_status || result.data?.status || 'running'
      }
      evaluationStuckWarning.value = false
      evaluationProgressUnchangedSince.value = Date.now()
      evaluationPollWarningShown = false
      ElMessage.success(result.message || '任务已开始')
      const acceptedHistoryRunId =
        result.data?.history_run_id || result.data?.context?.history_run_id || null
      startEvaluationPolling()
      fetchEvaluationPreflight({ silent: true })
      await loadEvaluationHistory({ silent: true })
      if (acceptedHistoryRunId) {
        await selectHistoryRun(acceptedHistoryRunId, {
          force: true,
          skipConfigSync: true,
          reason: 'accepted_run'
        })
        startHistoryPolling()
      } else {
        exitHistoryView()
      }
      fetchFiles({ silent: true }).catch((error) => {
        logRequestError(error, '评标启动后刷新文件列表失败')
      })
    } catch (error) {
      logRequestError(error, '一键AI评标启动失败')
      if (runSubmitted) {
        ElMessage.warning('任务已提交，状态刷新失败，请稍后刷新页面查看。')
        startEvaluationPolling()
      } else {
        const { friendly, detail } = extractFriendlyError(error, formatApiErrorMessage(error))
        await showFriendlyErrorDialog(friendly, detail, '一键AI评标失败')
      }
      try {
        await fetchEvaluationTask({ silent: true })
      } catch (pollError) {
        if (!isRequestCanceled(pollError)) {
          logRequestError(pollError, '启动失败后拉取评标状态失败')
        }
      }
    } finally {
      evaluationRunInFlight = false
      evaluationStarting.value = false
    }
  }

  const openChunkModeDialog = () => {
    const step = (evaluationTask.value?.steps || []).find((item) => item.key === 'recognize_outline')
    const fromStep = step?.result?.files || []
    const selectedIds = [...selectedTenderFileIds.value, ...selectedBidFileIds.value]
    const known = new Map(files.value.map((file) => [file.id, file]))
    const source = fromStep.length
      ? fromStep
      : selectedIds.map((fileId) => {
          const file = known.get(fileId)
          return {
            file_id: fileId,
            file_name: file?.original_filename || `文件#${fileId}`,
            file_type: file?.file_type
          }
        })
    chunkModeFiles.value = source.map((file) => ({
      file_id: file.file_id,
      file_name: file.file_name,
      file_type: file.file_type,
      mode: 'plain'
    }))
    chunkModeDialogVisible.value = true
  }

  const submitChunkModes = async () => {
    if (!chunkModeFiles.value.length) {
      ElMessage.warning('没有可切片的文件')
      return
    }
    chunkModeSaving.value = true
    try {
      const hasChapter = chunkModeFiles.value.some((file) => file.mode === 'chapter')
      const result = await saveChunkModes(projectId, {
        tender_file_ids: [...selectedTenderFileIds.value],
        bid_file_ids: [...selectedBidFileIds.value],
        history_run_id: liveHistoryRunId.value || selectedHistoryRunId.value || undefined,
        files: chunkModeFiles.value.map((file) => ({
          file_id: file.file_id,
          mode: file.mode === 'chapter' ? 'chapter' : 'plain'
        }))
      })
      evaluationTask.value = result.data
      chunkModeDialogVisible.value = false
      outlineAutoOpenedKey.value = null
      ElMessage.success(
        hasChapter
          ? '已确认。普通切片的文件按约1500字处理；按章节切片的文件将进入大纲核对'
          : '已确认，开始按约1500字普通切片'
      )
      startEvaluationPolling()
    } finally {
      chunkModeSaving.value = false
    }
  }

  const handleResumeEvaluation = async () => {
    if (!isEvaluationAwaitingConfirmation.value) {
      ElMessage.warning('当前任务不处于待确认状态')
      return
    }
    if (evaluationTask.value?.pending_action === 'choose_chunk_mode') {
      openChunkModeDialog()
      return
    }
    await loadOutlineDialogData()
  }

  const handleResetEvaluation = async () => {
    try {
      await ElMessageBox.confirm('将终止当前文件组合的执行中状态，便于重新发起一键AI评标。', '确认重置', {
        type: 'warning'
      })
    } catch {
      return
    }
    evaluationResetting.value = true
    try {
      const result = await resetEvaluationTask(projectId, {
        tenderFileIds: selectedTenderFileIds.value,
        bidFileIds: selectedBidFileIds.value
      })
      ElMessage.success(result.message || '流程状态已重置')
      stopEvaluationPolling()
      evaluationStuckWarning.value = false
      await fetchEvaluationTask()
    } finally {
      evaluationResetting.value = false
    }
  }

  const handleRetryEvaluationStep = async (stepKey) => {
    try {
      await ElMessageBox.confirm('将从该步骤起重新执行，后续已成功步骤也会重新运行。', '确认重新执行', {
        type: 'warning'
      })
    } catch {
      return
    }
    evaluationStarting.value = true
    try {
      const result = await retryEvaluationStep(
        projectId,
        stepKey,
        selectedTenderFileIds.value,
        selectedBidFileIds.value,
        { historyRunId: liveHistoryRunId.value || selectedHistoryRunId.value || null }
      )
      evaluationTask.value = result.data
      syncEvaluationFileSelection()
      ElMessage.success(result.message || '已重新执行')
      startEvaluationPolling()
      fetchFiles()
    } finally {
      evaluationStarting.value = false
    }
  }

  const getStepActions = (step) => {
    const map = {
      parse_files: [{ key: 'parse_result', label: '查看解析结果' }],
      recognize_outline: [{ key: 'outline_preview', label: '查看识别大纲' }],
      confirm_outline_strategy: [{ key: 'outline_confirm', label: '确认切片策略' }],
      generate_chunks: [{ key: 'chunks', label: '查看切片' }],
      extract_score_rules: [{ key: 'score_rules', label: '查看评分规则' }],
      vector_index: [{ key: 'index_status', label: '查看索引状态' }],
      reranker_search: [{ key: 'evidence', label: '查看证据结果' }],
      ai_score: [{ key: 'ai_score', label: '查看评分结果' }],
      generate_report: [
        { key: 'excel', label: '下载Excel' },
        { key: 'word', label: '下载Word' }
      ],
      improvement_suggestions: [
        { key: 'improvement_failed_detail', label: '查看失败明细' },
        { key: 'improvement_preview', label: '查看评分结果预览' },
        ...(step?.result?.partial_failure || Number(step?.result?.failed_count || 0) > 0
          ? [{ key: 'retry_failed_improvements', label: '重试失败项' }]
          : [])
      ]
    }
    return map[step.key] || []
  }

  const isViewingLiveBoundHistoryRun = computed(() => {
    if (!isViewingHistory.value || !selectedHistoryRunId.value) return false
    const liveId = liveHistoryRunId.value
    return Boolean(liveId && Number(liveId) === Number(selectedHistoryRunId.value))
  })

  const buildHistoryStepViewMeta = (view, step) => {
    const payload = view?.payload || {}
    const stepName = step?.name || view?.step?.name || view?.step_key || step?.key
    const fields = []
    const pushField = (label, value) => {
      if (value == null || value === '') return
      fields.push({ label, value: String(value) })
    }
    pushField('数据来源', view?.data_source)
    if (view?.step_key === 'vector_index') {
      pushField('索引数量', payload.indexed_count)
      pushField('Embedding模型', payload.embedding_model)
    }
    if (view?.step_key === 'reranker_search') {
      pushField('证据条数', payload.evidence_count)
      pushField('Reranker模型', payload.reranker_model)
    }
    if (view?.step_key === 'generate_chunks') {
      const result = payload.result || {}
      pushField('招标切片数', result.tender_chunk_count)
      pushField('投标切片数', result.bid_chunk_count)
      pushField('切片总数', result.chunk_count || result.total_chunk_count)
    }
    if (view?.step_key === 'parse_files') {
      const parsed = payload.parsed_files || payload.result?.parsed_files || []
      pushField('解析文件数', Array.isArray(parsed) ? parsed.length : null)
      pushField('招标已解析', payload.result?.tender_parsed_count)
      pushField('投标已解析', payload.result?.bid_parsed_count)
    }
    if (view?.step_key === 'extract_score_rules') {
      pushField('评分项数量', payload.item_count ?? payload.result?.item_count)
    }
    if (view?.step_key === 'improvement_suggestions') {
      const progress = payload.improvement_progress || {}
      pushField('生成模型', payload.llm_model)
      pushField('成功项', progress.success_count ?? payload.result?.success_count)
      pushField('失败项', progress.failed_count ?? payload.result?.failed_count)
      pushField('总计', progress.total ?? payload.result?.total)
    }
    if (view?.step_key === 'generate_report') {
      pushField('Excel', payload.excel_name)
      pushField('Word', payload.word_name)
      pushField('Excel文件存在', payload.excel_file_exists == null ? null : payload.excel_file_exists ? '是' : '否')
      pushField('Word文件存在', payload.word_file_exists == null ? null : payload.word_file_exists ? '是' : '否')
    }

    let rows = []
    let rowColumns = []
    if (view?.step_key === 'parse_files') {
      rows = (payload.parsed_files || payload.result?.parsed_files || []).map((item) => ({
        file_id: item.file_id ?? item.id,
        file_name: item.file_name || item.original_filename || `文件#${item.file_id || item.id || ''}`,
        file_type: item.file_type || '—',
        parse_status: item.parse_status || item.status || '—',
        error: item.error || item.error_message || ''
      }))
      rowColumns = [
        { prop: 'file_name', label: '文件', minWidth: 180 },
        { prop: 'file_type', label: '类型', minWidth: 80 },
        { prop: 'parse_status', label: '解析状态', minWidth: 100 },
        { prop: 'error', label: '错误', minWidth: 160 }
      ]
    }

    const footerActions = []
    if (view?.step_key === 'generate_report' && payload.can_download_via_api) {
      footerActions.push({ key: 'excel', label: '下载Excel', type: 'primary' })
      footerActions.push({ key: 'word', label: '下载Word', type: 'primary' })
    }
    if (view?.step_key === 'improvement_suggestions') {
      footerActions.push({ key: 'open_results', label: '打开评分结果预览', type: 'primary' })
    }
    if (view?.step_key === 'ai_score' && view?.view_available) {
      footerActions.push({ key: 'open_ai_score', label: '打开AI评分详情', type: 'primary' })
    }

    let jsonText = ''
    if (
      ['parse_files', 'generate_chunks', 'vector_index', 'improvement_suggestions', 'generate_report'].includes(
        view?.step_key
      )
    ) {
      const dump = payload.result || payload.error_detail || payload
      try {
        jsonText = JSON.stringify(dump, null, 2)
      } catch {
        jsonText = ''
      }
    }

    return {
      display_no: view?.display_no,
      run_instance_id: view?.run_instance_id,
      step_key: view?.step_key || step?.key,
      step_name: stepName,
      status: payload.status || step?.status || view?.step?.status,
      message: payload.message || step?.message,
      detail_note: payload.detail_note,
      unavailable_reason: view?.view_available ? null : view?.unavailable_reason,
      fields,
      rows,
      rowColumns,
      footerActions,
      jsonText
    }
  }

  const showHistoryStepSummaryDialog = (view, step) => {
    historyStepViewTitle.value = `历史步骤：${step?.name || view?.step?.name || step?.key || ''}`
    historyStepViewMeta.value = buildHistoryStepViewMeta(view, step)
    historyStepViewDialogVisible.value = true
  }

  const ensureHistoryResultsLoaded = async () => {
    if (!selectedHistoryRunId.value) return null
    if (reviewWorkbench.value?.history_run_id === selectedHistoryRunId.value) {
      return reviewWorkbench.value
    }
    const result = await getEvaluationHistoryResults(projectId, selectedHistoryRunId.value, {
      silent: true
    })
    reviewWorkbench.value = result.data || null
    aiScoreResults.value = result.data?.score_results || []
    return reviewWorkbench.value
  }

  const openHistoryScoreRules = async (view) => {
    const tree = view?.payload?.score_tree
    if (Array.isArray(tree) && tree.length) {
      scoreRuleTree.value = tree
      scoreItemsDialogVisible.value = true
      return
    }
    const results = await ensureHistoryResultsLoaded()
    const fallback = results?.score_tree || []
    if (!fallback.length) {
      ElMessage.warning(view?.unavailable_reason || '当前历史记录未留存评分规则。')
      return
    }
    scoreRuleTree.value = fallback
    scoreItemsDialogVisible.value = true
  }

  const openHistoryEvidence = async (view) => {
    let evidences = view?.payload?.evidences || []
    if (!evidences.length) {
      const results = await ensureHistoryResultsLoaded()
      const evidenceMap = results?.evidence_map || {}
      evidences = []
      Object.entries(evidenceMap).forEach(([key, items]) => {
        ;(items || []).forEach((item) => {
          evidences.push({
            ...item,
            score_item_id: item.score_item_id ?? Number(key) ?? key
          })
        })
      })
    }
    if (!evidences.length) {
      ElMessage.warning(view?.unavailable_reason || '当前历史记录未留存精排/证据结果。')
      showHistoryStepSummaryDialog(view, { key: 'reranker_search', name: 'Reranker精排检索' })
      return
    }
    evidenceCandidates.value = evidences
    evidenceViewScope.value = {
      selectionHash: null,
      evaluationTaskId: null,
      historyRunId: selectedHistoryRunId.value,
      tenderFileIds: [...(selectedHistorySummary.value?.tender_file_ids || selectedTenderFileIds.value)],
      bidFileIds: [...(selectedHistorySummary.value?.bid_file_ids || selectedBidFileIds.value)]
    }
    evidenceDialogVisible.value = true
  }

  const openHistoryAiScores = async (view) => {
    await ensureHistoryResultsLoaded()
    if (!(aiScoreResults.value || []).length && !(reviewWorkbench.value?.score_tree || []).length) {
      ElMessage.warning(view?.unavailable_reason || '当前历史记录未留存AI评分结果。')
      showHistoryStepSummaryDialog(view, { key: 'ai_score', name: 'AI评分' })
      return
    }
    scoreResultsDialogVisible.value = true
  }

  const fetchHistoryStepView = async (stepKey, historyRunId = null) => {
    const runId = Number(historyRunId || viewHistoryRunId.value || 0)
    if (!runId) {
      ElMessage.warning('当前没有可查看的评标执行记录')
      return null
    }
    historyStepViewLoading.value = true
    try {
      const result = await getEvaluationHistoryStepView(projectId, runId, stepKey, {
        silent: true
      })
      return result.data || null
    } catch (error) {
      ElMessage.warning(error?.response?.data?.message || error?.message || '加载历史步骤详情失败')
      return null
    } finally {
      historyStepViewLoading.value = false
    }
  }

  const handleHistoryStepActionAsOriginalDialogs = async (step, actionKey) => {
    // Data source is the unified viewHistoryRunId (history checkbox OR file/model bound run).
    if (!viewHistoryRunId.value) {
      ElMessage.warning('当前没有可查看的评标执行记录')
      return
    }
    if (actionKey === 'error') {
      await showStepError(step)
      return
    }

    const view = await fetchHistoryStepView(step.key)

    if (step.key === 'parse_files' && actionKey === 'parse_result') {
      // Prefer original parse result dialog via file picker from this run's files.
      const filesFromStep = (step?.result?.parsed_files || view?.payload?.parsed_files || []).map(
        (item) => ({
          id: item.file_id ?? item.id,
          original_filename: item.file_name || item.original_filename || `文件#${item.file_id || item.id}`
        })
      )
      const tenderIds = selectedHistorySummary.value?.tender_file_ids || []
      const bidIds = selectedHistorySummary.value?.bid_file_ids || []
      const candidates = filesFromStep.length
        ? filesFromStep
        : [...tenderIds, ...bidIds].map((id) => {
            const file = files.value.find((f) => Number(f.id) === Number(id))
            return {
              id,
              original_filename: file?.original_filename || `文件#${id}`
            }
          })
      if (!candidates.length) {
        ElMessage.warning(view?.unavailable_reason || '当前历史执行未留存可查看的解析文件。')
        return
      }
      const target = await pickFileFromCandidates(candidates, '选择要查看解析结果的文件')
      if (target) await showParseResultByFileId(target.id, target.original_filename)
      return
    }

    if (
      (step.key === 'recognize_outline' && actionKey === 'outline_preview') ||
      (step.key === 'confirm_outline_strategy' && actionKey === 'outline_confirm')
    ) {
      if (view?.view_available && view?.payload) {
        openOutlineDialogFromSnapshot(view.payload)
        return
      }
      // Fallback: open live outline dialog read-only when this run is live-bound.
      if (isViewingLiveBoundHistoryRun.value) {
        await loadOutlineDialogData()
        outlineViewReadonly.value = true
        return
      }
      ElMessage.warning(view?.unavailable_reason || '当前历史记录未留存大纲/切片策略详情。')
      return
    }

    if (step.key === 'generate_chunks' && actionKey === 'chunks') {
      const candidates = getStepCandidateFiles(step, actionKey)
      const historyIds = [
        ...(selectedHistorySummary.value?.tender_file_ids || []),
        ...(selectedHistorySummary.value?.bid_file_ids || [])
      ]
      const list = candidates.length
        ? candidates
        : historyIds.map((id) => {
            const file = files.value.find((f) => Number(f.id) === Number(id))
            return { id, original_filename: file?.original_filename || `文件#${id}` }
          })
      const target = await pickFileFromCandidates(list, '选择要查看切片的文件')
      if (target) await showChunks(target)
      return
    }

    if (step.key === 'extract_score_rules' && actionKey === 'score_rules') {
      if (view) {
        await openHistoryScoreRules(view)
        return
      }
      const candidates = getStepCandidateFiles(step, actionKey)
      const target = await pickFileFromCandidates(candidates, '选择要查看评分规则的文件')
      if (target) await showScoreRuleTree(target)
      return
    }

    if (step.key === 'vector_index' && actionKey === 'index_status') {
      const count = view?.payload?.indexed_count ?? step.result?.indexed_count
      const message =
        count != null ? `已索引投标文件切片 ${count} 个` : step.message || '暂无索引状态'
      await ElMessageBox.alert(message, '向量索引状态', { confirmButtonText: '知道了' })
      return
    }

    if (step.key === 'reranker_search' && actionKey === 'evidence') {
      if (view) {
        await openHistoryEvidence(view)
        return
      }
      await showEvidenceResults()
      return
    }

    if (step.key === 'ai_score' && actionKey === 'ai_score') {
      if (view) {
        await openHistoryAiScores(view)
        return
      }
      await showAIScoreResults()
      return
    }

    if (step.key === 'generate_report' && (actionKey === 'excel' || actionKey === 'report')) {
      if (actionKey === 'excel' || actionKey === 'report') {
        await handleExportExcel()
      }
      return
    }
    if (step.key === 'generate_report' && actionKey === 'word') {
      await handleExportWord()
      return
    }

    if (step.key === 'improvement_suggestions' && actionKey === 'improvement_failed_detail') {
      let viewPayload = null
      try {
        viewPayload = (
          await getEvaluationHistoryStepView(
            projectId,
            selectedHistoryRunId.value,
            'improvement_suggestions',
            { silent: true }
          )
        )?.data
      } catch {
        viewPayload = null
      }
      await showStepFailureDetail({
        key: 'improvement_suggestions',
        message: viewPayload?.payload?.message || step.message,
        result: {
          ...(step.result || {}),
          ...(viewPayload?.payload?.result || {}),
          history_run_id: viewPayload?.payload?.history_run_id || selectedHistoryRunId.value,
          failed_items: viewPayload?.payload?.failed_items || step.result?.failed_items || [],
          improvement_progress:
            viewPayload?.payload?.improvement_progress || step.result?.improvement_progress,
          failed_count: viewPayload?.payload?.improvement_progress?.failed_count,
          success_count: viewPayload?.payload?.improvement_progress?.success_count,
          total: viewPayload?.payload?.improvement_progress?.total
        }
      })
      return
    }

    if (step.key === 'improvement_suggestions' && actionKey === 'improvement_preview') {
      await openScorePreviewFromEvaluation()
      return
    }

    if (step.key === 'improvement_suggestions' && actionKey === 'retry_failed_improvements') {
      if (!isViewingLiveBoundHistoryRun.value && !canConfirmEvaluation.value) {
        ElMessage.warning('历史执行只读，不能重试失败项。请选中正在运行的对应执行后再试。')
        return
      }
      // Fall through to live retry using history_run_id below via shared path.
    }
  }

  const runHistoryStepViewFooterAction = async (actionKey) => {
    if (actionKey === 'excel') {
      await handleExportExcel()
      return
    }
    if (actionKey === 'word') {
      await handleExportWord()
      return
    }
    if (actionKey === 'open_results') {
      historyStepViewDialogVisible.value = false
      await openScorePreviewFromEvaluation()
      return
    }
    if (actionKey === 'open_ai_score') {
      historyStepViewDialogVisible.value = false
      await openHistoryAiScores({ view_available: true })
    }
  }

  const improvementFailureByItemId = ref({})

  const loadImprovementFailureMap = async (historyRunId, { silent = true } = {}) => {
    const runId = Number(historyRunId || 0)
    if (!runId) {
      improvementFailureByItemId.value = {}
      return null
    }
    try {
      const result = await getHistoryImprovementProgress(projectId, runId, { silent })
      const progress = result?.data || result || {}
      const map = {}
      const failedItems = progress.failed_items || []
      failedItems.forEach((item) => {
        const id = Number(item?.score_item_id || 0)
        if (id) map[id] = item
      })
      const byStatus = progress.status_by_score_item_id || {}
      Object.entries(byStatus).forEach(([key, value]) => {
        if (value?.status === 'failed') {
          const id = Number(key)
          if (id && !map[id]) map[id] = value
        }
      })
      improvementFailureByItemId.value = map
      return progress
    } catch {
      if (!silent) ElMessage.warning('加载补强建议失败明细失败')
      return null
    }
  }

  const formatImprovementFailedItem = (item, index) => {
    if (!item || typeof item !== 'object') return ''
    const lines = [
      `--- 失败项 ${index + 1}：${item.item_name || `评分项#${item.score_item_id || '?'}`} ---`,
      item.tender_filename ? `所属文件：${item.tender_filename}` : '',
      item.section_path || item.category
        ? `所属章节：${item.section_path || item.category}`
        : '',
      item.score_item_id != null ? `评分项ID：${item.score_item_id}` : '',
      '状态：AI补强建议生成失败',
      item.error_category_label || item.error_category
        ? `失败类别：${item.error_category_label || item.error_category}`
        : '',
      `失败原因：${item.error_message || item.error || '生成失败，详细原因未记录'}`,
      item.model_label || item.model_id ? `实际模型：${item.model_label || item.model_id}` : '',
      item.retry_count != null ? `重试次数：${item.retry_count}` : '',
      item.failed_at ? `失败时间：${item.failed_at}` : '',
      item.score_rule ? `评分规则：${String(item.score_rule).slice(0, 200)}${String(item.score_rule).length > 200 ? '…' : ''}` : ''
    ]
    return lines.filter(Boolean).join('\n')
  }

  const formatFailedScoreItem = (item) => {
    if (!item || typeof item !== 'object') return ''
    // Improvement-enriched payload (has error_category / tender_filename / generation_status)
    if (
      item.error_category ||
      item.tender_filename ||
      item.generation_status === 'failed' ||
      item.error_category_label
    ) {
      return formatImprovementFailedItem(item, 0).replace(/^--- 失败项 1：/, '评分项：')
    }
    const lines = [
      item.score_item_id != null ? `score_item_id: ${item.score_item_id}` : '',
      item.item_name ? `item_name: ${item.item_name}` : '',
      item.max_score != null ? `max_score: ${item.max_score}` : 'max_score: (空)',
      item.score_rule ? `score_rule: ${item.score_rule}` : '',
      item.evidence_count != null ? `evidence_count: ${item.evidence_count}` : '',
      item.valid_evidence_count != null ? `valid_evidence_count: ${item.valid_evidence_count}` : '',
      item.llm_request_sent != null
        ? `llm_request_sent: ${item.llm_request_sent ? '是' : '否'}`
        : '',
      item.json_parse_error ? `json_parse_error: ${item.json_parse_error}` : '',
      item.error ? `error: ${item.error}` : '',
      item.llm_response ? `llm_response:\n${item.llm_response}` : '',
      item.traceback_summary ? `traceback:\n${item.traceback_summary}` : ''
    ].filter(Boolean)
    return lines.join('\n')
  }

  const formatStepErrorDetail = (detail, { improvementMode = false } = {}) => {
    if (!detail || typeof detail !== 'object') return ''
    const failedItems = detail.failed_items
    if (Array.isArray(failedItems) && failedItems.length) {
      const blocks = failedItems.map((item, index) =>
        improvementMode || item.error_category || item.tender_filename
          ? formatImprovementFailedItem(item, index)
          : [`--- 失败项 ${index + 1}：${item.item_name || '未知评分项'} ---`, formatFailedScoreItem(item)].join(
              '\n'
            )
      )
      const summaryParts = []
      if (detail.summary) summaryParts.push(`摘要：${detail.summary}`)
      if (detail.total != null) summaryParts.push(`总评分项：${detail.total}`)
      if (detail.success_count != null) summaryParts.push(`生成成功：${detail.success_count}`)
      if (detail.failed_count != null) summaryParts.push(`生成失败：${detail.failed_count}`)
      if (detail.pending_count != null) summaryParts.push(`未处理/进行中：${detail.pending_count}`)
      const summary = summaryParts.length ? `${summaryParts.join('\n')}\n\n` : ''
      return summary + blocks.join('\n\n')
    }
    const lines = [
      detail.file_id != null ? `file_id: ${detail.file_id}` : '',
      detail.original_filename ? `original_filename: ${detail.original_filename}` : '',
      detail.file_path ? `file_path: ${detail.file_path}` : '',
      detail.file_ext != null ? `file_ext: ${detail.file_ext}` : '',
      detail.resolved_suffix ? `resolved_suffix: ${detail.resolved_suffix}` : '',
      detail.file_exists != null ? `file_exists: ${detail.file_exists}` : '',
      detail.parse_status ? `parse_status: ${detail.parse_status}` : '',
      detail.parser ? `parser: ${detail.parser}` : '',
      detail.error_message ? `error_message: ${detail.error_message}` : '',
      detail.parsed_document_error ? `parsed_document_error: ${detail.parsed_document_error}` : '',
      detail.json_path ? `json_path: ${detail.json_path}` : '',
      detail.json_exists != null ? `json_exists: ${detail.json_exists}` : '',
      detail.traceback_summary ? `traceback:\n${detail.traceback_summary}` : ''
    ].filter(Boolean)
    return lines.join('\n')
  }

  const sortImprovementFailedItems = (items) => {
    const list = Array.isArray(items) ? [...items] : []
    list.sort((a, b) => {
      const fileA = String(a?.tender_filename || a?.tender_file_id || '')
      const fileB = String(b?.tender_filename || b?.tender_file_id || '')
      if (fileA !== fileB) return fileA.localeCompare(fileB, 'zh')
      const idA = Number(a?.score_item_id || 0)
      const idB = Number(b?.score_item_id || 0)
      if (idA && idB && idA !== idB) return idA - idB
      return String(a?.item_name || '').localeCompare(String(b?.item_name || ''), 'zh')
    })
    return list
  }

  const openImprovementDiagnosisFromItem = async (item, { historyRunId = null } = {}) => {
    improvementDiagnosisDialogVisible.value = true
    improvementDiagnosisDialogLoading.value = true
    const runId =
      historyRunId ||
      selectedHistoryRunId.value ||
      displayedEvaluationTask.value?.history_run_id ||
      evaluationTask.value?.context?.history_run_id
    const scoreItemId = Number(item?.score_item_id || 0)
    try {
      let diagnosis = item?.failure_diagnosis || null
      let summary = item?.diagnosis_summary || null
      let promptVersion = item?.prompt_version || ''
      let requestId = item?.request_id || ''
      let modelLabel = item?.model_label || item?.model_id || ''
      if ((!diagnosis || !diagnosis.attempts) && runId && scoreItemId) {
        const result = await getHistoryImprovementSuggestion(projectId, runId, scoreItemId, {
          silent: true
        })
        const suggestion = result?.data?.suggestion || result?.suggestion || null
        diagnosis = suggestion?.failure_diagnosis || diagnosis
        summary = suggestion?.diagnosis_summary || summary
        promptVersion = suggestion?.prompt_version || promptVersion
        requestId = suggestion?.request_id || requestId
        modelLabel =
          suggestion?.actual_model_label ||
          suggestion?.selected_model_label ||
          modelLabel
      }
      improvementDiagnosisDialog.value = {
        title: `完整失败诊断：${item?.item_name || `评分项#${scoreItemId || '?'}`}`,
        item_name: item?.item_name || '',
        tender_filename: item?.tender_filename || '',
        failed_at: item?.failed_at || diagnosis?.failed_at || '',
        score_item_id: scoreItemId || null,
        diagnosis,
        summary: summary || diagnosis,
        fallback_message: item?.error_message || item?.error || '',
        fallback_category_label:
          item?.failure_stage_label || item?.error_category_label || item?.error_category || '',
        model_label: modelLabel,
        prompt_version: promptVersion,
        request_id: requestId
      }
    } catch (error) {
      improvementDiagnosisDialog.value = {
        title: '完整失败诊断',
        item_name: item?.item_name || '',
        tender_filename: item?.tender_filename || '',
        failed_at: item?.failed_at || '',
        score_item_id: scoreItemId || null,
        diagnosis: item?.failure_diagnosis || null,
        summary: item?.diagnosis_summary || null,
        fallback_message: item?.error_message || item?.error || error?.message || '',
        fallback_category_label: item?.error_category_label || '',
        model_label: item?.model_label || '',
        prompt_version: item?.prompt_version || '',
        request_id: item?.request_id || ''
      }
    } finally {
      improvementDiagnosisDialogLoading.value = false
    }
  }

  const openImprovementFailureDialog = async (step) => {
    improvementFailureDialogLoading.value = true
    improvementFailureDialogVisible.value = true
    try {
      let progress = step?.result?.improvement_progress || displayedEvaluationTask.value?.improvement_progress || {}
      let failedItems =
        step?.result?.failed_items ||
        step?.result?.error_detail?.failed_items ||
        progress?.failed_items ||
        []
      const historyRunId =
        step?.result?.history_run_id ||
        progress?.history_run_id ||
        displayedEvaluationTask.value?.context?.history_run_id ||
        displayedEvaluationTask.value?.history_run_id ||
        evaluationTask.value?.context?.history_run_id ||
        selectedHistoryRunId.value

      let detailRetained = true
      if (historyRunId) {
        const live = await loadImprovementFailureMap(historyRunId, { silent: true })
        if (live) {
          progress = live
          failedItems = live.failed_items || []
          detailRetained = Boolean(
            (live.status_by_score_item_id && Object.keys(live.status_by_score_item_id).length) ||
              (Array.isArray(live.failed_items) && live.failed_items.length) ||
              Number(live.total || 0) > 0 ||
              Number(live.success_count || 0) > 0 ||
              Number(live.failed_count || 0) > 0
          )
        } else {
          detailRetained = Boolean(failedItems.length) || Number(progress?.total || 0) > 0
        }
      } else {
        detailRetained = Boolean(failedItems.length) || Number(progress?.total || step?.result?.total || 0) > 0
      }

      const sorted = sortImprovementFailedItems(failedItems)
      const total = Number(progress?.total ?? step?.result?.total ?? 0)
      const successCount = Number(progress?.success_count ?? step?.result?.success_count ?? 0)
      const failedCount = Number(
        progress?.failed_count ?? step?.result?.failed_count ?? sorted.length ?? 0
      )
      const pendingCount = Number(
        progress?.pending_count != null || progress?.generating_count != null
          ? Number(progress?.pending_count || 0) + Number(progress?.generating_count || 0)
          : step?.result?.pending_count || 0
      )

      let emptyKind = 'none'
      if (!sorted.length) {
        if (!detailRetained && !total && !successCount && !failedCount) {
          emptyKind = 'legacy_missing'
        } else {
          emptyKind = 'none'
        }
      }

      improvementFailureDialog.value = {
        total,
        success_count: successCount,
        failed_count: failedCount,
        pending_count: pendingCount,
        failed_items: sorted,
        detail_retained: detailRetained,
        empty_kind: emptyKind,
        message: progress?.message || step?.message || ''
      }
    } catch (error) {
      improvementFailureDialog.value = {
        total: 0,
        success_count: 0,
        failed_count: 0,
        pending_count: 0,
        failed_items: [],
        detail_retained: false,
        empty_kind: 'legacy_missing',
        message: error?.message || '加载失败明细失败'
      }
      ElMessage.warning(error?.response?.data?.message || error?.message || '加载失败明细失败')
    } finally {
      improvementFailureDialogLoading.value = false
    }
  }

  const showStepFailureDetail = async (step) => {
    const isImprovement = step?.key === 'improvement_suggestions'
    if (isImprovement) {
      await openImprovementFailureDialog(step)
      return
    }

    let failedItems =
      step?.result?.failed_items ||
      step?.result?.error_detail?.failed_items ||
      step?.result?.improvement_progress?.failed_items ||
      []
    let progress = step?.result?.improvement_progress || {}

    const detail = {
      summary: step?.message || step?.result?.error_detail?.summary || progress?.message,
      failed_items: failedItems,
      total: progress?.total ?? step?.result?.total,
      success_count: progress?.success_count ?? step?.result?.success_count,
      failed_count: progress?.failed_count ?? step?.result?.failed_count ?? failedItems.length,
      pending_count:
        (progress?.pending_count != null || progress?.generating_count != null
          ? Number(progress?.pending_count || 0) + Number(progress?.generating_count || 0)
          : step?.result?.pending_count) ?? null
    }
    const detailText = formatStepErrorDetail(detail, { improvementMode: false })
    if (!detailText) {
      ElMessage.warning('暂无失败明细')
      return
    }
    await ElMessageBox.alert(detailText, '失败明细', {
      confirmButtonText: '知道了',
      customClass: 'evaluation-error-dialog'
    })
  }

  const showStepError = async (step) => {
    const failedItems =
      step?.result?.failed_items || step?.result?.error_detail?.failed_items || []
    if (failedItems.length) {
      await showStepFailureDetail(step)
      return
    }
    const detail = step?.result?.error_detail
    const detailText = formatStepErrorDetail(detail)
    const rawMessage = step.message || evaluationTask.value?.error_message || '暂无错误信息'
    const { friendly, detail: techDetail } = toFriendlyError(rawMessage, detailText)
    const fullDetail = [techDetail, detailText].filter(Boolean).join('\n\n')
    await showFriendlyErrorDialog(friendly, fullDetail, '步骤执行失败')
  }

  const handleStepAction = async (step, actionKey) => {
    // Unified rule: whenever the workbench is bound to a concrete history_run_id
    // that is NOT the currently running live task, read artifacts via history APIs.
    // This makes Entry A (history checkbox) and Entry B (files/models) identical.
    const boundToHistoryArtifact =
      Boolean(viewHistoryRunId.value) &&
      !(
        liveHistoryRunId.value &&
        Number(liveHistoryRunId.value) === Number(viewHistoryRunId.value) &&
        (liveEvaluationRawStatus.value === 'running' ||
          liveEvaluationRawStatus.value === 'awaiting_confirmation')
      )
    if (boundToHistoryArtifact) {
      await handleHistoryStepActionAsOriginalDialogs(step, actionKey)
      if (
        !(
          step.key === 'improvement_suggestions' &&
          actionKey === 'retry_failed_improvements' &&
          (isViewingLiveBoundHistoryRun.value || canConfirmEvaluation.value)
        )
      ) {
        return
      }
    }

    if (step.key === 'parse_files' && actionKey === 'parse_result') {
      await showParseResultPicker(step)
      return
    }
    if (step.key === 'generate_chunks' && actionKey === 'chunks') {
      const candidates = getStepCandidateFiles(step, actionKey)
      const target = await pickFileFromCandidates(candidates, '选择要查看切片的文件')
      if (target) await showChunks(target)
      return
    }
    if (step.key === 'recognize_outline' && actionKey === 'outline_preview') {
      await loadOutlineDialogData()
      if (isViewingHistory.value) outlineViewReadonly.value = !canConfirmEvaluation.value
      return
    }
    if (step.key === 'confirm_outline_strategy' && actionKey === 'outline_confirm') {
      await loadOutlineDialogData()
      if (isViewingHistory.value) outlineViewReadonly.value = !canConfirmEvaluation.value
      return
    }
    if (step.key === 'extract_score_rules' && actionKey === 'score_rules') {
      const candidates = getStepCandidateFiles(step, actionKey)
      const target = await pickFileFromCandidates(candidates, '选择要查看评分规则的文件')
      if (target) await showScoreRuleTree(target)
      return
    }
    if (step.key === 'vector_index' && actionKey === 'index_status') {
      const count = step.result?.indexed_count
      const message =
        count != null ? `已索引投标文件切片 ${count} 个` : step.message || '暂无索引状态'
      ElMessageBox.alert(message, '向量索引状态', { confirmButtonText: '知道了' })
      return
    }
    if (step.key === 'reranker_search' && actionKey === 'evidence') {
      await showEvidenceResults()
      return
    }
    if (step.key === 'ai_score' && actionKey === 'ai_score') {
      await showAIScoreResults()
      return
    }
    if (step.key === 'generate_report' && actionKey === 'excel') {
      await handleExportExcel()
      return
    }
    if (step.key === 'generate_report' && actionKey === 'word') {
      await handleExportWord()
      return
    }
    if (step.key === 'improvement_suggestions' && actionKey === 'improvement_failed_detail') {
      await showStepFailureDetail(step)
      return
    }
    if (step.key === 'improvement_suggestions' && actionKey === 'improvement_preview') {
      await openScorePreviewFromEvaluation()
      return
    }
    if (step.key === 'improvement_suggestions' && actionKey === 'retry_failed_improvements') {
      const historyRunId =
        step?.result?.history_run_id ||
        evaluationTask.value?.context?.history_run_id ||
        evaluationTask.value?.improvement_progress?.history_run_id
      if (!historyRunId) {
        ElMessage.warning('未找到历史评标记录，无法重试失败项')
        return
      }
      const modelId =
        step?.result?.llm_model_id ||
        evaluationTask.value?.improvement_progress?.current_llm_model_id ||
        null
      try {
        evaluationStarting.value = true
        const result = await retryFailedHistoryImprovementSuggestions(projectId, historyRunId, {
          model_id: modelId
        })
        const progress = result?.data?.progress || result?.progress || {}
        ElMessage.success(
          progress.message ||
            result?.message ||
            `已重试失败项：成功 ${progress.success_count || 0}，失败 ${progress.failed_count || 0}`
        )
        await loadEvaluationStatus({ silent: true })
        await loadEvaluationHistory({ silent: true })
        await loadImprovementFailureMap(historyRunId, { silent: true })
        if (isViewingHistory.value && Number(selectedHistoryRunId.value) === Number(historyRunId)) {
          await loadScoreResults()
        }
      } catch (error) {
        ElMessage.error(error?.response?.data?.message || error?.message || '重试失败项失败')
      } finally {
        evaluationStarting.value = false
      }
    }
  }

  watch(activeTab, async (tab) => {
    if (tab === 'evaluation') {
      await loadEvaluationHistory({ silent: true })
      await refreshEvaluationHistoryMatch({ silent: true })
      await loadEvaluationStatus({ silent: true })
      return
    }
    if (tab === 'results') {
      await loadEvaluationHistory({ silent: true })
      if (isViewingHistory.value && selectedHistoryRunId.value) {
        await loadScoreResults()
      } else {
        // Results tab now requires an explicit history selection.
        reviewWorkbench.value = null
        aiScoreResults.value = []
      }
      return
    }
    if (tab === 'report') {
      await loadEvaluationHistory({ silent: true })
      if (viewHistoryRunId.value && !reviewWorkbench.value) {
        await loadScoreResults()
      }
    }
  })

  // Draft model changes must re-bind page status to the new pending config (not old completed task).
  watch(
    () => {
      const selected = evaluationModelSelection.value?.selected || {}
      return [
        selected.llm || '',
        selected.document_parse || '',
        selected.embedding || '',
        selected.reranker || ''
      ].join('|')
    },
    async (next, prev) => {
      if (!next || next === prev) return
      if (historyConfigSyncDepth > 0) return
      if (!hasValidEvaluationSelection.value) {
        clearHistorySelectionForConfigMismatch()
        return
      }
      await rematchHistoryForCurrentConfig({ reason: 'user_model_change' })
      if (!selectedHistoryRunId.value) {
        await fetchEvaluationTask({ silent: true })
      }
    }
  )

  const shouldAutoOpenChunkModeDialog = (task) => {
    const status = task?.raw_status || task?.status
    return status === 'awaiting_confirmation' && task?.pending_action === 'choose_chunk_mode'
  }

  const shouldAutoOpenOutlineDialog = (task) => {
    const status = task?.raw_status || task?.status
    const pendingAction = task?.pending_action
    if (pendingAction === 'choose_chunk_mode') return false
    if (status === 'awaiting_confirmation' && pendingAction === 'confirm_outline_strategy') {
      return true
    }
    const steps = task?.steps || []
    const outlineStep = steps.find((step) => step.key === 'recognize_outline')
    const confirmStep = steps.find((step) => step.key === 'confirm_outline_strategy')
    return outlineStep?.status === 'success' && confirmStep?.status === 'waiting_confirmation'
  }

  // 文档大纲识别完成、区域1已有大纲结果后，自动弹出确认弹窗。
  watch(
    () => [
      evaluationTask.value?.task_id || evaluationTask.value?.id,
      evaluationRawStatus.value,
      evaluationTask.value?.pending_action,
      (evaluationTask.value?.steps || []).map((step) => `${step.key}:${step.status}`).join('|')
    ],
    ([taskId, status]) => {
      if (shouldAutoOpenChunkModeDialog(evaluationTask.value)) {
        if (!taskId) return
        const key = `${taskId}:chunk-mode`
        if (chunkModeAutoOpenedKey.value === key || chunkModeDialogVisible.value) return
        chunkModeAutoOpenedKey.value = key
        openChunkModeDialog()
        return
      }
      chunkModeAutoOpenedKey.value = null
      if (shouldAutoOpenOutlineDialog(evaluationTask.value)) {
        if (!taskId) return
        const key = `${taskId}`
        if (outlineAutoOpenedKey.value === key) return
        if (outlineConfirmDialogVisible.value) return
        outlineAutoOpenedKey.value = key
        loadOutlineDialogData()
      } else if (status !== 'awaiting_confirmation') {
        outlineAutoOpenedKey.value = null
      }
    },
    { immediate: true }
  )

  onMounted(async () => {
    const ok = await fetchProject()
    if (!ok) return
    await fetchFiles()
    await fetchEvaluationTask()
    await loadEvaluationHistory({ silent: true })
    if (selectedHistoryRunId.value) {
      await selectHistoryRun(selectedHistoryRunId.value, {
        openResults: activeTab.value === 'results',
        force: true
      })
    }
    if (activeTab.value === 'evaluation' && !isViewingHistory.value) {
      await loadEvaluationStatus({ silent: true, skipFilesRefresh: true })
    }
  })

  onUnmounted(() => {
    stopEvaluationPolling()
  })

  return {
    projectId,
    activeTab,
    uploadFileType,
    uploadFileList,
    uploading,
    project,
    files,
    projectLoading,
    filesLoading,
    parseLoadingMap,
    chunkLoadingMap,
    scoreItemLoadingMap,
    resultDialogVisible,
    parseResult,
    parseResultDialogTitle,
    parseFilePickDialogVisible,
    parseFilePickTenderFiles,
    parseFilePickBidFiles,
    outlineConfirmDialogVisible,
    outlineViewReadonly,
    historyStepViewDialogVisible,
    historyStepViewLoading,
    historyStepViewTitle,
    historyStepViewMeta,
    chunkModeDialogVisible,
    chunkModeFiles,
    chunkModeSaving,
    submitChunkModes,
    outlineDialogLoading,
    outlineProfiles,
    outlineConfirmFiles,
    outlineActiveFileId,
    outlinePendingFiles,
    outlineLevelRules,
    outlineSelectedChunkLevel,
    outlineEstimationByLevel,
    outlineLevelOptions,
    outlineTitleFormatOptions,
    outlineSelectedPreview,
    outlineRegion3Visible,
    outlineRegion4Visible,
    outlineProfileNameMap,
    outlineSelectedLevelText,
    activeOutlineProfile,
    outlineBidConfirmFiles,
    outlineAllBidFilesConfirmed,
    outlineActiveFileIndex,
    outlineStatusText,
    outlineStatusTagType,
    switchOutlineFile,
    handlePrevOutlineFile,
    handleNextOutlineFile,
    currentPreviewFileId,
    parseResultFileName,
    tableValidationDialogVisible,
    tableValidationLoading,
    tableValidationFileName,
    tableValidationTables,
    chunksDialogVisible,
    chunkDetailDialogVisible,
    chunksLoading,
    chunks,
    selectedChunk,
    scoreItemsDialogVisible,
    scoreItemsLoading,
    scoreRuleTree,
    scoreRuleAspectSummary,
    aspectNodeMaxScore,
    aspectNodeMinScore,
    scoreRuleQualityWarnings,
    structuredRulesDialogVisible,
    structuredRulesLoading,
    structuredRules,
    structuredRuleEditDialogVisible,
    structuredRuleSaving,
    selectedStructuredRule,
    evidenceSearching,
    vectorIndexing,
    vectorSearching,
    evidenceDialogVisible,
    evidenceDetailDialogVisible,
    evidenceLoading,
    evidenceCandidates,
    evidenceViewTenderText,
    evidenceViewBidText,
    selectedTenderFileText,
    selectedBidFileText,
    selectedEvidence,
    aiScoringLoading,
    excelExporting,
    wordExporting,
    scoreResultsDialogVisible,
    scoreResultDetailDialogVisible,
    scoreResultsLoading,
    aiScoreResults,
    scoreAspectGroups,
    reviewWorkbench,
    reviewWorkbenchStatus,
    reviewWorkbenchMessage,
    canExportReviewReports,
    selectedScoreResult,
    evaluationTask,
    evaluationRawStatus,
    isLiveEvaluationRunning,
    isEvaluationRunning,
    isEvaluationAwaitingConfirmation,
    isEvaluationCompleted,
    canStartOneClickEvaluation,
    canRerunAllEvaluation,
    evaluationStatusHint,
    effectiveEvaluationStatus,
    evaluationStarting,
    evaluationResetting,
    evaluationStuckWarning,
    evaluationSteps,
    evaluationStepsDisplay,
    evaluationDemoStats,
    evaluationModelSelection,
    evaluationModelCatalog,
    evaluationHistoryItems,
    evaluationHistoryGroups,
    evaluationHistoryLoading,
    evaluationHistoryError,
    evaluationHistoryMatch,
    evaluationFileHistoryHint,
    selectedHistoryRunId,
    viewingHistoryRunId,
    selectedHistorySummary,
    historyTaskView,
    historyModelApplyRequest,
    isViewingHistory,
    activeRunningRuns,
    activeRunningRunIds,
    liveHistoryRunId,
    canConfirmEvaluation,
    displayedEvaluationTask,
    canOpenScorePreview,
    loadEvaluationHistory,
    startHistoryPolling,
    stopHistoryPolling,
    refreshEvaluationHistoryMatch,
    rematchHistoryForCurrentConfig,
    selectHistoryRun,
    exitHistoryView,
    openScorePreviewFromEvaluation,
    normalizeModelDisplayName,
    evaluationPreflightLoading,
    evaluationPreflightError,
    evaluationFlowSteps: EVALUATION_FLOW_STEPS,
    loadEvaluationStatus,
    fetchEvaluationPreflight,
    selectedTenderFileIds,
    selectedBidFileIds,
    hasEvaluationFiles,
    canStartEvaluation,
    isTenderSelected,
    isBidSelected,
    toggleTenderFile,
    toggleBidFile,
    onTenderSelectionChange,
    onBidSelectionChange,
    goToEvaluationTab,
    openReportFromResults,
    stepFilePickDialogVisible,
    stepFilePickCandidates,
    stepFilePickTitle,
    confirmStepFilePick,
    cancelStepFilePick,
    tenderFiles,
    bidFiles,
    firstTenderFile,
    projectCode,
    projectStatusText,
    projectStatusType,
    workflowProgressStatus,
    scoreSummary,
    evidenceGroups,
    confidenceLevelText,
    confidenceTagType,
    goBack,
    fetchFiles,
    handleDeleteFile,
    openFilePreviewPage,
    formatSize,
    parseStatusText,
    parseStatusType,
    documentTypeText,
    previewContent,
    chunkFallbackText,
    previewEvidence,
    evidenceFullText,
    formatEvidencePages,
    searchMethodText,
    reviewStatusText,
    scoreStatusText,
    scoreStatusType,
    scoreNodeTypeText,
    formatSourcePages,
    workflowStatusText,
    workflowStatusType,
    stepStatusText,
    stepStatusType,
    stepStatusClass,
    submitUpload,
    handleParse,
    showParseResult,
    showParseResultPicker,
    showParseResultByFileId,
    showTableValidationByFileId,
    showTableValidationFromParseDialog,
    copyTableJson,
    clearParseResultCache,
    handleGenerateChunks,
    showChunks,
    showChunkDetail,
    handleExtractScoreItems,
    showScoreRuleTree,
    handleExtractStructuredRules,
    showStructuredRules,
    showStructuredRuleEdit,
    saveStructuredRuleEdit,
    handleSearchEvidence,
    handleIndexVectors,
    handleVectorSearchEvidence,
    showEvidenceResults,
    showEvidenceDetail,
    handleGenerateAIScore,
    handleExportExcel,
    handleExportWord,
    showAIScoreResults,
    showAIScoreDetail,
    confirmAIScore,
    adjustAIScore,
    updateScoreResult,
    handleStartEvaluation,
    handleResumeEvaluation,
    handleResetEvaluation,
    handleRetryEvaluationStep,
    getStepActions,
    getHistoryStepActions: getStepActions,
    showStepError,
    showStepFailureDetail,
    openImprovementFailureDialog,
    openImprovementDiagnosisFromItem,
    improvementFailureDialogVisible,
    improvementFailureDialogLoading,
    improvementFailureDialog,
    improvementDiagnosisDialogVisible,
    improvementDiagnosisDialogLoading,
    improvementDiagnosisDialog,
    handleStepAction,
    handleHistoryStepAction: handleStepAction,
    isViewingLiveBoundHistoryRun,
    viewHistoryRunId,
    isViewingBoundHistoricalRun,
    workbenchBoundHistoryRunId,
    boundRunDetail,
    runHistoryStepViewFooterAction,
    improvementFailureByItemId,
    loadImprovementFailureMap,
    loadOutlineDialogData,
    handleReRecognizeOutline,
    handleSaveOutlineRules,
    handleConfirmLevelRules,
    handleConfirmChunkStrategy,
    handleAddOutlineLevel,
    handleRemoveOutlineLevel,
    onOutlineRuleFormatChange,
    chineseOrdinal,
    handleContinueEvaluation,
    loadScoreResults
  }
}
