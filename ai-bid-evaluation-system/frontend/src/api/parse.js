import request from './request'

export function parseFile(fileId) {
  return request.post(`/api/parse/file/${fileId}`, null, { timeout: 0 })
}

export function getParseResult(fileId) {
  return request.get(`/api/parse/file/${fileId}`)
}

export function getProjectParseResults(projectId) {
  return request.get(`/api/parse/project/${projectId}`)
}

export function getFileTables(fileId) {
  return request.get(`/api/tables/file/${fileId}`)
}
