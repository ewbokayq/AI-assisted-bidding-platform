import request from './request'

export function uploadProjectFile({ projectId, fileType, file, projectType = 'evaluation', comparisonRole }) {
  const formData = new FormData()
  formData.append('project_id', projectId)
  formData.append('file_type', fileType)
  formData.append('project_type', projectType)
  if (comparisonRole) formData.append('comparison_role', comparisonRole)
  formData.append('file', file)

  return request.post('/api/files/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data'
    },
    timeout: 0
  })
}

export function getProjectFiles(projectId, options = {}) {
  return request.get(`/api/files/project/${projectId}`, {
    params: { project_type: options.projectType || 'evaluation' },
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function deleteFile(fileId, { projectType = 'evaluation', projectId } = {}) {
  return request.delete(`/api/files/${fileId}`, {
    params: { project_type: projectType, project_id: projectId },
    skipFriendlyError: true
  })
}

export function getFilePreview(fileId) {
  return request.get(`/api/files/${fileId}/preview`)
}

export function getFilePreviewInfo(fileId) {
  return request.get(`/api/files/${fileId}/preview-info`)
}

export function getFilePreviewPages(fileId) {
  return request.get(`/api/files/${fileId}/preview-pages`)
}

export function getFileRawUrl(fileId) {
  return `${request.defaults.baseURL}/api/files/${fileId}/raw`
}

export function getFileDownloadUrl(fileId) {
  return `${request.defaults.baseURL}/api/files/${fileId}/download`
}
