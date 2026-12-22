<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { userDelete, userGet, userPost, userPut } from '../../api/userHttp'
import { useUserAuthStore } from '../../stores/userAuth'

const router = useRouter()
const auth = useUserAuthStore()
const profile = ref<any>(null)
const accounts = ref<any[]>([])
const notifications = ref<any[]>([])
const sessions = ref<any[]>([])
const accountName = ref('')
const exchange = ref('gate')
const apiKey = ref('')
const apiSecret = ref('')
const passphrase = ref('')
const mode = ref<'demo' | 'live'>('demo')
const currentPassword = ref('')
const newPassword = ref('')
const message = ref('')
const loading = ref(false)
async function refresh() {
  loading.value = true
  try {
    const [me, acc, notes, sess] = await Promise.all([
      userGet<any>('/api/v1/user/auth/me'), userGet<any>('/api/v1/user/trading-accounts'),
      userGet<any>('/api/v1/user/notifications'), userGet<any>('/api/v1/user/sessions'),
    ])
    profile.value = me
    accounts.value = Array.isArray(acc) ? acc : acc.items || acc.accounts || []
    notifications.value = Array.isArray(notes) ? notes : notes.items || notes.notifications || []
    sessions.value = Array.isArray(sess) ? sess : sess.items || sess.sessions || []
    auth.sessionId = sessions.value[0]?.id ?? null
  } catch (e) { message.value = e instanceof Error ? e.message : String(e) }
  finally { loading.value = false }
}
async function addAccount() {
  if (!profile.value?.risk_accepted) {
    message.value = '请先阅读并确认交易风险提示。'
    return
  }
  try {
    await userPost('/api/v1/user/trading-accounts', { name: accountName.value, venue: exchange.value, environment: mode.value, api_key: apiKey.value, secret_key: apiSecret.value, passphrase: passphrase.value })
    accountName.value = apiKey.value = apiSecret.value = passphrase.value = ''
    message.value = '交易账户已绑定'
    await refresh()
  } catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function toggleAccount(a: any) {
  try { await userPut(`/api/v1/user/trading-accounts/${a.id}`, { enabled: !(a.enabled ?? a.is_enabled) }); await refresh() }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function removeAccount(a: any) {
  if (!window.confirm('确定删除此交易账户？')) return
  try { await userDelete(`/api/v1/user/trading-accounts/${a.id}`); await refresh() }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function testConnection(a: any) {
  try { const result = await userPost(`/api/v1/user/trading-accounts/${a.id}/test-connection`, {}); message.value = JSON.stringify(result); }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function snapshot(a: any) {
  try { message.value = JSON.stringify(await userGet(`/api/v1/user/trading-accounts/${a.id}/snapshot`), null, 2) }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function acknowledgeRisk() {
  try { await userPost('/api/v1/user/auth/risk-ack', { accepted: true, version: profile.value?.risk_disclosure_version }); await refresh() }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function changePassword() {
  try {
    await userPost('/api/v1/user/auth/password', { current_password: currentPassword.value, new_password: newPassword.value })
    currentPassword.value = newPassword.value = ''
    message.value = '密码已修改，请使用新密码重新登录。'
    await logout()
  } catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function revokeSession(s: any) {
  const id = s.id || s.session_id
  if (!id || !window.confirm('确定撤销此设备会话？')) return
  try { await userDelete(`/api/v1/user/sessions/${id}`); if (id === auth.sessionId) { await logout(); return }; await refresh() }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function markRead(n: any) {
  try { await userPost('/api/v1/user/notifications/read', { ids: n?.id ? [n.id] : null }); await refresh() }
  catch (e) { message.value = e instanceof Error ? e.message : String(e) }
}
async function logout() { await auth.logout(); await router.push('/user/login') }
onMounted(() => { if (!auth.token) auth.restoreSession(); void refresh() })
</script>

<template>
  <main class="mx-auto min-h-screen max-w-5xl px-5 py-8 text-[var(--ink-strong)]">
    <header class="flex flex-wrap items-center justify-between gap-3"><div><RouterLink to="/" class="text-sm text-[var(--ink-3)]">← OldFox</RouterLink><h1 class="mt-3 text-3xl font-bold">个人账户中心</h1><p class="mt-1 text-sm text-[var(--ink-3)]">{{ profile?.user?.username || auth.user?.username }}</p></div><button class="rounded-lg border border-[var(--line)] px-4 py-2" @click="logout">退出用户账户</button></header>
    <p v-if="message" class="my-4 whitespace-pre-wrap rounded-lg bg-[var(--surface-2)] p-3 text-sm">{{ message }}</p>
    <section v-if="profile && !profile.risk_accepted" class="my-5 rounded-xl border border-amber-500/40 bg-amber-500/10 p-5"><h2 class="font-semibold">风险披露确认</h2><p class="mt-2 text-sm">交易存在损失风险。API 密钥仅用于账户连接，不能提升账户权限；请务必禁止提现权限，并使用最小必要权限。</p><button class="mt-3 rounded-lg bg-amber-600 px-4 py-2 text-white" @click="acknowledgeRisk">我已阅读并确认</button></section>
    <section class="mt-6 rounded-xl border border-[var(--line)] bg-[var(--surface-0)] p-5"><h2 class="text-xl font-semibold">绑定交易账户</h2><p class="mt-1 text-sm text-[var(--ink-3)]">请勿授予 API 密钥提现权限。</p><div class="mt-4 grid gap-3 sm:grid-cols-2"><input v-model="accountName" placeholder="账户名称" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><select v-model="exchange" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"><option value="gate">Gate</option><option value="binance">Binance</option><option value="okx">OKX</option></select><select v-model="mode" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"><option value="demo">模拟盘</option><option value="live">实盘</option></select><input v-model="apiKey" placeholder="API Key" autocomplete="off" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><input v-model="apiSecret" type="password" placeholder="API Secret" autocomplete="new-password" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><input v-model="passphrase" type="password" placeholder="Passphrase（如交易所要求）" autocomplete="new-password" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><button :disabled="!profile?.risk_accepted || loading" class="rounded-lg bg-[var(--ds-color-brand)] px-4 py-2 font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50" @click="addAccount">绑定账户</button></div></section>
    <section class="mt-6"><h2 class="text-xl font-semibold">交易账户</h2><p v-if="loading" class="py-4 text-sm text-[var(--ink-3)]">正在加载…</p><div v-for="a in accounts" :key="a.id" class="mt-3 rounded-xl border border-[var(--line)] bg-[var(--surface-0)] p-4"><div class="flex flex-wrap items-center justify-between gap-3"><div><strong>{{ a.name || a.label || a.exchange }} </strong><span class="ml-2 rounded-full px-2 py-1 text-xs" :class="a.mode === 'live' || a.is_live ? 'bg-red-500/15 text-red-500' : 'bg-blue-500/15 text-blue-500'">{{ a.mode === 'live' || a.is_live ? '实盘' : '模拟盘' }}</span><span class="ml-2 text-xs text-[var(--ink-3)]">{{ (a.enabled ?? a.is_enabled) ? '已启用' : '已停用' }}</span></div><div class="flex flex-wrap gap-2"><button class="rounded border border-[var(--line)] px-3 py-1.5 text-sm" @click="toggleAccount(a)">{{ (a.enabled ?? a.is_enabled) ? '停用' : '启用' }}</button><button class="rounded border border-[var(--line)] px-3 py-1.5 text-sm" @click="testConnection(a)">连接测试</button><button class="rounded border border-[var(--line)] px-3 py-1.5 text-sm" @click="snapshot(a)">账户快照</button><button class="rounded border border-red-500/40 px-3 py-1.5 text-sm text-red-500" @click="removeAccount(a)">删除</button></div></div><p class="mt-2 text-xs text-[var(--ink-3)]">API 密钥不会提权；请确认密钥禁止提现。</p></div><p v-if="!accounts.length && !loading" class="py-5 text-sm text-[var(--ink-3)]">尚未绑定交易账户</p></section>
    <section class="mt-6 rounded-xl border border-[var(--line)] bg-[var(--surface-0)] p-5"><h2 class="text-xl font-semibold">安全设置</h2><form class="mt-3 grid gap-3 sm:grid-cols-3" @submit.prevent="changePassword"><input v-model="currentPassword" required type="password" autocomplete="current-password" placeholder="当前密码" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><input v-model="newPassword" required type="password" autocomplete="new-password" minlength="8" placeholder="新密码（至少 8 位）" class="rounded-lg border border-[var(--line)] bg-transparent px-3 py-2"/><button class="rounded-lg border border-[var(--line)] px-4 py-2">修改密码并重新登录</button></form></section>
    <section class="mt-6 grid gap-6 md:grid-cols-2"><div><div class="flex items-center justify-between"><h2 class="text-xl font-semibold">通知</h2><button class="text-sm text-[var(--ds-color-brand)]" @click="markRead(null)">全部标为已读</button></div><article v-for="n in notifications" :key="n.id" class="mt-3 rounded-lg border border-[var(--line)] p-3"><p class="font-medium">{{ n.title || n.message || n.content || '通知' }}</p><p class="mt-1 text-xs text-[var(--ink-3)]">{{ n.created_at || '' }}</p><button v-if="n.id" class="mt-2 text-xs text-[var(--ds-color-brand)]" @click="markRead(n)">标为已读</button></article><p v-if="!notifications.length" class="mt-3 text-sm text-[var(--ink-3)]">暂无通知</p></div><div><h2 class="text-xl font-semibold">设备会话</h2><article v-for="s in sessions" :key="s.id || s.session_id" class="mt-3 rounded-lg border border-[var(--line)] p-3 text-sm">{{ s.device || s.user_agent || s.ip || s.id || JSON.stringify(s) }}<p class="mt-1 text-xs text-[var(--ink-3)]">{{ s.created_at || s.last_seen_at || '' }}</p><button v-if="s.id || s.session_id" class="mt-2 text-xs text-red-500" @click="revokeSession(s)">撤销会话</button></article><p v-if="!sessions.length" class="mt-3 text-sm text-[var(--ink-3)]">暂无其他设备会话</p></div></section>
  </main>
</template>
