import { collectScoreLeaves, fileStem } from './scoreAspectCards.js'
import { resolveRiskDisplay } from './riskVerify.js'

function truncateText(text, max = 72) {
  const value = String(text || '').replace(/\s+/g, ' ').trim()
  if (!value) return ''
  if (value.length <= max) return value
  return `${value.slice(0, max)}…`
}

function leafHasRiskSignal(leaf) {
  const ai = leaf?.ai_score_result || {}
  if (leaf?.need_manual_review || ai.need_manual_review || ai.risk_warning) return true
  if (['no_evidence_zero', 'success_no_evidence', 'parse_failed', 'need_review', 'model_failed'].includes(ai.score_status)) {
    return true
  }
  if (leaf?.review_status === 'risk') return true
  const suggested = ai.suggested_score
  if (suggested == null || suggested === '') return false
  const value = Number(suggested)
  if (!Number.isFinite(value)) return true
  const minScore = leaf?.min_score
  const maxScore = leaf?.max_score
  if (minScore != null && minScore !== '' && value < Number(minScore)) return true
  if (maxScore != null && maxScore !== '' && value > Number(maxScore)) return true
  return false
}

function isManualScored(leaf) {
  if (leaf?.is_manual_scored) return true
  const ai = leaf?.ai_score_result || {}
  return (
    ai.final_score != null
    && ['confirmed', 'adjusted'].includes(ai.review_status || leaf?.review_status)
  )
}

function walkGroupedRows(node, ancestors = [], tenderFileId = null, rows = []) {
  const fileId = Number(
    node?.tender_file_id || node?.source_file_id || node?.file_id || tenderFileId || 0
  )
  const children = node?.children || []
  const title = node?.title || node?.item_name || node?.category || ''
  if (children.length) {
    const nextAncestors = title ? [...ancestors, title] : ancestors
    children.forEach((child) => walkGroupedRows(child, nextAncestors, fileId, rows))
    return rows
  }
  if (!(node?.node_type === 'item' || node?.score_item_id || node?.ai_score_result)) {
    return rows
  }
  const ai = node?.ai_score_result || {}
  const projectTitle = ancestors[0] || title
  const factorTitle = ancestors.length > 1 ? ancestors[1] : ''
  const contentTitle = title || ai.item_name || '评分项'
  const ruleText = node?.score_rule || node?.source_text || ''
  const scored = isManualScored(node)
  const hasRiskSignal = leafHasRiskSignal(node)
  const riskVerifyStatus = node.risk_verify_status || 'unchecked'
  const riskDisplay = resolveRiskDisplay({
    hasRiskSignal,
    riskVerifyStatus
  })
  rows.push({
    key: `${fileId}-${node.score_item_id || node.id || contentTitle}`,
    scoreItemId: Number(node.score_item_id || 0),
    tenderFileId: fileId,
    projectTitle,
    factorTitle,
    contentTitle,
    contentSummary: truncateText(contentTitle, 48),
    ruleSummary: truncateText(ruleText || contentTitle, 80),
    ruleText,
    minScore: node.min_score ?? ai.min_score ?? null,
    maxScore: node.max_score ?? ai.max_score ?? null,
    allowedScores: normalizeAllowedScores(node.allowed_scores ?? ai.allowed_scores),
    suggestedScore: ai.suggested_score ?? null,
    // Keep numeric 0 as a valid saved manual score (?? only replaces null/undefined).
    finalScore: scored ? (ai.final_score ?? null) : null,
    isManualScored: scored,
    manualStatus: scored ? 'confirmed' : 'pending',
    hasRiskSignal,
    needReview: riskDisplay.needReview,
    riskStatus: riskDisplay.riskStatus,
    riskLabel: riskDisplay.riskLabel,
    riskVerifyStatus,
    reviewStatus: scored ? (ai.review_status || node.review_status || 'confirmed') : 'pending',
    reviewerComment: node.reviewer_comment || ai.reviewer_comment || '',
    evidenceVerifyStatus: node.evidence_verify_status || 'unchecked',
    manualScoreVersion: node.manual_score_version || null,
    scoreStatus: ai.score_status || null,
    riskWarning: ai.risk_warning || '',
    scoreReason: ai.score_reason || '',
    evidenceSummary: ai.evidence_summary || '',
    ancestors,
    node
  })
  return rows
}

