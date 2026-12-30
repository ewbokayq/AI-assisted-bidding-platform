export const buildHistoryStepViewMeta = (view, step) => {
  const payload = view?.payload || {}
  const stepName = step?.name || view?.step?.name || view?.step_key || step?.key
  const fields = []
  const pushField = (label, value) => {
    if (value == null || value === '') return
    fields.push({ label, value: String(value) })
  }
  pushField('数据来源', view?.data_source)
  if (view?.step_key === 'vector_index') {
    pushField('索引数量', payload.indexed_count)
    pushField('Embedding模型', payload.embedding_model)
  }
  if (view?.step_key === 'reranker_search') {
    pushField('证据条数', payload.evidence_count)
    pushField('Reranker模型', payload.reranker_model)
  }
  if (view?.step_key === 'generate_chunks') {
    const result = payload.result || {}
    pushField('招标切片数', result.tender_chunk_count)
    pushField('投标切片数', result.bid_chunk_count)
    pushField('切片总数', result.chunk_count || result.total_chunk_count)
  }
  if (view?.step_key === 'parse_files') {
    const parsed = payload.parsed_files || payload.result?.parsed_files || []
    pushField('解析文件数', Array.isArray(parsed) ? parsed.length : null)
    pushField('招标已解析', payload.result?.tender_parsed_count)
    pushField('投标已解析', payload.result?.bid_parsed_count)
  }
  if (view?.step_key === 'extract_score_rules') {
    pushField('评分项数量', payload.item_count ?? payload.result?.item_count)
  }
  if (view?.step_key === 'improvement_suggestions') {
    const progress = payload.improvement_progress || {}
    pushField('生成模型', payload.llm_model)
    pushField('已有建议', progress.covered_count ?? payload.result?.covered_count)
    pushField('模型生成', progress.success_count ?? payload.result?.success_count)
    pushField('规则建议', progress.fallback_count ?? payload.result?.fallback_count)
    pushField('模型失败', progress.failed_count ?? payload.result?.failed_count)
    pushField('总计', progress.total ?? payload.result?.total)
  }
  if (view?.step_key === 'generate_report') {
    pushField('Excel', payload.excel_name)
    pushField('Word', payload.word_name)
    pushField('Excel文件存在', payload.excel_file_exists == null ? null : payload.excel_file_exists ? '是' : '否')
    pushField('Word文件存在', payload.word_file_exists == null ? null : payload.word_file_exists ? '是' : '否')
  }

  let rows = []
  let rowColumns = []
  if (view?.step_key === 'parse_files') {
    rows = (payload.parsed_files || payload.result?.parsed_files || []).map((item) => ({
      file_id: item.file_id ?? item.id,
      file_name: item.file_name || item.original_filename || `文件#${item.file_id || item.id || ''}`,
      file_type: item.file_type || '—',
      parse_status: item.parse_status || item.status || '—',
      error: item.error || item.error_message || ''
    }))
    rowColumns = [
      { prop: 'file_name', label: '文件', minWidth: 180 },
      { prop: 'file_type', label: '类型', minWidth: 80 },
      { prop: 'parse_status', label: '解析状态', minWidth: 100 },
      { prop: 'error', label: '错误', minWidth: 160 }
    ]
  }

  const footerActions = []
  if (view?.step_key === 'generate_report' && payload.can_download_via_api) {
    footerActions.push({ key: 'excel', label: '下载Excel', type: 'primary' })
    footerActions.push({ key: 'word', label: '下载Word', type: 'primary' })
  }
  if (view?.step_key === 'improvement_suggestions') {
    footerActions.push({ key: 'open_results', label: '打开评分结果预览', type: 'primary' })
  }
  if (view?.step_key === 'ai_score' && view?.view_available) {
    footerActions.push({ key: 'open_ai_score', label: '打开AI评分详情', type: 'primary' })
  }

  let jsonText = ''
  if (
    ['parse_files', 'generate_chunks', 'vector_index', 'improvement_suggestions', 'generate_report'].includes(
      view?.step_key
    )
  ) {
    const dump = payload.result || payload.error_detail || payload
    try {
      jsonText = JSON.stringify(dump, null, 2)
    } catch {
      jsonText = ''
    }
  }

  return {
    display_no: view?.display_no,
    run_instance_id: view?.run_instance_id,
    step_key: view?.step_key || step?.key,
    step_name: stepName,
    status: payload.status || step?.status || view?.step?.status,
    message: payload.message || step?.message,
    detail_note: payload.detail_note,
    unavailable_reason: view?.view_available ? null : view?.unavailable_reason,
    fields,
    rows,
    rowColumns,
    footerActions,
    jsonText
  }
}
