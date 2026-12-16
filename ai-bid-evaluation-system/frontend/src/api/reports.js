import axios from 'axios'
import { ElMessage } from 'element-plus'

import { API_BASE_URL } from './request'

const fileClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 0,
  responseType: 'blob'
})

function downloadBlob(blob, filename) {
  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(url)
}

function parseFilename(contentDisposition, fallback) {
  if (!contentDisposition) {
    return fallback
  }
  const utfMatch = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i)
  if (utfMatch?.[1]) {
    return decodeURIComponent(utfMatch[1])
  }
  const plainMatch = contentDisposition.match(/filename="?([^";]+)"?/i)
  if (plainMatch?.[1]) {
    return plainMatch[1]
  }
  return fallback
}

function buildReportParams({
  tenderFileIds = [],
  bidFileIds = [],
  selectionHash = null,
  historyRunId = null
} = {}) {
  const params = {}
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  if (historyRunId) {
    params.history_run_id = historyRunId
  }
  return params
}

async function downloadReport(projectId, type, options = {}) {
  const path =
    type === 'excel'
      ? `/api/reports/project/${projectId}/excel`
      : `/api/reports/project/${projectId}/word`
  const fallback =
    type === 'excel'
      ? `AI辅助评标评分表_${projectId}.xlsx`
      : `AI辅助评标报告_${projectId}.docx`

  try {
    const response = await fileClient.get(path, {
      params: buildReportParams(options)
    })
    const contentType = response.headers['content-type'] || ''
    if (contentType.includes('application/json')) {
      const text = await response.data.text()
      const result = JSON.parse(text)
      ElMessage.error(result.message || '导出失败')
      return
    }
    const filename = parseFilename(response.headers['content-disposition'], fallback)
    downloadBlob(response.data, filename)
  } catch (error) {
    if (error.response?.data instanceof Blob) {
      try {
        const text = await error.response.data.text()
        const result = JSON.parse(text)
        ElMessage.error(result.message || '导出失败')
        return
      } catch {
        // ignore parse error
      }
    }
    ElMessage.error(error.message || '导出失败')
    throw error
  }
}

export function downloadProjectExcel(projectId, options = {}) {
  return downloadReport(projectId, 'excel', options)
}

export function downloadProjectWord(projectId, options = {}) {
  return downloadReport(projectId, 'word', options)
}
