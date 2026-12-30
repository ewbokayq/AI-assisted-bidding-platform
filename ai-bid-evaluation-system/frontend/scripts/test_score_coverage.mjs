/** Run with node scripts/test_score_coverage.mjs from frontend/. */
import assert from 'node:assert/strict'
import {
  buildAspectSections,
  computeAspectScoreStatCounts,
  filterScoreRows,
  formatScoreDisplay,
  scoreReviewNote
} from '../src/utils/scoreListBuilder.js'
import {
  extractImprovementProgress,
  mergeExecutionProgressViews,
  normalizeImprovementProgress,
  summarizeScoring
} from '../src/utils/evaluationProgress.js'
import { stepStatusText } from '../src/utils/workbenchDisplay.js'

const item = (id, score_status, suggested_score, extras = {}) => ({
  score_item_id: id, min_score: 3, max_score: 5, allowed_scores: [3, 5],
  ai_score_result: { score_status, suggested_score, ...extras }
})
const [section] = buildAspectSections({
  scoreTree: [{ tender_file_id: 1, children: [
    item(1, 'no_evidence_zero', '0', { score_reason: '未检出有效证明材料' }),
    item(2, 'success', '4.50'),
    item(3, 'need_review', null),
    item(4, 'success_no_evidence', null),
    { ...item(5, 'success', 0), min_score: 0, allowed_scores: [0, 5] },
    item(6, 'no_evidence_zero', 0, { review_status: 'adjusted', final_score: 3 })
  ] }]
})
const rows = section.rows
assert.deepEqual(filterScoreRows(rows, { filter: 'no_evidence_zero' }).map(r => r.scoreItemId), [1, 6])
assert.deepEqual(filterScoreRows(rows, { filter: 'ai_pending' }).map(r => r.scoreItemId), [3, 4])
assert.equal(computeAspectScoreStatCounts(rows).noEvidenceCount, 2)
assert.equal(computeAspectScoreStatCounts([rows[4]]).noEvidenceCount, 0)
assert.equal(rows[0].scoreReason, '未检出有效证明材料')
assert.equal(rows[0].needReview, true)
assert.equal(formatScoreDisplay(rows[0].suggestedScore), '0')
assert.match(scoreReviewNote(rows[0]), /按 0 分计/)
assert.equal(formatScoreDisplay(rows[1].suggestedScore), '4.5')
assert.match(scoreReviewNote(rows[1]), /人工评分仍需符合招标档位/)
assert.match(scoreReviewNote(rows[2]), /待补评/)
assert.equal(formatScoreDisplay(rows[2].suggestedScore), '—')
assert.match(scoreReviewNote(rows[3]), /未计分/)
assert.equal(scoreReviewNote(rows[4]), '')

const scores = { total: 27, completed: 27, success_count: 26, no_evidence_count: 24, pending_count: 1 }
assert.equal(summarizeScoring(scores).modelCount, 2)
assert.equal(summarizeScoring(scores).incomplete, true)
assert.equal(stepStatusText({ key: 'ai_score', status: 'success', result: { ai_score_progress: scores } }), '有待补评项')
assert.equal(summarizeScoring({ success_count: 2, failed_count: 25 }).modelCount, null)

const suggestions = {
  total: 27, success_count: 26, failed_count: 1, fallback_count: 1, covered_count: 27,
  status: 'completed_with_failures'
}
const step = { key: 'improvement_suggestions', status: 'success',
  result: { improvement_progress: suggestions, partial_failure: true } }
const progress = normalizeImprovementProgress(extractImprovementProgress(null, step), step)
assert.equal(progress.processed, 27)
assert.equal(progress.covered_count, 27)
assert.equal(progress.fallback_count, 1)
assert.equal(stepStatusText(step), '模型可重试')
const retry = { ...suggestions, success_count: 27, failed_count: 0, fallback_count: 0, status: 'completed' }
const afterRetry = mergeExecutionProgressViews({ steps: [step] }, { improvement_progress: retry })
assert.equal(stepStatusText(afterRetry.steps[0]), '成功')
assert.equal(stepStatusText({ ...step, result: { improvement_progress: { status: 'incomplete' } } }), '部分未生成')
console.log('PASS evidence-zero vs model-zero, review, grading, suggestion coverage and model retry')
