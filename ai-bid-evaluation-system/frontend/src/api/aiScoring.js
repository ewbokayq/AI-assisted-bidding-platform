import request from './request'

export function scoreProject(projectId) {
  return request.post(`/api/ai-scoring/score/project/${projectId}`, null, {
    timeout: 0
  })
}

export function scoreItem(scoreItemId) {
  return request.post(`/api/ai-scoring/score/item/${scoreItemId}`, null, {
    timeout: 0
  })
}

export function getProjectScoreResults(projectId) {
  return request.get(`/api/ai-scoring/project/${projectId}`)
}

export function confirmScoreResult(resultId, data) {
  return request.put(`/api/ai-scoring/result/${resultId}/confirm`, data)
}
