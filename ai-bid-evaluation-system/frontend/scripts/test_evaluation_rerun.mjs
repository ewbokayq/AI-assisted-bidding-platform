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
  globalThis.window = { clearTimeout }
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
  let confirm = false
  let ready = true
  ElMessageBox.confirm = () => confirm ? Promise.resolve() : Promise.reject('cancel')
  ElMessage.success = ElMessage.warning = () => {}
  request.defaults.adapter = async config => {
    const path = config.url.split('/').at(-1)
    let data
    if (path === 'history-match') data = { matched: true }
    else if (path === 'preflight') {
      assert.equal(config.params.llm_model_id, 'qwen3.5-27b')
      data = { ready }
    }
    else if (path === 'run') {
      submissions.push(JSON.parse(config.data))
      latest = { ...history, status: 'running', is_active: true, history_run_id: 5 + submissions.length, progress_percent: 0 }
      data = latest
    } else if (path === 'history') data = { items: [latest] }
    else if (path === String(latest.history_run_id)) data = latest
    else throw Error('Unexpected API ' + config.url)
    return { data: { code: 200, data }, config, status: 200 }
  }

  function viewCompletedRun() {
    wb.evaluationTask = { ...latest, status: 'completed', progress_percent: 100 }
    wb.historyTaskView = wb.evaluationTask
    wb.selectedHistoryRunId = latest.history_run_id
    wb.reviewWorkbench = { status: 'completed' }
  }
  viewCompletedRun()
  await wb.handleStartEvaluation(false)
  assert.equal(submissions.length, 0)
  assert.equal(wb.selectedHistoryRunId, 5)
  confirm = true
  ready = false
  await wb.handleStartEvaluation(true)
  assert.equal(submissions.length, 0)
  assert.equal(wb.evaluationStarting, false)
  ready = true
  for (const force of [false, true]) {
    viewCompletedRun()
    const starting = wb.handleStartEvaluation(force)
    await wb.handleStartEvaluation(force)
    await starting
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(submissions.length, force ? 2 : 1)
    assert.equal(submissions.at(-1).rerun_all, force)
    assert.equal(wb.selectedHistoryRunId, latest.history_run_id)
    assert.equal(wb.displayedEvaluationTask.progress_percent, 0)
    assert.equal(wb.reviewWorkbench, null)
    assert.equal(wb.canRerunAllEvaluation, false)
    assert.equal(wb.canStartOneClickEvaluation, false)
    assert.equal(wb.evaluationStarting, false)
  }
  console.log('PASS cancel, preflight failure, duplicate click, one-click and forced reruns')
} finally {
  await server.close()
}
