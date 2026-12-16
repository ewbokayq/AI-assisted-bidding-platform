import request from './request'

export function getTaskOutline(taskId) {
  return request.get(`/api/outline/task/${taskId}`, { timeout: 60000 })
}

export function getTaskOutlineFiles(taskId) {
  return request.get(`/api/outline/task/${taskId}/files`, { timeout: 60000 })
}

export function getTaskFileOutline(taskId, fileId) {
  return request.get(`/api/outline/task/${taskId}/file/${fileId}`, { timeout: 60000 })
}

export function recognizeTaskOutline(taskId) {
  return request.post(`/api/outline/recognize/task/${taskId}`, null, { timeout: 0 })
}

export function saveFileOutlineRules(taskId, fileId, payload) {
  return request.post(`/api/outline/task/${taskId}/file/${fileId}/rules`, payload, { timeout: 0 })
}

export function confirmFileOutlineRules(taskId, fileId, payload) {
  return request.post(`/api/outline/task/${taskId}/file/${fileId}/confirm-rules`, payload, { timeout: 60000 })
}

export function previewFileOutlineChunks(taskId, fileId, payload) {
  return request.post(`/api/outline/task/${taskId}/file/${fileId}/preview`, payload, { timeout: 60000 })
}

export function confirmFileChunkStrategy(taskId, fileId, payload) {
  return request.post(`/api/outline/task/${taskId}/file/${fileId}/chunk-strategy`, payload, { timeout: 60000 })
}

export function confirmAllOutlineStrategies(taskId, payload = {}) {
  return request.post(`/api/outline/task/${taskId}/confirm-all`, payload, { timeout: 60000 })
}

export function estimateTaskOutline(taskId, payload) {
  return request.post(`/api/outline/task/${taskId}/estimate`, payload, { timeout: 60000 })
}

export function confirmTaskOutline(taskId, payload) {
  return request.post(`/api/outline/task/${taskId}/confirm`, payload, { timeout: 60000 })
}

export function rebuildTaskOutline(taskId, payload) {
  return request.post(`/api/outline/task/${taskId}/rebuild`, payload, { timeout: 0 })
}
