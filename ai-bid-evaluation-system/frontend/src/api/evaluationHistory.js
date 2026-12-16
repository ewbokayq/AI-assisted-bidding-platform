import request from './request'

export function listEvaluationHistory(projectId, options = {}) {
  const params = {}
  if (options.includeAllExecutions) {
    params.include_all_executions = 1
  }
  return request.get(`/api/evaluation/project/${projectId}/history`, {
    params,
    timeout: options.timeout ?? 60000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function getEvaluationHistoryArtifacts(
  projectId,
  historyRunId,
  stepKey,
  { offset = 0, limit = 50, ...options } = {}
) {
  return request.get(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/artifacts/${encodeURIComponent(stepKey)}`,
    {
      params: { offset, limit },
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? options.silent ?? false
    }
  )
}

export function getEvaluationHistoryDetail(projectId, historyRunId, options = {}) {
  return request.get(`/api/evaluation/project/${projectId}/history/${historyRunId}`, {
    timeout: options.timeout ?? 60000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function getEvaluationHistoryResults(projectId, historyRunId, options = {}) {
  return request.get(`/api/evaluation/project/${projectId}/history/${historyRunId}/results`, {
    timeout: options.timeout ?? 60000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function getEvaluationHistoryStepView(projectId, historyRunId, stepKey, options = {}) {
  return request.get(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/step-views/${encodeURIComponent(stepKey)}`,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? options.silent ?? false
    }
  )
}

export function getEvaluationHistoryScoreItem(projectId, historyRunId, scoreItemId, options = {}) {
  return request.get(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/score-items/${scoreItemId}`,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? options.silent ?? false
    }
  )
}

export function confirmHistoryManualScore(projectId, historyRunId, scoreItemId, data, options = {}) {
  return request.put(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/score-items/${scoreItemId}/confirm`,
    data,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? false
    }
  )
}

export function getHistoryImprovementSuggestion(
  projectId,
  historyRunId,
  scoreItemId,
  options = {}
) {
  return request.get(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/score-items/${scoreItemId}/improvement-suggestion`,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? true,
      skipErrorToast: options.skipErrorToast ?? true
    }
  )
}

export function generateHistoryImprovementSuggestion(
  projectId,
  historyRunId,
  scoreItemId,
  data,
  options = {}
) {
  return request.post(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/score-items/${scoreItemId}/improvement-suggestion/generate`,
    data,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? false
    }
  )
}

export function retryFailedHistoryImprovementSuggestions(
  projectId,
  historyRunId,
  data = {},
  options = {}
) {
  return request.post(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/improvement-suggestions/retry-failed`,
    data,
    {
      timeout: options.timeout ?? 600000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? false
    }
  )
}

export function getHistoryImprovementProgress(projectId, historyRunId, options = {}) {
  return request.get(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/improvement-suggestions/progress`,
    {
      timeout: options.timeout ?? 60000,
      silent: options.silent ?? true,
      skipErrorToast: options.skipErrorToast ?? true
    }
  )
}

export function matchEvaluationHistory(
  projectId,
  { tenderFileIds = [], bidFileIds = [], modelSelection = null } = {},
  options = {}
) {
  const params = {}
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  const selected = modelSelection?.effective || modelSelection?.selected || {}
  if (selected.llm) params.llm_model_id = selected.llm
  if (selected.document_parse) params.document_parse_model_id = selected.document_parse
  if (selected.embedding) params.embedding_model_id = selected.embedding
  if (selected.reranker) params.reranker_model_id = selected.reranker
  return request.get(`/api/evaluation/project/${projectId}/history-match`, {
    params,
    timeout: options.timeout ?? 60000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}
