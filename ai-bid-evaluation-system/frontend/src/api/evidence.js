import request from './request'

export function searchProjectEvidence(projectId) {
  return request.post(`/api/evidence/search/project/${projectId}`, null, { timeout: 0 })
}

export function searchScoreItemEvidence(scoreItemId) {
  return request.post(`/api/evidence/search/score-item/${scoreItemId}`, null, { timeout: 0 })
}

export function getProjectEvidence(projectId) {
  return request.get(`/api/evidence/project/${projectId}`)
}

export function getProjectEvidenceScoped(
  projectId,
  { selectionHash = null, evaluationTaskId = null } = {}
) {
  const params = {}
  if (selectionHash) params.selection_hash = selectionHash
  if (evaluationTaskId) params.evaluation_task_id = evaluationTaskId
  return request.get(`/api/evidence/project/${projectId}`, { params })
}

export function getScoreItemEvidence(scoreItemId) {
  return request.get(`/api/evidence/score-item/${scoreItemId}`)
}

export function deleteProjectEvidence(projectId) {
  return request.delete(`/api/evidence/project/${projectId}`)
}
