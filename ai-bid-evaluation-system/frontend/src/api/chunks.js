import request from './request'

export function generateChunks(fileId) {
  return request.post(`/api/chunks/generate/${fileId}`, null, { timeout: 0 })
}

export function regenerateChunks(fileId) {
  return request.post(`/api/chunks/regenerate/${fileId}`, null, { timeout: 0 })
}

export function getFileChunks(fileId, selectionHash) {
  return request.get(`/api/chunks/file/${fileId}`, { params: { selection_hash: selectionHash } })
}

export function getChunkDetail(chunkId) {
  return request.get(`/api/chunks/${chunkId}`)
}
