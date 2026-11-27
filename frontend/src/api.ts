const TOKEN_KEY = 'blind-review-token'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

export class ApiError extends Error {
  code: string
  detail?: unknown
  status: number
  constructor(status: number, code: string, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.code = code
    this.detail = detail
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body) headers.set('Content-Type', 'application/json')
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const res = await fetch(path, { ...init, headers })
  const text = await res.text()
  let body: any = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = text
    }
  }
  if (!res.ok) {
    const code = body?.code ?? 'HTTP_ERROR'
    const message = body?.message ?? `请求失败 (${res.status})`
    throw new ApiError(res.status, code, message, body?.detail)
  }
  return body as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
}

export function errMessage(err: unknown): string {
  if (err instanceof ApiError) {
    const detail = err.detail as any
    if (detail && typeof detail === 'object') {
      const extra = Object.entries(detail)
        .filter(([, v]) => v !== null && v !== undefined)
        .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('/') : String(v)}`)
        .join('，')
      if (extra) return `${err.message}（${extra}）`
    }
    return err.message
  }
  return err instanceof Error ? err.message : String(err)
}
