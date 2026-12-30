/** Project workbench tab + top-nav helpers. URL query `tab` is the source of truth. */

export const WORKBENCH_TABS = Object.freeze(['info', 'evaluation', 'results', 'compare', 'comparison-results', 'report'])
export const DEFAULT_WORKBENCH_TAB = 'info'
export const REMOVED_WORKBENCH_TABS = Object.freeze(['tools', 'auxiliary', 'assist', 'function'])

export const LAST_PROJECT_STORAGE_KEY = 'ai-bid-eval:last-project-id'
export const HISTORY_RUN_QUERY_KEY = 'historyRunId'

export function normalizeWorkbenchTab(tab) {
  const value = String(tab || '').trim()
  if (!value || REMOVED_WORKBENCH_TABS.includes(value) || !WORKBENCH_TABS.includes(value)) {
    return DEFAULT_WORKBENCH_TAB
  }
  return value
}

export function buildProjectWorkbenchLocation(projectId, tab = DEFAULT_WORKBENCH_TAB, historyRunId = null) {
  const id = String(projectId || '').trim()
  const query = { tab: normalizeWorkbenchTab(tab) }
  const runId = Number(historyRunId || 0)
  if (runId > 0) query[HISTORY_RUN_QUERY_KEY] = String(runId)
  return {
    name: 'project-detail',
    params: { id },
    query
  }
}

// First visit starts with file preparation. Returning users go straight to their workflow.
export function newProjectLocation(id, type) {
  return buildProjectWorkbenchLocation(id, type === 'comparison' ? 'compare' : 'info')
}

export function projectLocation(project) {
  const tab = project.legacy_comparison ? 'comparison-results'
    : project.project_type === 'comparison' ? 'compare' : 'evaluation'
  return buildProjectWorkbenchLocation(project.id, tab)
}

// A bookmark can request a view, but only the server's project type can enable it.
export function projectTab(project, requested) {
  if (project.project_type === 'comparison') {
    return requested === 'comparison-results' ? requested : 'compare'
  }
  if (requested === 'compare' || requested === 'comparison-results') {
    return project.has_comparison_history ? 'comparison-results' : 'evaluation'
  }
  return normalizeWorkbenchTab(requested)
}

export function readHistoryRunIdFromQuery(query) {
  const raw = query?.[HISTORY_RUN_QUERY_KEY] ?? query?.history_run_id
  const value = Number(raw || 0)
  return value > 0 ? value : null
}

export function rememberLastProjectId(projectId) {
  const id = String(projectId || '').trim()
  if (!id) return
  try {
    sessionStorage.setItem(LAST_PROJECT_STORAGE_KEY, id)
  } catch {
    /* ignore quota / private mode */
  }
}

export function readLastProjectId() {
  try {
    return String(sessionStorage.getItem(LAST_PROJECT_STORAGE_KEY) || '').trim() || null
  } catch {
    return null
  }
}

export function clearLastProjectId() {
  try {
    sessionStorage.removeItem(LAST_PROJECT_STORAGE_KEY)
  } catch {
    /* ignore */
  }
}

/**
 * Resolve top-nav highlight key from the current route.
 * @returns {'home'|'project-management'|'project-workbench'}
 */
export function resolveNavActiveKey(route) {
  const name = route?.name
  if (name === 'home') return 'home'
  if (name === 'projects') return 'project-management'
  if (name === 'file-preview') return 'standalone-preview'
  if (name === 'project-detail' || name === 'file-upload') {
    return 'project-workbench'
  }
  const path = String(route?.path || '')
  if (path === '/' || path === '') return 'home'
  if (path === '/projects') return 'project-management'
  if (path.startsWith('/projects/')) return 'project-workbench'
  return 'home'
}
