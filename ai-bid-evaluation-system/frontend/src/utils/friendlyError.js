export const FRIENDLY_WORKFLOW_ERROR = '当前流程状态异常，请点击重置流程状态后重新执行。'

export const GENERIC_SERVER_MESSAGES = new Set(['服务器内部错误', 'Internal Server Error', '请求失败'])

const DB_ERROR_PATTERNS = [
  'duplicate entry',
  'foreign key constraint',
  'staledataerror',
  'integrityerror',
  'uq_evaluation_tasks',
  'cannot add or update a child row',
  'cannot delete or update a parent row',
  'data too long for column'
]

export function isDatabaseOrStateError(text) {
  const lowered = String(text || '').toLowerCase()
  return DB_ERROR_PATTERNS.some((pattern) => lowered.includes(pattern))
}

export function toFriendlyError(message, detail = '') {
  const combined = [message, detail].filter(Boolean).join(' ')
  // Project deletion is independent of evaluation workflow; never tell users to "reset flow".
  if (/删除项目|项目删除|残留文件|评标任务正在停止/.test(combined)) {
    return {
      friendly: message || detail || '项目删除失败，请稍后重试',
      detail: detail && detail !== message ? detail : ''
    }
  }
  if (isDatabaseOrStateError(combined)) {
    return {
      friendly: FRIENDLY_WORKFLOW_ERROR,
      detail: combined
    }
  }
  return {
    friendly: message || detail || '操作失败，请稍后重试',
    detail: detail && detail !== message ? detail : ''
  }
}

export function extractFriendlyError(error, fallback = '操作失败，请稍后重试') {
  const responseData = error?.response?.data || {}
  const message = responseData.message || error?.message || ''
  const detail = responseData?.data?.error || ''
  if (!message && !detail) {
    return { friendly: fallback, detail: '' }
  }
  return toFriendlyError(message, detail)
}
