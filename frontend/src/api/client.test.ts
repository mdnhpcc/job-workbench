import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, resetSessionToken, resolveApiBaseUrl } from './client'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('safe fact validation details', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    resetSessionToken()
  })

  it('carries the optional safe issues without raw validation objects', async () => {
    const issues = [{ path: ['payload', 'projects', 0, 'name'], location: '事实资料 / 项目经历 / 第1项 / 项目名称', message: '此字段不能为空。' }]
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 422, json: async () => ({ error: { code: 'VALIDATION_ERROR', message: '事实资料未保存', issues: [...issues, { input: 'PRIVATE' }, null] } }) })))
    try {
      await api('/api/candidate/facts')
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError)
      expect((error as ApiError).issues).toEqual(issues)
      expect((error as ApiError).status).toBe(422)
      return
    }
    throw new Error('expected rejection')
  })

  it('keeps existing API errors compatible without details', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 409, json: async () => ({ error: { code: 'VERSION_CONFLICT', message: '当前资料已被更新' } }) })))
    await expect(api('/api/candidate/current')).rejects.toMatchObject({ code: 'VERSION_CONFLICT', message: '当前资料已被更新', issues: [], status: 409 })
  })
})

describe('api() 403 REQUEST_FORBIDDEN single-retry session token refresh', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    resetSessionToken()
  })

  it('refreshes session token once and transparently retries a non-GET 403 REQUEST_FORBIDDEN', async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ session_token: 'stale-token' }))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'REQUEST_FORBIDDEN', message: '会话令牌无效' } }, 403))
      .mockResolvedValueOnce(jsonResponse({ session_token: 'fresh-token' }))
      .mockResolvedValueOnce(jsonResponse({ ok: true, status: 'new' }, 200))
    vi.stubGlobal('fetch', fetchMock)

    const result = await api<{ ok: boolean; status: string }>('/api/jobs/1/status', {
      method: 'POST',
      body: JSON.stringify({ status: 'new' }),
    })

    expect(result).toEqual({ ok: true, status: 'new' })
    expect(fetchMock).toHaveBeenCalledTimes(4)
    expect(fetchMock.mock.calls[0]?.[0]).toBe('http://127.0.0.1:8000/api/session')
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get('X-Session-Token')).toBe('stale-token')
    expect(fetchMock.mock.calls[2]?.[0]).toBe('http://127.0.0.1:8000/api/session')
    expect(new Headers(fetchMock.mock.calls[3]?.[1]?.headers).get('X-Session-Token')).toBe('fresh-token')
  })

  it('bounds retries to at most once when retry still returns 403 REQUEST_FORBIDDEN', async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ session_token: 'token-1' }))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'REQUEST_FORBIDDEN', message: '会话令牌无效' } }, 403))
      .mockResolvedValueOnce(jsonResponse({ session_token: 'token-2' }))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'REQUEST_FORBIDDEN', message: '仍然拒绝' } }, 403))
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      api('/api/jobs/1/status', { method: 'POST', body: JSON.stringify({ status: 'new' }) }),
    ).rejects.toMatchObject({
      name: 'Error',
      code: 'REQUEST_FORBIDDEN',
      status: 403,
      message: '仍然拒绝',
    })

    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('does not refresh token or retry on GET 403 or non-403 business errors', async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'REQUEST_FORBIDDEN', message: '拒绝读取' } }, 403))
      .mockResolvedValueOnce(jsonResponse({ session_token: 'valid-token' }))
      .mockResolvedValueOnce(
        jsonResponse(
          {
            error: {
              code: 'VALIDATION_ERROR',
              message: '字段校验失败',
              issues: [{ path: ['status'], location: 'body', message: 'invalid' }],
            },
          },
          422,
        ),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(api('/api/jobs')).rejects.toBeInstanceOf(ApiError)
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await expect(
      api('/api/jobs/1/status', { method: 'POST', body: JSON.stringify({ status: 'bad' }) }),
    ).rejects.toMatchObject({
      code: 'VALIDATION_ERROR',
      status: 422,
      issues: [{ path: ['status'], location: 'body', message: 'invalid' }],
    })
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })
})

describe('resolveApiBaseUrl() single-port same-origin resolution', () => {
  it('uses the active loopback port for single-port SPA hosting (8000, 8001, localhost)', () => {
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: '127.0.0.1', port: '8000' })).toBe('http://127.0.0.1:8000')
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: '127.0.0.1', port: '8001' })).toBe('http://127.0.0.1:8001')
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: 'localhost', port: '8005' })).toBe('http://127.0.0.1:8005')
  })

  it('falls back to 127.0.0.1:8000 for Vite dev server port 5173', () => {
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: '127.0.0.1', port: '5173' })).toBe('http://127.0.0.1:8000')
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: 'localhost', port: '5173' })).toBe('http://127.0.0.1:8000')
  })

  it('falls back to 127.0.0.1:8000 for non-browser, about:blank, or non-loopback locations', () => {
    expect(resolveApiBaseUrl(null)).toBe('http://127.0.0.1:8000')
    expect(resolveApiBaseUrl({ protocol: 'about:', hostname: '', port: '' })).toBe('http://127.0.0.1:8000')
    expect(resolveApiBaseUrl({ protocol: 'https:', hostname: '127.0.0.1', port: '8001' })).toBe('http://127.0.0.1:8000')
    expect(resolveApiBaseUrl({ protocol: 'http:', hostname: 'example.com', port: '8001' })).toBe('http://127.0.0.1:8000')
  })
})
