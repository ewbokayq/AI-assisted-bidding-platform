/**
 * Unified evaluation progress helpers.
 *
 * History-selected and history-deselected views must resolve AI score /
 * improvement progress with the same rules so the same history_run_id never
 * flips between a real final count and a fake 0%.
 */

export function isMeaningfulProgress(progress) {
  if (!progress || typeof progress !== 'object') return false
  const keys = ['total', 'completed', 'processed', 'success_count', 'failed_count', 'percent']
  for (const key of keys) {
    if (progress[key] == null) continue
    const n = Number(progress[key])
    if (Number.isFinite(n) && n > 0) return true
  }
  const status = String(progress.status || '')
  // Explicit completed with total 0 is a known empty run, not "missing data".
  if (status.startsWith('completed') && Number(progress.total) === 0) return true
  return false
}

export function pickBetterProgress(primary, fallback) {
  if (isMeaningfulProgress(primary)) return primary
  if (isMeaningfulProgress(fallback)) return fallback
  return null
}

export function extractAiScoreProgress(task, step = null) {
  return pickBetterProgress(
    step?.result?.ai_score_progress,
    pickBetterProgress(task?.ai_score_progress, task?.context?.ai_score_progress)
  )
}

// Never infer a model score from a processed row. Older runs did not distinguish rule-based zeroes.
export function summarizeScoring(progress) {
  if (!progress) return null
  const zeroCount = progress.no_evidence_count
  const scored = progress.success_count
  const pending = Number(progress.pending_count || 0)
  const failed = Number(progress.failed_count || 0)
  return {
    ...progress,
    modelCount: scored == null || zeroCount == null ? null : Math.max(0, Number(scored) - Number(zeroCount)),
    pending,
    failed,
    incomplete: pending > 0 || failed > 0
  }
}

export function extractImprovementProgress(task, step = null) {
  const nested = pickBetterProgress(
    step?.result?.improvement_progress,
    pickBetterProgress(task?.improvement_progress, task?.context?.improvement_progress)
  )
  if (nested) return nested
  // Flat counters on a finished step (legacy snapshots).
  if (
    step?.key === 'improvement_suggestions' &&
    step?.status === 'success' &&
    Number(step?.result?.total || 0) > 0
  ) {
    const total = Number(step.result.total || 0)
    const success = Number(step.result.success_count || 0)
    const failed = Number(step.result.failed_count || 0)
    const processed = success + failed
    return {
      status: failed > 0 ? 'completed_with_failures' : 'completed',
      total,
      success_count: success,
      failed_count: failed,
      covered_count: step.result.covered_count,
      fallback_count: step.result.fallback_count,
      processed,
      completed: processed,
      percent: total ? Math.min(100, Math.round((processed / total) * 100)) : 0,
      remaining: Math.max(total - processed, 0),
      current_llm: step.result.llm_model || null,
      failed_items: step.result.failed_items || [],
      status_by_score_item_id: step.result.status_by_score_item_id || {}
    }
  }
  return null
}

export function normalizeImprovementProgress(raw, row = null) {
  if (!raw || typeof raw !== 'object') return null
  if (!isMeaningfulProgress(raw) && row?.status !== 'running') {
    // Missing / empty completed progress must NOT render as a fake 0% bar.
    return null
  }
  const total = Number(raw.total ?? row?.result?.total ?? 0)
  const success = Number(raw.success_count ?? row?.result?.success_count ?? 0)
  const failed = Number(raw.failed_count ?? row?.result?.failed_count ?? 0)
  const processed = Number(
    raw.processed ?? raw.completed ?? (success + failed > 0 ? success + failed : 0)
  )
  let percent = Number(raw.percent)
  if (!Number.isFinite(percent)) percent = 0
  const stepDone =
    row?.status === 'success' ||
    ['completed', 'completed_with_failures', 'failed'].includes(String(raw.status || ''))
  if (stepDone && total > 0 && processed >= total) {
    percent = 100
  } else if (stepDone && total > 0 && processed > 0 && percent <= 0) {
    percent = Math.min(100, Math.round((processed / total) * 100))
  }
  const remaining =
    raw.remaining != null ? Number(raw.remaining) : Math.max(total - processed, 0)
  return {
    ...raw,
    total,
    success_count: success,
    failed_count: failed,
    processed,
    completed: processed,
    percent,
    remaining,
    current_llm: raw.current_llm || row?.result?.llm_model || null
  }
}

