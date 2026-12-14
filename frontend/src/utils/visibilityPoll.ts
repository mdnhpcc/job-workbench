import { onBeforeUnmount, onMounted } from 'vue'

export interface VisibilityPollHandle {
  stop: () => void
  trigger: () => void
}

export function useVisibilityPoll(
  callback: () => Promise<void> | void,
  intervalMs = 30_000,
): VisibilityPollHandle {
  let timer: ReturnType<typeof setInterval> | undefined
  let active = false
  let running = false

  const isVisible = () =>
    typeof document === 'undefined' ||
    typeof document.visibilityState !== 'string' ||
    document.visibilityState === 'visible'

  const trigger = () => {
    if (!active || running || !isVisible()) return
    running = true
    void Promise.resolve()
      .then(callback)
      .catch(() => undefined)
      .finally(() => {
        running = false
      })
  }

  const handleVisibilityChange = () => {
    if (isVisible()) trigger()
  }

  const start = () => {
    if (active || typeof setInterval !== 'function') return
    active = true
    timer = setInterval(trigger, intervalMs)
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }
  }

  const stop = () => {
    active = false
    if (timer !== undefined) {
      clearInterval(timer)
      timer = undefined
    }
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  }

  onMounted(start)
  onBeforeUnmount(stop)

  return { stop, trigger }
}
