/** Exercise the real workbench and request bodies offline. Run from frontend/. */
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { createSSRApp, h, reactive } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ElMessageBox, ElMessage } from 'element-plus'

const server = await createServer({ server: { middlewareMode: true, ws: false, hmr: false, watch: null } })
try {
  const { useProjectWorkbench } = await server.ssrLoadModule('/src/composables/useProjectWorkbench.js')
  const { default: request } = await server.ssrLoadModule('/src/api/request.js')
  globalThis.document = { hidden: true, addEventListener() {}, removeEventListener() {} }
  globalThis.window = { setTimeout, clearTimeout, crypto: globalThis.crypto }
  let wb
  const app = createSSRApp({
    setup() {
      wb = reactive(useProjectWorkbench(1, { initialTab: 'evaluation' }))
      return () => h('div')
    }
  })
  app.use(createRouter({ history: createMemoryHistory(), routes: [] }))
  await renderToString(app)
  wb.files = [{ id: 1, file_type: 'tender' }, { id: 2, file_type: 'bid' }]
  wb.selectedTenderFileIds = [1]
  wb.selectedBidFileIds = [2]
  wb.evaluationModelSelection = { selected: { llm: 'qwen3.5-27b' } }
  const history = {
    task_id: 8, tender_file_ids: [1], bid_file_ids: [2],
    status: 'completed', history_run_id: 5, progress_percent: 100
  }
  let latest = history
  const submissions = []
  const lookups = []
  const events = []
  const flush = () => new Promise(resolve => setImmediate(resolve))
  let fault = null
  let staleTask = null
  let releasePost
  let confirm = false
  let ready = true
  let uploads = 0
  ElMessageBox.confirm = () => {
    events.push('confirm')
    return confirm ? Promise.resolve() : Promise.reject('cancel')
  }
  ElMessageBox.alert = async () => {}
  ElMessage.success = ElMessage.warning = ElMessage.error = ElMessage.info = () => {}
  request.defaults.adapter = async config => {
    const path = config.url.split('/').at(-1)
    events.push(path)
    let data
    if (path === 'upload') {
      uploads++
      data = {}
    } else if (config.url === '/api/files/project/1') {
      data = [{ id: 1, file_type: 'tender' }, { id: 2, file_type: 'bid' }]
    } else if (config.url === '/api/evaluation/project/1') {
      if (config.params?.client_request_id) lookups.push(config.params.client_request_id)
      data = staleTask || latest
    } else if (path === 'history-match') data = { matched: true }
    else if (path === 'preflight') {
      assert.equal(config.params.llm_model_id, 'qwen3.5-27b')
      data = { ready }
    }
    else if (path === 'run') {
      const body = JSON.parse(config.data)
      submissions.push(body)
      if (fault === 'reject') {
        throw Object.assign(new Error('文件不可用'), {
          config, response: { status: 400, data: { message: '文件不可用' } }
        })
      }
      if (fault === 'unreachable') throw Object.assign(new Error('Network Error'), { config })
      if (fault === 'hold') await new Promise(resolve => { releasePost = resolve })
      latest = {
        ...history, status: 'running', queue_status: 'queued', is_active: true,
        history_run_id: 5 + submissions.length, progress_percent: 0,
        context: { client_request_id: body.client_request_id }
      }
      if (fault === 'lost') {
        throw Object.assign(new Error('timeout'), { config, code: 'ECONNABORTED' })
      }
      data = fault === 'missing-receipt' ? {} : latest
    } else if (path === 'history') data = { items: [latest] }
    else if (path === String(latest.history_run_id)) data = latest
    else throw Error('Unexpected API ' + config.url)
    return { data: { code: 200, data }, config, status: 200 }
  }

  // The evaluation tab must never submit files, even when a file is queued on the files tab.
  wb.uploadQueues.tender = [{ uid: 1, name: '评分规则.docx', raw: new Blob(['test']) }]
  await wb.submitUpload()
  assert.equal(uploads, 0)
  assert.equal(wb.uploadQueues.tender.length, 1)

  // Refreshing a single-file project should respect an explicit deselection.
  wb.evaluationTask = history
  wb.toggleTenderFile(1)
  wb.toggleBidFile(2)
  await wb.loadEvaluationStatus({ force: true })
  assert.deepEqual(wb.selectedTenderFileIds, [])
  assert.deepEqual(wb.selectedBidFileIds, [])
  assert.equal(wb.canStartOneClickEvaluation, false)
  wb.toggleTenderFile(1)
  wb.toggleBidFile(2)
  ready = false
  await wb.loadEvaluationStatus({ force: true })
  assert.equal(events.includes('preflight'), false)
  await wb.fetchEvaluationPreflight()
  assert.ok(wb.evaluationPreflightError)
  ready = true
  await wb.fetchEvaluationPreflight()
  assert.equal(wb.evaluationPreflightError, '')
  assert.equal(wb.canStartOneClickEvaluation, true)
  console.log('PASS file upload guard, deselection, refresh and preflight recovery')

  function viewCompletedRun() {
    latest = { ...latest, status: 'completed', queue_status: 'completed', is_active: false, progress_percent: 100 }
    wb.evaluationTask = latest
    wb.historyTaskView = wb.evaluationTask
    wb.selectedHistoryRunId = latest.history_run_id
    wb.reviewWorkbench = { status: 'completed' }
    events.length = 0
  }
  // The dialog must appear in the click handler itself, without an API round trip.
  viewCompletedRun()
  const cancelled = wb.handleStartEvaluation(false)
  assert.deepEqual(events, ['confirm'])
  await cancelled
  assert.equal(submissions.length, 0)
  assert.equal(wb.selectedHistoryRunId, 5)

  // A changed model can hide the live completed task; cached file history still requires consent.
  wb.evaluationTask = { status: 'not_started' }
  wb.historyTaskView = null
  wb.selectedHistoryRunId = null
  wb.evaluationHistoryItems = [history]
  wb.evaluationHistoryGroups = [{ tender_file_ids: [1], bid_file_ids: [2], runs: [history] }]
  wb.evaluationHistoryMatch = { matched: true, items: [history] }
  events.length = 0
  await wb.handleStartEvaluation(false)
  assert.deepEqual(events, ['confirm'])

  // A new combination needs neither a dialog nor a separate preflight.
  wb.evaluationHistoryItems = []
  wb.evaluationHistoryGroups = []
  wb.evaluationHistoryMatch = { matched: false }
  events.length = 0
  confirm = true
  fault = 'hold'
  const firstRun = wb.handleStartEvaluation(false)
  await flush()
  assert.equal(events[0], 'run')
  assert.equal(wb.launchPhase, 'submitting')
  await wb.handleStartEvaluation(true)
  assert.equal(submissions.length, 1)
  releasePost()
  await firstRun
  await flush()
  fault = null
  assert.equal(wb.isEvaluationQueued, true)
  latest = { ...latest, queue_status: 'running', current_step: 'parse_files' }
  await wb.loadEvaluationStatus({ force: true, skipFilesRefresh: true })
  assert.equal(wb.isEvaluationQueued, false)
  assert.equal(wb.isLiveEvaluationRunning, true)

  for (const force of [false, true]) {
    viewCompletedRun()
    const before = submissions.length
    const starting = wb.handleStartEvaluation(force)
    assert.deepEqual(events, ['confirm'])
    await wb.handleStartEvaluation(force)
    await starting
    await flush()
    assert.deepEqual(events.slice(0, 2), ['confirm', 'run'])
    assert.equal(submissions.length, before + 1)
    assert.equal(submissions.at(-1).rerun_all, force)
    assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
    assert.equal(wb.displayedEvaluationTask.progress_percent, 0)
    assert.equal(wb.reviewWorkbench, null)
    assert.equal(wb.canRerunAllEvaluation, false)
    assert.equal(wb.canStartOneClickEvaluation, false)
    assert.equal(wb.evaluationStarting, false)
  }
  console.log('PASS immediate confirmation, first run, queue, double click and both rerun modes')

  // A definite refusal unlocks another attempt. A lost response requires a matching request ID.
  viewCompletedRun()
  const oldId = latest.history_run_id
  const before = submissions.length
  fault = 'reject'
  await wb.handleStartEvaluation(false)
  await flush()
  assert.equal(wb.evaluationStarting, false)
  assert.equal(wb.launchPhase, '')
  assert.equal(wb.selectedHistoryRunId, oldId)
  assert.equal(wb.canStartOneClickEvaluation, true)
  assert.equal(submissions.length, before + 1)

  fault = 'lost'
  await wb.handleStartEvaluation(false)
  await flush()
  assert.equal(wb.launchPhase, '')
  assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
  assert.equal(wb.displayedEvaluationTask.progress_percent, 0)
  assert.equal(submissions.length, before + 2)

  viewCompletedRun()
  staleTask = { ...latest, status: 'running', queue_status: 'queued', history_run_id: 999 }
  await wb.handleStartEvaluation(false)
  await flush()
  assert.equal(wb.launchPhase, 'uncertain')
  assert.notEqual(wb.selectedHistoryRunId, 999)
  await wb.handleStartEvaluation(false)
  assert.equal(submissions.length, before + 3)
  staleTask = null
  await wb.checkSubmittedEvaluation()
  await flush()
  assert.equal(wb.launchPhase, '')
  assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
  assert.equal(wb.displayedEvaluationTask.progress_percent, 0)
  assert.equal(wb.reviewWorkbench, null)
  assert.equal(submissions.length, before + 3)
  const ids = submissions.map(body => body.client_request_id)
  assert.equal(new Set(ids).size, ids.length)
  assert.deepEqual(lookups, [ids.at(-2), ids.at(-1), ids.at(-1)])
  for (const id of ids) assert.match(id, /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i)
  console.log('PASS retry after rejection, reconcile lost response by request ID without reposting')

  // Two successful lookups returning only the old run permit a deliberate, idempotent retry.
  viewCompletedRun()
  fault = 'unreachable'
  await wb.handleStartEvaluation(false)
  await wb.checkSubmittedEvaluation()
  assert.equal(wb.launchPhase, '')
  assert.equal(wb.canStartOneClickEvaluation, true)
  assert.equal(submissions.length, ids.length + 1)
  fault = null
  await wb.handleStartEvaluation(false)
  await flush()
  assert.equal(submissions.length, ids.length + 2)
  assert.equal(submissions.at(-1).client_request_id, submissions.at(-2).client_request_id)
  assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
  console.log('PASS reuse the request ID on an explicit retry after no matching run was found')

  viewCompletedRun()
  fault = 'missing-receipt'
  await wb.handleStartEvaluation(false)
  assert.equal(lookups.at(-1), submissions.at(-1).client_request_id)
  assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
  assert.equal(wb.launchPhase, '')
  console.log('PASS incomplete acknowledgement resolved via the submitted request ID')
} finally {
  await server.close()
}