/**
 * Merge two task-like payloads for the same execution.
 * Prefer meaningful live counters while running; never let empty live wipe a
 * good history / cached final progress.
 */
export function mergeExecutionProgressViews(baseView, overlayView, { preferOverlayWhenRunning = true } = {}) {
  if (!baseView) return overlayView || null
  if (!overlayView) return baseView

  const baseAi = extractAiScoreProgress(baseView)
  const overlayAi = extractAiScoreProgress(overlayView)
  const baseImp = extractImprovementProgress(baseView)
  const overlayImp = extractImprovementProgress(overlayView)

  const overlayRunning = ['running', 'awaiting_confirmation', 'queued'].includes(
    String(overlayView.raw_status || overlayView.status || '')
  )

  let ai = pickBetterProgress(baseAi, overlayAi)
  let imp = pickBetterProgress(baseImp, overlayImp)
  if (preferOverlayWhenRunning && overlayRunning) {
    if (isMeaningfulProgress(overlayAi)) ai = overlayAi
    if (isMeaningfulProgress(overlayImp)) imp = overlayImp
  } else {
    // Completed / idle: prefer whichever has real totals; overlay only if meaningful.
    ai = pickBetterProgress(overlayAi, baseAi)
    imp = pickBetterProgress(overlayImp, baseImp)
  }

  const steps = (baseView.steps || overlayView.steps || []).map((step) => {
    const overlayStep = (overlayView.steps || []).find((s) => s.key === step.key) || null
    if (step?.key === 'ai_score' && ai) {
      return {
        ...step,
        status: overlayStep?.status || step.status,
        message: overlayStep?.message || step.message,
        result: {
          ...(step.result || {}),
          ...(overlayStep?.result || {}),
          ai_score_progress: ai,
          llm_model: ai.current_llm || overlayStep?.result?.llm_model || step.result?.llm_model
        }
      }
    }
    if (step?.key === 'improvement_suggestions' && imp) {
      return {
        ...step,
        status: overlayStep?.status || step.status,
        message: overlayStep?.message || step.message,
        result: {
          ...(step.result || {}),
          ...(overlayStep?.result || {}),
          improvement_progress: imp,
          total: imp.total ?? overlayStep?.result?.total ?? step.result?.total,
          success_count:
            imp.success_count ?? overlayStep?.result?.success_count ?? step.result?.success_count,
          failed_count:
            imp.failed_count ?? overlayStep?.result?.failed_count ?? step.result?.failed_count,
          failed_items: imp.failed_items || overlayStep?.result?.failed_items || step.result?.failed_items || [],
          status_by_score_item_id:
            imp.status_by_score_item_id ||
            overlayStep?.result?.status_by_score_item_id ||
            step.result?.status_by_score_item_id ||
            {},
          llm_model: imp.current_llm || overlayStep?.result?.llm_model || step.result?.llm_model,
          partial_failure: imp.failed_count != null
            ? Number(imp.failed_count) > 0
            : Boolean(imp.partial_failure ?? step.result?.partial_failure)
        }
      }
    }
    return overlayStep ? { ...step, ...overlayStep, result: { ...(step.result || {}), ...(overlayStep.result || {}) } } : step
  })

  return {
    ...baseView,
    ...overlayView,
    steps,
    history_run_id: baseView.history_run_id || overlayView.history_run_id,
    run_instance_id: baseView.run_instance_id || overlayView.run_instance_id,
    progress_percent: overlayView.progress_percent ?? baseView.progress_percent,
    ai_score_progress: ai,
    improvement_progress: imp,
    context: {
      ...(baseView.context || {}),
      ...(overlayView.context || {}),
      ...(ai ? { ai_score_progress: ai } : {}),
      ...(imp ? { improvement_progress: imp } : {})
    }
  }
}

export function snapshotExecutionProgress(task) {
  if (!task) return null
  const historyRunId = Number(task.history_run_id || task.context?.history_run_id || 0) || null
  const runInstanceId = task.run_instance_id || task.context?.run_instance_id || null
  return {
    history_run_id: historyRunId,
    run_instance_id: runInstanceId,
    selection_hash: task.selection_hash || null,
    status: task.raw_status || task.status || null,
    ai_score_progress: extractAiScoreProgress(task),
    improvement_progress: extractImprovementProgress(task),
    steps: task.steps || [],
    context: {
      history_run_id: historyRunId,
      run_instance_id: runInstanceId,
      ai_score_progress: extractAiScoreProgress(task),
      improvement_progress: extractImprovementProgress(task)
    }
  }
}
