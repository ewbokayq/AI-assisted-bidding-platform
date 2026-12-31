import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getEvaluationTask, runEvaluation } from '../api/evaluation'

function requestId() {
  if (globalThis.crypto.randomUUID) return globalThis.crypto.randomUUID()
  // HTTP on the office LAN does not expose randomUUID.
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return [...bytes].map((n, i) =>
    ([4, 6, 8, 10].includes(i) ? '-' : '') + n.toString(16).padStart(2, '0')
  ).join('')
}

// A lost acknowledgement is not a rejection. Reconcile the exact request,
// never the previous run that happens to have the same task ID and files.
export function useEvaluationLaunch(projectId, onAccepted) {
  const launchPhase = ref('')
  let pending
  let slowTimer
  let retryTimer
  let disposed = false

  async function lookup(attempt) {
    const { tenderFileIds, bidFileIds, clientRequestId } = attempt
    const result = await getEvaluationTask(projectId, { tenderFileIds, bidFileIds }, {
      clientRequestId, silent: true, timeout: 4000
    })
    const task = result.data
    if (!task?.status) throw new Error('未收到评标任务状态')
    return task.context?.client_request_id === clientRequestId ? { data: task } : null
  }

  function accept(attempt, result) {
    if (disposed || pending !== attempt) return
    pending = null
    launchPhase.value = ''
    onAccepted(result, attempt)
  }

  async function reconcile(secondCheck = false) {
    const attempt = pending
    if (!attempt || disposed) return
    clearTimeout(retryTimer)
    launchPhase.value = 'recovering'
    try {
      const result = await lookup(attempt)
      if (disposed || pending !== attempt) return
      if (result) return accept(attempt, result)
      if (secondCheck) {
        // Keep the same token for a deliberate retry of this submission.
        launchPhase.value = ''
        ElMessage.warning('尚未查到本次任务，可再次提交。系统会核对请求编号，避免重复执行。')
        return
      }
    } catch {
      // An unreachable server cannot tell us whether the original POST arrived.
    }
    if (disposed || pending !== attempt) return
    launchPhase.value = 'uncertain'
    if (!secondCheck) retryTimer = setTimeout(() => reconcile(true), 2500)
  }

  async function submitEvaluation(config) {
    const key = JSON.stringify(config)
    const attempt = { ...config, key, clientRequestId: pending?.key === key ? pending.clientRequestId : requestId() }
    pending = attempt
    launchPhase.value = 'submitting'
    let result
    try {
      // A status response can confirm acceptance even while the POST is stalled at a proxy.
      result = await Promise.race([
        runEvaluation(projectId, attempt),
        new Promise(resolve => {
          slowTimer = setTimeout(async () => {
            launchPhase.value = 'slow'
            const found = await lookup(attempt).catch(() => null)
            if (found) resolve(found)
          }, 2000)
        })
      ])
      const receipt = result?.data
      const token = receipt?.context?.client_request_id
      if (!(receipt?.history_run_id || receipt?.context?.history_run_id) ||
          (token && token !== attempt.clientRequestId)) {
        // A proxy error page or stale response must not replace the user's last result.
        return reconcile()
      }
    } catch (error) {
      if (disposed) return
      const status = error.response?.status
      if (status >= 400 && status < 500 && status !== 408) {
        pending = null
        launchPhase.value = ''
        throw error
      }
      return reconcile()
    } finally {
      clearTimeout(slowTimer)
    }
    accept(attempt, result)
  }

  const checkSubmittedEvaluation = () => launchPhase.value === 'uncertain' && reconcile(true)
  onMounted(() => window.addEventListener('online', checkSubmittedEvaluation))
  onUnmounted(() => {
    disposed = true
    window.removeEventListener('online', checkSubmittedEvaluation)
    clearTimeout(slowTimer)
    clearTimeout(retryTimer)
  })

  return { launchPhase, submitEvaluation, checkSubmittedEvaluation }
}
