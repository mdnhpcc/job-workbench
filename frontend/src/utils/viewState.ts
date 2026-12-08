export function readSessionState<T>(key: string, fallback: T): T {
  if (typeof window === 'undefined') return fallback
  try {
    const storage = window.sessionStorage
    if (!storage || typeof storage.getItem !== 'function') return fallback
    const raw = storage.getItem(key)
    if (raw === null || raw === '') return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

export function writeSessionState<T>(key: string, value: T): void {
  if (typeof window === 'undefined') return
  try {
    const storage = window.sessionStorage
    if (!storage || typeof storage.setItem !== 'function') return
    storage.setItem(key, JSON.stringify(value))
  } catch {
    /* ignore storage quota or disabled storage errors */
  }
}
