import request from './request'

export function extractStructuredRules(fileId, { selectionHash = null, evaluationTaskId = null } = {}) {
  const params = {}
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  if (evaluationTaskId) {
    params.evaluation_task_id = evaluationTaskId
  }
  return request.post(`/api/structured-rules/extract/${fileId}`, null, {
    params,
    timeout: 0
  })
}

export function getFileStructuredRules(
  fileId,
  { selectionHash = null, evaluationTaskId = null } = {}
) {
  const params = {}
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  if (evaluationTaskId) {
    params.evaluation_task_id = evaluationTaskId
  }
  return request.get(`/api/structured-rules/file/${fileId}`, { params })
}

export function updateStructuredRule(ruleId, payload) {
  return request.put(`/api/structured-rules/${ruleId}`, payload)
}
