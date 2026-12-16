import request from './request'

export function extractScoreItems(fileId) {
  return request.post(`/api/score-items/extract/${fileId}`, null, { timeout: 0 })
}

export function getProjectScoreItems(projectId) {
  return request.get(`/api/score-items/project/${projectId}`)
}

export function getFileScoreItems(fileId) {
  return request.get(`/api/score-items/file/${fileId}`)
}

export function getFileScoreRuleTree(
  fileId,
  { evaluationTaskId = null, selectionHash = null } = {}
) {
  const params = {}
  if (evaluationTaskId) {
    params.evaluation_task_id = evaluationTaskId
  }
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  return request.get(`/api/score-items/tree/file/${fileId}`, { params })
}

export function getProjectScoreRuleTree(
  projectId,
  { evaluationTaskId = null, selectionHash = null, fileId = null } = {}
) {
  const params = {}
  if (evaluationTaskId) {
    params.evaluation_task_id = evaluationTaskId
  }
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  if (fileId) {
    params.file_id = fileId
  }
  return request.get(`/api/score-items/tree/project/${projectId}`, { params })
}

export function getScoreRuleTreeByTask(evaluationTaskId, { fileId = null } = {}) {
  const params = {}
  if (fileId) {
    params.file_id = fileId
  }
  return request.get(`/api/score-rule-nodes/task/${evaluationTaskId}`, { params })
}

export function getScoreRuleTreeByProject(
  projectId,
  { evaluationTaskId = null, selectionHash = null, fileId = null } = {}
) {
  const params = {}
  if (evaluationTaskId) {
    params.evaluation_task_id = evaluationTaskId
  }
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  if (fileId) {
    params.file_id = fileId
  }
  return request.get(`/api/score-rule-nodes/project/${projectId}`, { params })
}

export function deleteFileScoreItems(fileId) {
  return request.delete(`/api/score-items/file/${fileId}`)
}
