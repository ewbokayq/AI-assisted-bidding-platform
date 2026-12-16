import request from './request'

export function getReviewWorkbench(
  projectId,
  { tenderFileIds = [], bidFileIds = [], light = true } = {}
) {
  const params = { light }
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  return request.get(`/api/review-workbench/project/${projectId}`, { params })
}

export function getReviewScoreItemDetail(
  scoreItemId,
  { bidFileIds = [], tenderFileIds = [], selectionHash = null } = {}
) {
  const params = {}
  if (bidFileIds?.length) {
    params.bid_file_ids = bidFileIds.join(',')
  }
  if (tenderFileIds?.length) {
    params.tender_file_ids = tenderFileIds.join(',')
  }
  if (selectionHash) {
    params.selection_hash = selectionHash
  }
  return request.get(`/api/review-workbench/score-item/${scoreItemId}`, { params })
}