export function buildAspectSections({
  tenderFiles = [],
  selectedTenderFileIds = [],
  scoreTree = [],
  manualStats = null
} = {}) {
  const selected = (selectedTenderFileIds || []).map((id) => Number(id)).filter(Boolean)
  const fileMap = new Map(
    (tenderFiles || []).map((file) => [Number(file.id), file])
  )
  const statsMap = new Map(
    ((manualStats?.aspects) || []).map((item) => [Number(item.tender_file_id), item])
  )
  const sections = []
  const roots = (scoreTree || []).filter((root) => {
    const fileId = Number(root.tender_file_id || root.source_file_id || root.file_id)
    if (!Number.isFinite(fileId)) return false
    if (selected.length && !selected.includes(fileId)) return false
    return true
  })

  const orderedIds = selected.length
    ? selected
    : roots.map((root) => Number(root.tender_file_id || root.source_file_id || root.file_id))

  const uniqueIds = [...new Set(orderedIds.filter(Boolean))]
  uniqueIds.forEach((fileId) => {
    const root = roots.find(
      (item) => Number(item.tender_file_id || item.source_file_id || item.file_id) === fileId
    )
    if (!root) return
    const file = fileMap.get(fileId)
    const rows = walkGroupedRows(root, [], fileId, [])
    const leaves = collectScoreLeaves(root)
    const stats = statsMap.get(fileId) || null
    sections.push({
      tenderFileId: fileId,
      name: root.title || root.category || fileStem(file?.original_filename || file?.filename),
      filename: file?.original_filename || file?.filename || '',
      rows,
      leaves,
      stats
    })
  })
  return sections
}

export function formatScoreDisplay(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return number.toFixed(2).replace(/\.00$/, '').replace(/(\.\d)0$/, '$1')
}

function normalizeAllowedScores(raw) {
  if (!Array.isArray(raw) || !raw.length) return null
  const values = raw
    .map((item) => Number(item))
    .filter((item) => Number.isFinite(item))
  return values.length ? values : null
}

function scoresAlmostEqual(left, right) {
  return Math.abs(Number(left) - Number(right)) < 1e-9
}

export function scoreReviewNote({ scoreStatus, suggestedScore, minScore, maxScore, allowedScores, scoreStep }) {
  if (scoreStatus === 'no_evidence_zero') {
    return '未检索到有效证据，本项按 0 分计，即使招标最低分高于 0。请核对投标原文及附件，确认是否有遗漏。'
  }
  if (scoreStatus === 'success_no_evidence') return '本次历史评标未找到有效证据，未计分，请人工复核。'
  if (scoreStatus === 'parse_failed') return '模型返回内容未通过校验，请人工复核。'
  if (scoreStatus === 'model_failed') return '模型调用异常，请人工复核。'
  if (suggestedScore == null || suggestedScore === '') return '待补评。本项未计入 AI 得分，请核对评分规则和投标原文。'
  const score = Number(suggestedScore)
  if (score < minScore || score > maxScore) return 'AI 建议分超出评分范围，请人工复核。'
  const offGrade = allowedScores?.length
    ? !allowedScores.some(value => scoresAlmostEqual(value, score))
    : scoreStep > 0 && !scoresAlmostEqual((score - minScore) / scoreStep, Math.round((score - minScore) / scoreStep))
  return offGrade ? 'AI 建议分在评分范围内，介于招标档位之间。请核对理由，人工评分仍需符合招标档位。' : ''
}

/**
 * Resolve the score used by overview stats.
 * Priority: saved valid manual score (including 0) > AI suggested score.
 * Missing / empty values are NOT treated as 0.
 */
export function resolveEffectiveStatScore(row) {
  if (!row) return null
  if (row.isManualScored) {
    const manual = row.finalScore
    if (manual !== null && manual !== undefined && manual !== '') {
      const value = Number(manual)
      if (Number.isFinite(value)) return value
    }
  }
  const suggested = row.suggestedScore
  if (suggested !== null && suggested !== undefined && suggested !== '') {
    const value = Number(suggested)
    if (Number.isFinite(value)) return value
  }
  return null
}

/**
 * Legal min/max for one leaf.
 * Prefer discrete allowed_scores extremes when present; otherwise use minScore/maxScore.
 * Do not invent bounds from free-text rules here.
 */
