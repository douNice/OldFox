<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserAuthStore } from '../../stores/userAuth'

const route = useRoute()
const router = useRouter()
const auth = useUserAuthStore()
const isRegister = computed(() => route.path === '/user/register')
const username = ref('')
const password = ref('')
const email = ref('')
const error = ref('')
const busy = ref(false)
async function submit() {
  error.value = ''
  busy.value = true
  try {
    await auth.authenticate(isRegister.value ? 'register' : 'login', { username: username.value, password: password.value, ...(isRegister.value && email.value ? { email: email.value } : {}) })
    await router.push('/user')
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally { busy.value = false }
}
</script>

<template>
  <main class="min-h-screen grid place-items-center bg-[var(--surface-1)] px-5 py-10 text-[var(--ink-strong)]">
    <form class="w-full max-w-md rounded-2xl border border-[var(--line)] bg-[var(--surface-0)] p-8 shadow-xl" @submit.prevent="submit">
      <RouterLink to="/" class="text-sm text-[var(--ink-3)]">← OldFox</RouterLink>
      <h1 class="mt-5 text-2xl font-bold">{{ isRegister ? '创建用户账户' : '用户登录' }}</h1>
      <p class="mt-2 text-sm text-[var(--ink-3)]">这是独立的用户账户，不会登录或修改管理员会话。</p>
      <label class="mt-6 block text-sm">用户名<input v-model="username" required autocomplete="username" class="mt-2 w-full rounded-lg border border-[var(--line)] bg-transparent px-3 py-2.5" /></label>
      <label v-if="isRegister" class="mt-4 block text-sm">邮箱（选填）<input v-model="email" type="email" autocomplete="email" class="mt-2 w-full rounded-lg border border-[var(--line)] bg-transparent px-3 py-2.5" /></label>
      <label class="mt-4 block text-sm">密码<input v-model="password" required type="password" autocomplete="current-password" class="mt-2 w-full rounded-lg border border-[var(--line)] bg-transparent px-3 py-2.5" /></label>
      <p v-if="error" role="alert" class="mt-4 text-sm text-red-500">{{ error }}</p>
      <button :disabled="busy" class="mt-6 w-full rounded-lg bg-[var(--ds-color-brand)] px-4 py-3 font-semibold text-white disabled:opacity-60">{{ busy ? '请稍候…' : (isRegister ? '注册' : '登录') }}</button>
      <p class="mt-5 text-center text-sm text-[var(--ink-3)]">{{ isRegister ? '已有账户？' : '还没有账户？' }} <RouterLink class="text-[var(--ds-color-brand)]" :to="isRegister ? '/user/login' : '/user/register'">{{ isRegister ? '去登录' : '创建账户' }}</RouterLink></p>
    </form>
  </main>
</template>
