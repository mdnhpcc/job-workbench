const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000'

let sessionToken = ''

export interface LocationLike {
  protocol?: string
  hostname?: string
  port?: string
  origin?: string
}

export function resolveApiBaseUrl(loc?: LocationLike | null): string {
  const current = loc === undefined ? (typeof window !== 'undefined' ? window.location : null) : loc
  if (!current) return DEFAULT_API_BASE_URL
  const protocol = current.protocol ?? ''
  const hostname = current.hostname ?? ''
  const port = current.port ?? ''
  if (
    protocol === 'http:' &&
    (hostname === '127.0.0.1' || hostname === 'localhost') &&
    /^\d+$/.test(port) &&
    port !== '5173'
  ) {
    return `http://127.0.0.1:${port}`
  }
  return DEFAULT_API_BASE_URL
}

export interface ValidationIssue { path: (string | number)[]; location: string; message: string }

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public issues: ValidationIssue[] = []) { super(message) }
}

export function resetSessionToken(): void {
  sessionToken = ''
}

async function token(): Promise<string> {
  if (sessionToken) return sessionToken
  const response = await fetch(`${resolveApiBaseUrl()}/api/session`, { headers: { Accept: 'application/json' } })
  if (!response.ok) throw new ApiError('REQUEST_FORBIDDEN', '无法建立本地会话。', response.status)
  sessionToken = String((await response.json()).session_token)
  return sessionToken
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = String(init.method ?? 'GET').toUpperCase()
  const baseUrl = resolveApiBaseUrl()
  for (let attempt = 0; attempt < 2; attempt++) {
    const headers = new Headers(init.headers)
    headers.set('Accept', 'application/json')
    if (method !== 'GET') {
      headers.set('Content-Type', 'application/json')
      headers.set('X-Session-Token', await token())
    }
    const response = await fetch(`${baseUrl}${path}`, { ...init, headers })
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) {
      const detail = payload?.error ?? {}
      const code = String(detail.code ?? 'STORAGE_FAILED')
      if (attempt === 0 && method !== 'GET' && response.status === 403 && code === 'REQUEST_FORBIDDEN') {
        resetSessionToken()
        continue
      }
      const issues: ValidationIssue[] = Array.isArray(detail.issues) ? detail.issues.filter((item: unknown): item is ValidationIssue => {
        if (!item || typeof item !== 'object') return false
        const value = item as ValidationIssue
        return Array.isArray(value.path) && value.path.every(part => typeof part === 'string' || typeof part === 'number') && typeof value.location === 'string' && typeof value.message === 'string'
      }).map((item: ValidationIssue) => ({ path: item.path, location: item.location, message: item.message })) : []
      throw new ApiError(code, String(detail.message ?? '本地请求失败。'), response.status, issues)
    }
    return payload as T
  }
  throw new ApiError('REQUEST_FORBIDDEN', '会话令牌无效，请刷新页面。', 403)
}
