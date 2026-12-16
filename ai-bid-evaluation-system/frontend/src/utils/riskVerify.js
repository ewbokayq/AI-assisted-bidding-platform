/**
 * Extract factual risk content for auto-filling reviewer comments.
 * Priority: cut everything from the first "需人工" onward.
 * Fallback: strip trailing operational boilerplate phrases.
 */
const TRAILING_BOILERPLATE = [
  /[，,；;。.\s]*请(?:评审人员|专家)?(?:进一步)?(?:人工)?(?:复核|核实|核查|确认)(?:后确认)?[。.]?$/u,
  /[，,；;。.\s]*建议(?:人工|专家|评审人员)?(?:进一步)?(?:复核|核实|核查|确认)[。.]?$/u,
  /[，,；;。.\s]*请(?:结合(?:证据|材料))?(?:后)?(?:再)?(?:确认|判断)[。.]?$/u
]

function trimTrailingPunctuation(value) {
  return String(value || '').replace(/[，,；;：:\s。.!？?]+$/u, '').trim()
}

export function extractRiskFact(text) {
  let value = String(text || '').replace(/\s+/g, ' ').trim()
  if (!value) return ''

  // Highest priority: cut from the first occurrence of "需人工".
  const markerIndex = value.indexOf('需人工')
  if (markerIndex >= 0) {
    value = value.slice(0, markerIndex).trim()
    value = trimTrailingPunctuation(value)
    return value
  }

  // Compatibility fallback for older phrasing such as "请人工复核".
  let previous = null
  while (previous !== value) {
    previous = value
    for (const pattern of TRAILING_BOILERPLATE) {
      value = value.replace(pattern, '').trim()
    }
  }

  value = trimTrailingPunctuation(value)
  return value
}

export function mergeReviewerComment(existingComment, extractedFact) {
  const existing = String(existingComment || '').trim()
  const fact = String(extractedFact || '').trim()
  if (!fact) return existing
  if (!existing) return fact
  if (existing.includes(fact)) return existing
  const joiner = /[。.!？?]$/.test(existing) ? '' : '。'
  return `${existing}${joiner}${fact}`
}

export function resolveRiskDisplay({
  hasRiskSignal = false,
  riskVerifyStatus = 'unchecked'
} = {}) {
  const status = riskVerifyStatus || 'unchecked'

  // External score-list risk column: only three unified labels.
  if (status === 'ignored') {
    return {
      riskStatus: 'ignored',
      riskLabel: '已核实-忽略该风险',
      needReview: false
    }
  }
  if (status === 'confirmed') {
    return {
      riskStatus: 'confirmed',
      riskLabel: '已核实-确认有风险',
      needReview: Boolean(hasRiskSignal)
    }
  }
  return {
    riskStatus: 'unchecked',
    riskLabel: '未核实',
    needReview: Boolean(hasRiskSignal)
  }
}
