import request from './request'

export function indexProjectBidChunks(projectId) {
  return request.post(`/api/vector/index/project/${projectId}`, null, {
    timeout: 0
  })
}

export function searchScoreItemVector(scoreItemId) {
  return request.post(`/api/vector/search/score-item/${scoreItemId}`)
}

export function searchProjectVector(projectId, useReranker = true) {
  return request.post(`/api/vector/search/project/${projectId}`, null, {
    params: { use_reranker: useReranker },
    timeout: 0
  })
}
