import { onUnmounted } from 'vue'

// Schedule the next request after the previous one settles, even on a slow network.
export function useWorkbenchPolling(callback, delay) {
  let enabled = false
  let disposed = false
  let timer
  let busy = false

  function schedule() {
    if (disposed || !enabled || timer || busy || document.hidden) return
    timer = window.setTimeout(async () => {
      timer = null
      busy = true
      try {
        await callback()
      } finally {
        busy = false
        schedule()
      }
    }, delay)
  }

  function pause() {
    window.clearTimeout(timer)
    timer = null
  }

  function onVisibility() {
    if (document.hidden) pause()
    else schedule()
  }

  document.addEventListener('visibilitychange', onVisibility)
  onUnmounted(() => {
    disposed = true
    pause()
    document.removeEventListener('visibilitychange', onVisibility)
  })

  return {
    start() {
      enabled = true
      schedule()
    },
    stop() {
      enabled = false
      pause()
    }
  }
}
