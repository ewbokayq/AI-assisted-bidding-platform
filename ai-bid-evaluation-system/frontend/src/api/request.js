import axios from 'axios'
import { ElMessage } from 'element-plus'

import { GENERIC_SERVER_MESSAGES, toFriendlyError } from '../utils/friendlyError'

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

const request = axios.create({
  baseURL: API_BASE_URL,
  timeout: 300000
})

export function isRequestCanceled(error) {
  if (!error) return false
  const code = error.code
  const name = error.name
  const message = String(error.message || '')
  return (
    code === 'ERR_CANCELED' ||
    code === 'ECONNABORTED' && message.toLowerCase().includes('cancel') ||
    name === 'CanceledError' ||
    name === 'AbortError' ||
    axios.isCancel?.(error) === true ||
    message === 'canceled' ||
    message.toLowerCase().includes('aborted')
  )
}

export function formatRequestUrl(config) {
  if (!config) return ''
  const base = (config.baseURL || '').replace(/\/$/, '')
  const path = config.url || ''
  if (path.startsWith('http')) return path
  return `${base}${path.startsWith('/') ? '' : '/'}${path}`
}

export function formatApiErrorMessage(error) {
  const config = error?.config
  const url = formatRequestUrl(config)
  const method = (config?.method || 'get').toUpperCase()
  const isConfirmOutlineStrategy = /\/api\/outline\/task\/\d+\/(confirm-all|confirm)$/.test(url)

  if (isRequestCanceled(error)) {
    return null
  }

  const response = error?.response
  if (response) {
    const data = response.data || {}
    let message = data.message || ''
    const detail =
      (typeof data?.data?.error === 'string' && data.data.error) ||
      (typeof data.detail === 'string' && data.detail) ||
      ''
    if (response.status >= 500 && detail && (!message || GENERIC_SERVER_MESSAGES.has(message))) {
      message = detail
    }
    if (config?.skipFriendlyError) {
      const raw = message || detail || `接口请求失败：HTTP ${response.status}`
      return isConfirmOutlineStrategy ? `确认切片策略失败：${raw}` : raw
    }
    const { friendly } = toFriendlyError(message, detail)
    const resolved = friendly || `接口请求失败：HTTP ${response.status}`
    return isConfirmOutlineStrategy ? `确认切片策略失败：${resolved}` : resolved
  }

  if (error?.code === 'ECONNABORTED' || String(error?.message || '').includes('timeout')) {
    if (url.includes('/api/vector/index/project/')) {
      return '向量索引任务仍可能在后台运行，请稍后刷新查看。'
    }
    const timeoutMsg = `接口请求超时：${method} ${url}`
    return isConfirmOutlineStrategy ? `确认切片策略失败：${timeoutMsg}` : timeoutMsg
  }

  const raw = error?.message || '网络异常'
  if (raw === 'Network Error') {
    return `无法连接服务器，请确认后端服务已启动（${url}）`
  }

  const fallback = `接口请求失败：${method} ${url}，原因：${raw}`
  return isConfirmOutlineStrategy ? `确认切片策略失败：${fallback}` : fallback
}

export function logRequestError(error, context = '') {
  console.error(context || '请求失败', {
    url: formatRequestUrl(error?.config),
    method: error?.config?.method,
    status: error?.response?.status,
    data: error?.response?.data,
    code: error?.code,
    message: error?.message
  })
}

request.interceptors.response.use(
  (response) => {
    const result = response.data
    if (result?.code && result.code !== 200) {
      const config = response.config || {}
      if (!config.silent && !config.skipErrorToast) {
        const url = formatRequestUrl(config)
        ElMessage.error(result.message || `接口请求失败：${url}`)
      }
      const err = new Error(result.message || '请求失败')
      err.response = response
      err.config = response.config
      return Promise.reject(err)
    }
    return result
  },
  (error) => {
    if (!error.config?.silent && !error.config?.skipErrorToast && !isRequestCanceled(error)) {
      const message = formatApiErrorMessage(error)
      if (message) {
        ElMessage.error(message)
      }
    }
    return Promise.reject(error)
  }
)

export default request
