const formatImprovementFailedItem = (item, index) => {
  if (!item || typeof item !== 'object') return ''
  const lines = [
    `--- 失败项 ${index + 1}：${item.item_name || `评分项#${item.score_item_id || '?'}`} ---`,
    item.tender_filename ? `所属文件：${item.tender_filename}` : '',
    item.section_path || item.category
      ? `所属章节：${item.section_path || item.category}`
      : '',
    item.score_item_id != null ? `评分项ID：${item.score_item_id}` : '',
    '状态：AI补强建议生成失败',
    item.error_category_label || item.error_category
      ? `失败类别：${item.error_category_label || item.error_category}`
      : '',
    `失败原因：${item.error_message || item.error || '生成失败，详细原因未记录'}`,
    item.model_label || item.model_id ? `实际模型：${item.model_label || item.model_id}` : '',
    item.retry_count != null ? `重试次数：${item.retry_count}` : '',
    item.failed_at ? `失败时间：${item.failed_at}` : '',
    item.score_rule ? `评分规则：${String(item.score_rule).slice(0, 200)}${String(item.score_rule).length > 200 ? '…' : ''}` : ''
  ]
  return lines.filter(Boolean).join('\n')
}

const formatFailedScoreItem = (item) => {
  if (!item || typeof item !== 'object') return ''
  // Improvement-enriched payload (has error_category / tender_filename / generation_status)
  if (
    item.error_category ||
    item.tender_filename ||
    item.generation_status === 'failed' ||
    item.error_category_label
  ) {
    return formatImprovementFailedItem(item, 0).replace(/^--- 失败项 1：/, '评分项：')
  }
  const lines = [
    item.score_item_id != null ? `score_item_id: ${item.score_item_id}` : '',
    item.item_name ? `item_name: ${item.item_name}` : '',
    item.max_score != null ? `max_score: ${item.max_score}` : 'max_score: (空)',
    item.score_rule ? `score_rule: ${item.score_rule}` : '',
    item.evidence_count != null ? `evidence_count: ${item.evidence_count}` : '',
    item.valid_evidence_count != null ? `valid_evidence_count: ${item.valid_evidence_count}` : '',
    item.llm_request_sent != null
      ? `llm_request_sent: ${item.llm_request_sent ? '是' : '否'}`
      : '',
    item.json_parse_error ? `json_parse_error: ${item.json_parse_error}` : '',
    item.error ? `error: ${item.error}` : '',
    item.llm_response ? `llm_response:\n${item.llm_response}` : '',
    item.traceback_summary ? `traceback:\n${item.traceback_summary}` : ''
  ].filter(Boolean)
  return lines.join('\n')
}

export const formatStepErrorDetail = (detail, { improvementMode = false } = {}) => {
  if (!detail || typeof detail !== 'object') return ''
  const failedItems = detail.failed_items
  if (Array.isArray(failedItems) && failedItems.length) {
    const blocks = failedItems.map((item, index) =>
      improvementMode || item.error_category || item.tender_filename
        ? formatImprovementFailedItem(item, index)
        : [`--- 失败项 ${index + 1}：${item.item_name || '未知评分项'} ---`, formatFailedScoreItem(item)].join(
            '\n'
          )
    )
    const summaryParts = []
    if (detail.summary) summaryParts.push(`摘要：${detail.summary}`)
    if (detail.total != null) summaryParts.push(`总评分项：${detail.total}`)
    if (detail.success_count != null) summaryParts.push(`生成成功：${detail.success_count}`)
    if (detail.failed_count != null) summaryParts.push(`生成失败：${detail.failed_count}`)
    if (detail.pending_count != null) summaryParts.push(`未处理/进行中：${detail.pending_count}`)
    const summary = summaryParts.length ? `${summaryParts.join('\n')}\n\n` : ''
    return summary + blocks.join('\n\n')
  }
  const lines = [
    detail.file_id != null ? `file_id: ${detail.file_id}` : '',
    detail.original_filename ? `original_filename: ${detail.original_filename}` : '',
    detail.file_path ? `file_path: ${detail.file_path}` : '',
    detail.file_ext != null ? `file_ext: ${detail.file_ext}` : '',
    detail.resolved_suffix ? `resolved_suffix: ${detail.resolved_suffix}` : '',
    detail.file_exists != null ? `file_exists: ${detail.file_exists}` : '',
    detail.parse_status ? `parse_status: ${detail.parse_status}` : '',
    detail.parser ? `parser: ${detail.parser}` : '',
    detail.error_message ? `error_message: ${detail.error_message}` : '',
    detail.parsed_document_error ? `parsed_document_error: ${detail.parsed_document_error}` : '',
    detail.json_path ? `json_path: ${detail.json_path}` : '',
    detail.json_exists != null ? `json_exists: ${detail.json_exists}` : '',
    detail.traceback_summary ? `traceback:\n${detail.traceback_summary}` : ''
  ].filter(Boolean)
  return lines.join('\n')
}

export const sortImprovementFailedItems = (items) => {
  const list = Array.isArray(items) ? [...items] : []
  list.sort((a, b) => {
    const fileA = String(a?.tender_filename || a?.tender_file_id || '')
    const fileB = String(b?.tender_filename || b?.tender_file_id || '')
    if (fileA !== fileB) return fileA.localeCompare(fileB, 'zh')
    const idA = Number(a?.score_item_id || 0)
    const idB = Number(b?.score_item_id || 0)
    if (idA && idB && idA !== idB) return idA - idB
    return String(a?.item_name || '').localeCompare(String(b?.item_name || ''), 'zh')
  })
  return list
}
