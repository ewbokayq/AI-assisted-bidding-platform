export const confidenceLevelText = (level) => {
  const map = { strong: '强相关', medium: '疑似相关', low: '低相关' }
  return map[level] || level || '-'
}

export const confidenceTagType = (level) => {
  const map = { strong: 'success', medium: 'warning', low: 'info' }
  return map[level] || 'info'
}

export const formatSize = (size) => {
  if (!size) return '0 B'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

export const parseStatusText = (status) => {
  const statusMap = {
    not_parsed: '未解析',
    pending: '待解析',
    parsing: '解析中',
    success: '成功',
    failed: '失败'
  }
  return statusMap[status] || '未解析'
}

export const parseStatusType = (status) => {
  const typeMap = {
    not_parsed: 'info',
    pending: 'info',
    parsing: 'warning',
    success: 'success',
    failed: 'danger'
  }
  return typeMap[status] || 'info'
}

export const documentTypeText = (type) => {
  const typeMap = {
    electronic_pdf: '电子版PDF',
    scanned_pdf: '扫描版PDF',
    mixed_pdf: '混合型PDF'
  }
  return typeMap[type] || type || '-'
}

export const previewContent = (content) => {
  if (!content) return '-'
  return content.length > 120 ? `${content.slice(0, 120)}...` : content
}

export const chunkFallbackText = (chunk) => {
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

export const previewEvidence = (row) => {
  const text = getEvidenceText(row)
  if (!text) return evidenceTextMissingTip
  return text.length > 150 ? `${text.slice(0, 150)}...` : text
}

export const evidenceFullText = (row) => row?.evidence_text || evidenceTextMissingTip

export const formatEvidencePages = (row) => {
  if (!row?.page_start && !row?.page_end) return '-'
  return `${row.page_start || '-'}-${row.page_end || '-'}`
}

export const searchMethodText = (method) => {
  const methodMap = {
    keyword: '关键词检索',
    vector: '向量检索',
    vector_rerank: '向量+精排'
  }
  return methodMap[method] || method || '-'
}

export const reviewStatusText = (status) => {
  const statusMap = {
    pending: '待确认',
    confirmed: '已确认',
    adjusted: '已调整'
  }
  return statusMap[status] || status || '-'
}

export const scoreStatusText = (status) => {
  const map = {
    success: '评分完成',
    no_evidence_zero: '未检出有效证据，按 0 分计',
    success_no_evidence: '未找到有效证据，建议人工复核',
    parse_failed: 'AI返回格式异常，建议人工复核',
    model_failed: 'AI模型调用异常，建议人工复核',
    need_review: '待补评，请人工复核'
  }
  return map[status] || status || '-'
}

export const scoreStatusType = (status) => {
  const map = {
    success: 'success',
    no_evidence_zero: 'warning',
    success_no_evidence: 'warning',
    parse_failed: 'warning',
    model_failed: 'warning',
    need_review: 'warning'
  }
  return map[status] || 'info'
}

export const scoreNodeTypeText = (type) => {
  const typeMap = { category: '分类', item: '评分项', sub_item: '子项' }
  return typeMap[type] || type || '-'
}

export const formatSourcePages = (row) => {
  if (!row?.source_page_start && !row?.source_page_end) return '-'
  return `${row.source_page_start || '-'}-${row.source_page_end || '-'}`
}

export const workflowStatusText = (status) => {
  const map = {
    not_started: '未开始',
    pending: '未开始',
    running: '执行中',
    awaiting_confirmation: '待确认',
    queued: '排队中',
    interrupted: '等待恢复',
    partial_failed: '部分失败',
    completed: '已完成',
    failed: '已失败',
    cancelled: '已取消'
  }
  return map[status] || status || '未开始'
}

export const workflowStatusType = (status) => {
  const map = {
    not_started: 'info',
    pending: 'info',
    running: 'warning',
    awaiting_confirmation: 'warning',
    queued: 'info',
    interrupted: 'warning',
    partial_failed: 'warning',
    completed: 'success',
    failed: 'danger',
    cancelled: 'info'
  }
  return map[status] || 'info'
}

const resolveStepDisplayStatus = (stepOrStatus) => {
  if (stepOrStatus?.status === 'success') {
    const result = stepOrStatus.result
    if (stepOrStatus.key === 'ai_score' && result?.ai_score_progress?.pending_count > 0 &&
        !result.ai_score_progress.failed_count) return 'needs_review'
    const suggestions = result?.improvement_progress
    if (stepOrStatus.key === 'improvement_suggestions' && suggestions?.status === 'incomplete') return 'incomplete'
    if (stepOrStatus.key === 'improvement_suggestions' && suggestions?.failed_count > 0 &&
        suggestions.covered_count > 0 && suggestions.covered_count === suggestions.total) return 'retry_model'
  }
  if (typeof stepOrStatus === 'object' && stepOrStatus?.result?.partial_failure) {
    return 'partial_failure'
  }
  return typeof stepOrStatus === 'object' ? stepOrStatus?.status : stepOrStatus
}

export const stepStatusText = (stepOrStatus) => {
  const status = resolveStepDisplayStatus(stepOrStatus)
  const map = {
    pending: '未开始',
    running: '执行中',
    success: '成功',
    waiting_confirmation: '等待人工确认',
    needs_review: '有待补评项',
    retry_model: '模型可重试',
    incomplete: '部分未生成',
    failed: '失败',
    partial_failure: '部分失败，需人工处理'
  }
  return map[status] || '未开始'
}

export const stepStatusType = (stepOrStatus) => {
  const status = resolveStepDisplayStatus(stepOrStatus)
  const map = {
    pending: 'info',
    running: 'primary',
    success: 'success',
    waiting_confirmation: 'warning',
    needs_review: 'warning',
    retry_model: 'warning',
    incomplete: 'warning',
    failed: 'danger',
    partial_failure: 'warning'
  }
  return map[status] || 'info'
}

export const stepStatusClass = (stepOrStatus) => {
  const status = resolveStepDisplayStatus(stepOrStatus)
  const map = {
    pending: 'step-pending',
    running: 'step-running',
    success: 'step-success',
    waiting_confirmation: 'step-partial-failure',
    needs_review: 'step-partial-failure',
    retry_model: 'step-partial-failure',
    incomplete: 'step-partial-failure',
    failed: 'step-failed',
    partial_failure: 'step-partial-failure'
  }
  return map[status] || 'step-pending'
}
