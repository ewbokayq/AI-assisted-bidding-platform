import request from './request'

export function getEvaluationReport(projectId, historyRunId, options = {}) {
  return request.get(`/api/evaluation/project/${projectId}/history/${historyRunId}/report`, {
    silent: options.silent ?? false,
    skipErrorToast: options.skipErrorToast ?? options.silent ?? false,
    timeout: options.timeout ?? 60000
  })
}

export function generateEvaluationReport(projectId, historyRunId, { force = false, silent = false } = {}) {
  return request.post(
    `/api/evaluation/project/${projectId}/history/${historyRunId}/report/generate`,
    null,
    {
      params: { force },
      silent,
      skipErrorToast: silent,
      timeout: 300000
    }
  )
}
