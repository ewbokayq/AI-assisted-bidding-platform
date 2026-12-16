import request from './request'

export function getModelCatalog(options = {}) {
  return request.get('/api/models/catalog', {
    timeout: options.timeout ?? 30000,
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false
  })
}

export function recheckModelHealth(modelIds = null, options = {}) {
  return request.post(
    '/api/models/health/recheck',
    { model_ids: modelIds },
    {
      timeout: options.timeout ?? 120000,
      silent: options.silent ?? false,
      skipErrorToast: options.skipErrorToast ?? false
    }
  )
}

export function previewModelSelection(payload, options = {}) {
  return request.post('/api/models/selection/preview', payload, {
    timeout: options.timeout ?? 30000,
    silent: options.silent ?? true,
    skipErrorToast: options.skipErrorToast ?? true
  })
}

export function getProjectModelSelection(
  projectId,
  { tenderFileIds = [], bidFileIds = [] } = {},
  options = {}
) {
  const params = {}
  if (tenderFileIds?.length) params.tender_file_ids = tenderFileIds.join(',')
  if (bidFileIds?.length) params.bid_file_ids = bidFileIds.join(',')
  return request.get(`/api/models/project/${projectId}/selection`, {
    params,
    timeout: options.timeout ?? 30000,
    silent: options.silent ?? true,
    skipErrorToast: options.skipErrorToast ?? true
  })
}
