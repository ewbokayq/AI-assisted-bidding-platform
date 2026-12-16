import request from './request'

export function createProject(data) {
  return request.post('/api/projects', data)
}

export function getProjects(params = {}) {
  return request.get('/api/projects', { params })
}

export function getProject(projectId) {
  return request.get(`/api/projects/${projectId}`)
}

export function getProjectStats() {
  return request.get('/api/projects/stats')
}

export function getProjectDeletePreview(projectId) {
  return request.get(`/api/projects/${projectId}/delete-preview`, {
    silent: true,
    skipErrorToast: true,
    skipFriendlyError: true
  })
}

export function deleteProject(projectId) {
  // Never remap FK / integrity errors to “请重置流程状态” — project delete is independent.
  return request.delete(`/api/projects/${projectId}`, {
    skipFriendlyError: true,
    skipErrorToast: true,
    timeout: 300000
  })
}

export function cleanupOrphanedProjectFiles(projectId) {
  return request.post(`/api/projects/${projectId}/cleanup-orphaned-files`, null, {
    skipFriendlyError: true
  })
}
