import request from './request'

const RUN_TIMEOUT_MS = 0
const STATUS_POLL_TIMEOUT_MS = 60000

export function getEvaluationTask(
  projectId,
  { tenderFileIds = [], bidFileIds = [], modelSelection = null } = {},
  options = {}
) {
  const params = {}
  if (options.clientRequestId) params.client_request_id = options.clientRequestId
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
  return request.get(`/api/evaluation/project/${projectId}`, {
    params,
    timeout: options.timeout ?? STATUS_POLL_TIMEOUT_MS,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function getEvaluationPreflight(
  projectId,
  { tenderFileIds = [], bidFileIds = [], modelSelection = null } = {},
  options = {}
) {
  const params = {}
  const llm = modelSelection?.effective?.llm || modelSelection?.selected?.llm
  if (llm) params.llm_model_id = llm
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  return request.get(`/api/evaluation/project/${projectId}/preflight`, {
    params,
    timeout: options.timeout ?? 60000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function runEvaluation(projectId, { tenderFileIds, bidFileIds, rerunAll = false, modelSelection = null, clientRequestId }) {
  const body = {
    tender_file_ids: tenderFileIds,
    bid_file_ids: bidFileIds,
    rerun_all: rerunAll,
    client_request_id: clientRequestId
  }
  if (modelSelection) {
    body.model_selection = modelSelection
  }
  return request.post(
    `/api/evaluation/project/${projectId}/run`,
    body,
    {
      // This request only accepts a run. On timeout we reconcile by request ID.
      timeout: 12000,
      skipErrorToast: true
    }
  )
}

export function startEvaluation(projectId, force = false, tenderFileId, bidFileId) {
  return request.post(`/api/evaluation/project/${projectId}/start`, null, {
    params: {
      force,
      tender_file_id: tenderFileId,
      bid_file_id: bidFileId
    },
    timeout: RUN_TIMEOUT_MS
  })
}

export function retryEvaluationStep(
  projectId,
  stepKey,
  tenderFileIds,
  bidFileIds,
  { historyRunId = null } = {}
) {
  const params = {
    tender_file_ids: tenderFileIds?.join(','),
    bid_file_ids: bidFileIds?.join(',')
  }
  if (historyRunId) params.history_run_id = historyRunId
  return request.post(`/api/evaluation/project/${projectId}/steps/${stepKey}/retry`, null, {
    params,
    timeout: RUN_TIMEOUT_MS
  })
}

export function resetEvaluationTask(projectId, { tenderFileIds = [], bidFileIds = [] } = {}) {
  const params = {}
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  return request.post(`/api/evaluation/project/${projectId}/reset`, null, {
    params,
    timeout: STATUS_POLL_TIMEOUT_MS
  })
}

export function saveChunkModes(projectId, payload) {
  return request.post(`/api/evaluation/project/${projectId}/chunk-modes`, payload, {
    timeout: RUN_TIMEOUT_MS,
    skipErrorToast: true
  })
}

export function resumeEvaluation(
  projectId,
  { tenderFileIds = [], bidFileIds = [], historyRunId = null } = {}
) {
  const params = {}
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  if (historyRunId) {
    params.history_run_id = historyRunId
  }
  return request.post(`/api/evaluation/project/${projectId}/resume`, null, {
    params,
    timeout: RUN_TIMEOUT_MS,
    skipErrorToast: true
  })
}
