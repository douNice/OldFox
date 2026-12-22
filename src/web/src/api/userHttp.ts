import { useUserAuthStore } from '../stores/userAuth'

export async function userHttp<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const auth = useUserAuthStore()
  const response = await fetch(path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(auth.token ? { 'X-Astra-User-Session': auth.token } : {}),
      ...(options.headers || {}),
    },
  })
  let data: any = null
  try { data = await response.json() } catch { /* empty response */ }
  if (response.status === 401 && auth.token) {
    await auth.logout()
    throw new Error('Session expired')
  }
  if (!response.ok) throw new Error(data?.detail || `HTTP ${response.status}`)
  return data as T
}

export const userGet = <T = any>(path: string) => userHttp<T>(path)
export const userPost = <T = any>(path: string, body?: unknown) => userHttp<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
export const userPut = <T = any>(path: string, body?: unknown) => userHttp<T>(path, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) })
export const userDelete = <T = any>(path: string) => userHttp<T>(path, { method: 'DELETE' })