export function resolveLegalScoreBounds(row) {
  const allowed = normalizeAllowedScores(row?.allowedScores)
  if (allowed?.length) {
    return {
      minScore: Math.min(...allowed),
      maxScore: Math.max(...allowed)
    }
  }
  const minRaw = row?.minScore
  const maxRaw = row?.maxScore
  const minScore =
    minRaw === null || minRaw === undefined || minRaw === ''
      ? null
      : Number(minRaw)
  const maxScore =
    maxRaw === null || maxRaw === undefined || maxRaw === ''
      ? null
      : Number(maxRaw)
  return {
    minScore: Number.isFinite(minScore) ? minScore : null,
    maxScore: Number.isFinite(maxScore) ? maxScore : null
  }
}

/**
 * Aspect overview counters for the current tender file.
 *
 * - atLegalMinCount: effective score equals THAT item's legal minimum
 * - atLegalMaxCount: effective score equals THAT item's legal maximum
 * - zeroScoreCount: effective score === 0, including manual scores
 * - noEvidenceCount: AI applied the explicit no-evidence rule, even if a reviewer later changed the score
 *
 * The three counters are NOT mutually exclusive.
 * Effective score priority: saved manual score (incl. 0) > AI suggested score.
 */
export function computeAspectScoreStatCounts(rows = []) {
  let atLegalMinCount = 0
  let atLegalMaxCount = 0
  let zeroScoreCount = 0
  let noEvidenceCount = 0

  for (const row of rows || []) {
    if (!row || !row.scoreItemId) continue
    if (row.scoreStatus === 'no_evidence_zero') noEvidenceCount += 1
    const effective = resolveEffectiveStatScore(row)
    if (effective === null) continue

    if (scoresAlmostEqual(effective, 0)) {
      zeroScoreCount += 1
    }

    const bounds = resolveLegalScoreBounds(row)
    if (bounds.minScore !== null && scoresAlmostEqual(effective, bounds.minScore)) {
      atLegalMinCount += 1
    }
    if (bounds.maxScore !== null && scoresAlmostEqual(effective, bounds.maxScore)) {
      atLegalMaxCount += 1
    }
  }

  return {
    atLegalMinCount,
    atLegalMaxCount,
    zeroScoreCount,
    noEvidenceCount
  }
}

/** @deprecated Use computeAspectScoreStatCounts. Kept temporarily for import safety. */
export function computeExtremeScoreItems(rows = []) {
  const counts = computeAspectScoreStatCounts(rows)
  return {
    lowest: { count: counts.atLegalMinCount },
    highest: { count: counts.atLegalMaxCount },
    zeroScoreCount: counts.zeroScoreCount
  }
}

export function formatScoreRange(minScore, maxScore) {
  const minText = formatScoreDisplay(minScore)
  const maxText = formatScoreDisplay(maxScore)
  if (minText === '—' && maxText === '—') return '—'
  if (minText === '—') return maxText
  if (maxText === '—') return minText
  if (minText === maxText) return minText
  return `${minText}–${maxText}`
}

export function filterScoreRows(rows, { filter = 'all', keyword = '' } = {}) {
  const text = String(keyword || '').trim().toLowerCase()
  return (rows || []).filter((row) => {
    if (filter === 'pending' && row.isManualScored) return false
    if (filter === 'scored' && !row.isManualScored) return false
    if (filter === 'need_review' && !row.needReview) return false
    if (filter === 'no_evidence_zero' && row.scoreStatus !== 'no_evidence_zero') return false
    if (filter === 'ai_pending' && row.suggestedScore != null) return false
    if (filter === 'improvement_failed' && !row.improvementFailed) return false
    if (!text) return true
    const haystack = [
      row.contentTitle,
      row.projectTitle,
      row.factorTitle,
      row.ruleText,
      row.scoreReason,
      row.riskWarning
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(text)
  })
}

export function groupRowsForTable(rows) {
  const groups = []
  let currentProject = null
  let currentFactor = null
  rows.forEach((row) => {
    if (!currentProject || currentProject.title !== row.projectTitle) {
      currentProject = {
        type: 'project',
        key: `project-${row.tenderFileId}-${row.projectTitle}`,
        title: row.projectTitle,
        factors: []
      }
      groups.push(currentProject)
      currentFactor = null
    }
    const factorTitle = row.factorTitle || '评审要素'
    if (!currentFactor || currentFactor.title !== factorTitle) {
      currentFactor = {
        type: 'factor',
        key: `factor-${row.tenderFileId}-${row.projectTitle}-${factorTitle}`,
        title: factorTitle,
        rows: []
      }
      currentProject.factors.push(currentFactor)
    }
    currentFactor.rows.push(row)
  })
  return groups
}
