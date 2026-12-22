import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

const TOKEN_KEY = 'astra.user.session.token'
const USER_KEY = 'astra.user.session.user'

export interface UserProfile {
  username: string
  [key: string]: unknown
}

export const useUserAuthStore = defineStore('userAuth', () => {
  const token = ref('')
  const user = ref<UserProfile | null>(null)
  const sessionId = ref<number | null>(null)
  const isAuthenticated = computed(() => !!token.value)

  function restoreSession() {
    token.value = localStorage.getItem(TOKEN_KEY) || ''
    try {
      const saved = localStorage.getItem(USER_KEY)
      user.value = saved ? JSON.parse(saved) : null
    } catch {
      user.value = null
    }
  }

  async function authenticate(mode: 'login' | 'register', payload: { username: string; password: string; email?: string }) {
    const response = await fetch(`/api/v1/user/auth/${mode}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`)

    const loginData = mode === 'register'
      ? await fetch('/api/v1/user/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: payload.username, password: payload.password }),
        }).then(async (res) => {
          const body = await res.json()
          if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`)
          return body
        })
      : data

    token.value = loginData.session_token
    user.value = loginData.user
    sessionId.value = null
    localStorage.setItem(TOKEN_KEY, token.value)
    localStorage.setItem(USER_KEY, JSON.stringify(user.value))
  }

  async function logout() {
    const current = token.value
    try {
      if (current) await fetch('/api/v1/user/auth/logout', { method: 'POST', headers: { 'X-Astra-User-Session': current } })
    } finally {
      token.value = ''
      user.value = null
      sessionId.value = null
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem(USER_KEY)
    }
  }

  return { token, user, sessionId, isAuthenticated, restoreSession, authenticate, logout }
})
