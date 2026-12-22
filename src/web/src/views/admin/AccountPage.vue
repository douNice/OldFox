<script setup lang="ts">
/**
 * AccountPage.vue · 后台「机器人账户」
 * 交易所 API 账户的只读快照：权益/可用余额、未实现与已实现盈亏、
 * 保证金占用、当前持仓与在途挂单。数据全部来自 `/api/all` 的
 * account / positions / pending_orders 三段，本页不写入任何状态。
 */
import { computed, onMounted, ref } from 'vue';
import { RefreshCw } from 'lucide-vue-next';
import PageHeader from '../../components/admin/PageHeader.vue';
import BaseEmpty from '../../components/base/BaseEmpty.vue';
import { useApi } from '../../composables/useApi';
import { useI18n } from '../../composables/useI18n';
import { editionState } from '../../config/edition';

const { api } = useApi();
const { t } = useI18n();

const loading = ref(true);
const loadError = ref('');
const account = ref<Record<string, any>>({});
const positions = ref<any[]>([]);
const orders = ref<any[]>([]);
const updatedAt = ref('');
/** 账户快照中单段取数的错误（余额/持仓/挂单各自独立） */
const sectionErrors = ref<Record<string, string>>({});
/** 空串代表主账户（沿用 /api/all），否则为子账户 ID */
const selectedId = ref('');

/** 交易所余额明细 → 页面指标字段；缺值保持 undefined 由 fmt 显示 -- */
function parseBalance(balances: any): Record<string, any> {
  const rows = Array.isArray(balances) ? balances : [];
  const details = rows.length && Array.isArray(rows[0]?.details) ? rows[0].details : [];
  const usdt = details.find((d: any) => d?.ccy === 'USDT');
  if (!usdt) return {};
  return {
    total_eq: usdt.eq,
    avail_eq: usdt.availBal,
    cash_bal: usdt.cashBal,
    upl: usdt.upl,
  };
}

async function load() {
  loading.value = true;
  loadError.value = '';
  sectionErrors.value = {};
  try {
    if (!selectedId.value) {
      const res = await api('/api/all');
      account.value = res.account || {};
      positions.value = Array.isArray(res.positions) ? res.positions : [];
      orders.value = Array.isArray(res.pending_orders) ? res.pending_orders : [];
      updatedAt.value = String(res.timestamp || '');
    } else {
      const res = await api(`/api/v1/admin/trading-accounts/${selectedId.value}/snapshot`);
      sectionErrors.value = res.errors || {};
      account.value = parseBalance(res.balances);
      positions.value = Array.isArray(res.positions) ? res.positions : [];
      orders.value = Array.isArray(res.pending_orders) ? res.pending_orders : [];
      updatedAt.value = String(res.fetched_at || '');
      if (res.ready === false) loadError.value = String(res.error || '该账户尚未配置凭证');
    }
  } catch (e: any) {
    loadError.value = e?.message || String(e);
  } finally {
    loading.value = false;
  }
}

function switchAccount() {
  account.value = {};
  positions.value = [];
  orders.value = [];
  updatedAt.value = '';
  load();
}

onMounted(load);

/** 缺值一律 `--`，绝不以 0 冒充未知 */
const num = (v: any): number | null => {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const fmt = (v: any, digits = 2): string => {
  const n = num(v);
  return n === null
    ? '--'
    : n.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
};
const fmtU = (v: any, digits = 2): string => (num(v) === null ? '--' : `${fmt(v, digits)} U`);
const pct = (v: any): string => (num(v) === null ? '--' : `${fmt(v, 1)}%`);
const tone = (v: any): string => {
  const n = num(v);
  return n === null ? '' : n > 0 ? 'up' : n < 0 ? 'down' : '';
};

/** 主指标：权益 / 可用 / 保证金占用 / 未实现盈亏 */
const primaryCards = computed(() => {
  const upl = account.value.pos_upl_total ?? account.value.upl;
  return [
    { label: t('admin.account.cards.totalEq'), value: fmtU(account.value.total_eq), sub: '', toneValue: null as any },
    { label: t('admin.account.cards.availEq'), value: fmtU(account.value.avail_eq), sub: '', toneValue: null as any },
    {
      label: t('admin.account.cards.margin'),
      value: fmtU(account.value.total_pos_margin),
      sub: `${t('admin.account.cards.marginUsage')} ${pct(account.value.margin_usage_pct)}`,
      toneValue: null as any,
    },
    { label: t('admin.account.cards.upl'), value: fmtU(upl), sub: '', toneValue: upl ?? null },
  ];
});

/** 次指标：现金余额、累计已实现/净盈亏、收益率、手续费、本金基准、持仓数 */
const secondaryCards = computed(() => [
  { label: t('admin.account.cards.cashBal'), value: fmtU(account.value.cash_bal), toneValue: null as any },
  { label: t('admin.account.cards.cumRealized'), value: fmtU(account.value.cum_realized_pnl), toneValue: account.value.cum_realized_pnl ?? null },
  { label: t('admin.account.cards.cumNet'), value: fmtU(account.value.cum_net_pnl), toneValue: account.value.cum_net_pnl ?? null },
  { label: t('admin.account.cards.roi'), value: pct(account.value.cum_roi_pct), toneValue: account.value.cum_roi_pct ?? null },
  { label: t('admin.account.cards.fees'), value: fmtU(account.value.cum_total_fees), toneValue: null as any },
  { label: t('admin.account.cards.initialCapital'), value: fmtU(account.value.initial_capital), toneValue: null as any },
  { label: t('admin.account.cards.positions'), value: String(positions.value.length), toneValue: null as any },
]);

/* ── 持仓 / 挂单字段读取（兼容后端两种命名） ─────────────────────────────── */
const posSymbol = (p: any) =>
  String(p.instId || p.inst_id || p.name || '--').replace('-USDT-SWAP', '').replace('-SWAP', '').replace('_USDT', '');
const posSide = (p: any) => String(p.side || p.posSide || '').toLowerCase();
const posSize = (p: any) => p.pos_sz ?? p.sz ?? p.pos;
const posEntry = (p: any) => p.avgPx ?? p.avg_px ?? p.entry_px;
const posMark = (p: any) => p.markPx ?? p.mark_px;
const posMargin = (p: any) => p.margin_usdt ?? p.margin;
const posUpl = (p: any) => p.upl;
const posLiq = (p: any) => p.liqPx ?? p.liq_px ?? p.liq;

/* ── 多交易账户：每个账户独立进程、独立数据目录与风控 ─────────────────────── */
type SubAccount = {
  id: string;
  name: string;
  venue: string;
  environment: 'demo' | 'live';
  enabled: boolean;
  has_credentials: boolean;
  fingerprint?: string;
  data_dir?: string;
};

const subAccounts = ref<SubAccount[]>([]);
const subsLoading = ref(false);
const subsError = ref('');
const editingId = ref<string | null>(null);
const formOpen = ref(false);
const saving = ref(false);
const testing = ref(false);
const testResult = ref('');
const form = ref({ name: '', venue: 'okx', environment: 'demo' as 'demo' | 'live', enabled: true, api_key: '', secret_key: '', passphrase: '' });

async function loadSubAccounts() {
  subsLoading.value = true;
  subsError.value = '';
  try {
    const res = await api('/api/v1/admin/trading-accounts');
    subAccounts.value = Array.isArray(res.accounts) ? res.accounts : [];
  } catch (e: any) {
    subsError.value = e?.message || String(e);
  } finally {
    subsLoading.value = false;
  }
}

function resetForm(account?: SubAccount) {
  editingId.value = account?.id ?? null;
  form.value = {
    name: account?.name ?? '',
    venue: account?.venue ?? 'okx',
    environment: account?.environment ?? 'demo',
    enabled: account?.enabled ?? true,
    api_key: '',
    secret_key: '',
    passphrase: '',
  };
  testResult.value = '';
}

function openCreate() {
  resetForm();
  formOpen.value = true;
}

function openEdit(account: SubAccount) {
  resetForm(account);
  formOpen.value = true;
}

async function saveSubAccount() {
  saving.value = true;
  subsError.value = '';
  try {
    if (editingId.value) {
      await api(`/api/v1/admin/trading-accounts/${editingId.value}`, {
        method: 'PUT',
        body: JSON.stringify(form.value),
      });
    } else {
      await api('/api/v1/admin/trading-accounts', {
        method: 'POST',
        body: JSON.stringify(form.value),
      });
    }
    formOpen.value = false;
    await loadSubAccounts();
  } catch (e: any) {
    subsError.value = e?.message || String(e);
  } finally {
    saving.value = false;
  }
}

async function toggleSubAccount(account: SubAccount) {
  try {
    await api(`/api/v1/admin/trading-accounts/${account.id}`, {
      method: 'PUT',
      body: JSON.stringify({ enabled: !account.enabled }),
    });
    await loadSubAccounts();
  } catch (e: any) {
    subsError.value = e?.message || String(e);
  }
}

async function removeSubAccount(account: SubAccount) {
  if (!window.confirm(t('admin.account.sub.confirmDelete').replace('{name}', account.name))) return;
  try {
    await api(`/api/v1/admin/trading-accounts/${account.id}`, { method: 'DELETE' });
    await loadSubAccounts();
  } catch (e: any) {
    subsError.value = e?.message || String(e);
  }
}

async function testSubAccount() {
  if (!editingId.value) {
    testResult.value = t('admin.account.sub.saveFirst');
    return;
  }
  testing.value = true;
  testResult.value = '';
  try {
    const res = await api(`/api/v1/admin/trading-accounts/${editingId.value}/test-connection`, {
      method: 'POST',
      body: JSON.stringify({ api_key: form.value.api_key, secret_key: form.value.secret_key, passphrase: form.value.passphrase }),
    });
    testResult.value = res.ok
      ? `${t('admin.account.sub.testOk')} ${res.latency_ms ?? ''}ms`
      : `${t('admin.account.sub.testFail')}：${res.error || res.message || '--'}`;
  } catch (e: any) {
    testResult.value = `${t('admin.account.sub.testFail')}：${e?.message || String(e)}`;
  } finally {
    testing.value = false;
  }
}

onMounted(loadSubAccounts);
</script>

<template>
  <div class="space-y-5">
    <PageHeader
      :title="t('admin.account.title')"
      :description="t('admin.account.desc')"
      :badge="editionState.api_label || editionState.venue"
    >
      <template #actions>
        <span v-if="updatedAt" class="text-3xs font-mono text-[var(--ink-3)]">
          {{ t('admin.account.updatedAt') }} {{ updatedAt }}
        </span>
        <button type="button" class="btn btn-quiet btn-sm" :disabled="loading" @click="load">
          <RefreshCw class="w-3.5 h-3.5 shrink-0" :class="{ 'animate-spin': loading }" aria-hidden="true" />
          <span class="ml-1.5">{{ t('admin.account.refresh') }}</span>
        </button>
      </template>
    </PageHeader>

    <p v-if="loadError" class="text-xs down" role="alert">{{ t('admin.account.loadError') }}：{{ loadError }}</p>
    <p v-for="(msg, key) in sectionErrors" :key="key" class="text-xs down" role="alert">{{ key }}：{{ msg }}</p>

    <!-- 多交易账户 -->
    <section class="rounded-lg border border-[var(--line-1)] bg-[var(--surface-1)] p-4">
      <div class="flex items-center justify-between gap-2 mb-2">
        <h2 class="text-xs font-semibold text-[var(--ink-1)]">{{ t('admin.account.sub.title') }}</h2>
        <button type="button" class="btn btn-quiet btn-sm" @click="openCreate">{{ t('admin.account.sub.add') }}</button>
      </div>
      <p class="text-3xs text-[var(--ink-3)] mb-2">{{ t('admin.account.sub.desc') }}</p>
      <div class="flex items-center gap-2 mb-3">
        <label class="text-3xs text-[var(--ink-3)]" for="account-switch">{{ t('admin.account.sub.switch') }}</label>
        <select id="account-switch" v-model="selectedId" class="input" @change="switchAccount">
          <option value="">{{ t('admin.account.sub.primary') }}</option>
          <option v-for="a in subAccounts" :key="a.id" :value="a.id">{{ a.name }} · {{ a.id }}</option>
        </select>
      </div>
      <p v-if="subsError" class="text-xs down mb-2" role="alert">{{ subsError }}</p>
      <BaseEmpty v-if="!subAccounts.length && !subsLoading" :text="t('admin.account.sub.empty')" />
      <div v-else class="overflow-x-auto">
        <table class="table w-full" :aria-label="t('admin.account.sub.title')">
          <thead>
            <tr>
              <th scope="col">{{ t('admin.account.sub.name') }}</th>
              <th scope="col">{{ t('admin.account.sub.venue') }}</th>
              <th scope="col">{{ t('admin.account.sub.env') }}</th>
              <th scope="col">{{ t('admin.account.sub.status') }}</th>
              <th scope="col">{{ t('admin.account.sub.credential') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.sub.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in subAccounts" :key="a.id">
              <td class="font-semibold">{{ a.name }}<span class="ml-1.5 font-mono text-3xs text-[var(--ink-3)]">{{ a.id }}</span></td>
              <td class="font-mono uppercase">{{ a.venue }}</td>
              <td><span class="tag">{{ a.environment === 'live' ? t('admin.account.sub.live') : t('admin.account.sub.demo') }}</span></td>
              <td>
                <button type="button" class="link" @click="toggleSubAccount(a)">
                  <span :class="a.enabled ? 'up' : 'text-[var(--ink-3)]'">{{ a.enabled ? t('admin.account.sub.running') : t('admin.account.sub.paused') }}</span>
                </button>
              </td>
              <td class="font-mono text-3xs">{{ a.has_credentials ? a.fingerprint : t('admin.account.sub.noCredential') }}</td>
              <td class="col-num whitespace-nowrap">
                <button type="button" class="btn btn-quiet btn-sm" @click="openEdit(a)">{{ t('admin.account.sub.edit') }}</button>
                <button type="button" class="btn btn-quiet btn-sm ml-1 down" @click="removeSubAccount(a)">{{ t('admin.account.sub.remove') }}</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="formOpen" class="mt-3 rounded-md border border-[var(--line-1)] p-3 space-y-2">
        <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2">
          <label class="text-3xs text-[var(--ink-3)]">{{ t('admin.account.sub.name') }}
            <input v-model="form.name" class="input w-full mt-0.5" type="text" />
          </label>
          <label class="text-3xs text-[var(--ink-3)]">{{ t('admin.account.sub.venue') }}
            <select v-model="form.venue" class="input w-full mt-0.5">
              <option value="okx">OKX</option>
              <option value="gate">Gate</option>
            </select>
          </label>
          <label class="text-3xs text-[var(--ink-3)]">{{ t('admin.account.sub.env') }}
            <select v-model="form.environment" class="input w-full mt-0.5">
              <option value="demo">{{ t('admin.account.sub.demo') }}</option>
              <option value="live">{{ t('admin.account.sub.live') }}</option>
            </select>
          </label>
          <label class="text-3xs text-[var(--ink-3)]">{{ t('admin.account.sub.status') }}
            <select v-model="form.enabled" class="input w-full mt-0.5">
              <option :value="true">{{ t('admin.account.sub.running') }}</option>
              <option :value="false">{{ t('admin.account.sub.paused') }}</option>
            </select>
          </label>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <label class="text-3xs text-[var(--ink-3)]">API Key
            <input v-model="form.api_key" class="input w-full mt-0.5 font-mono" type="password" autocomplete="off" :placeholder="editingId ? t('admin.account.sub.keepBlank') : ''" />
          </label>
          <label class="text-3xs text-[var(--ink-3)]">Secret
            <input v-model="form.secret_key" class="input w-full mt-0.5 font-mono" type="password" autocomplete="off" :placeholder="editingId ? t('admin.account.sub.keepBlank') : ''" />
          </label>
          <label class="text-3xs text-[var(--ink-3)]">Passphrase
            <input v-model="form.passphrase" class="input w-full mt-0.5 font-mono" type="password" autocomplete="off" :placeholder="editingId ? t('admin.account.sub.keepBlank') : ''" />
          </label>
        </div>
        <div class="flex items-center gap-2">
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="saveSubAccount">{{ t('admin.account.sub.save') }}</button>
          <button type="button" class="btn btn-quiet btn-sm" :disabled="testing" @click="testSubAccount">{{ t('admin.account.sub.test') }}</button>
          <button type="button" class="btn btn-quiet btn-sm" @click="formOpen = false">{{ t('admin.account.sub.cancel') }}</button>
          <span v-if="testResult" class="text-3xs font-mono text-[var(--ink-2)]">{{ testResult }}</span>
        </div>
      </div>
    </section>

    <!-- 主指标 -->
    <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
      <div
        v-for="c in primaryCards"
        :key="c.label"
        class="rounded-lg border border-[var(--line-1)] bg-[var(--surface-1)] p-4"
      >
        <div class="text-3xs uppercase tracking-wider text-[var(--ink-3)]">{{ c.label }}</div>
        <div class="mt-1.5 text-lg font-semibold font-mono" :class="tone(c.toneValue)">{{ c.value }}</div>
        <div v-if="c.sub" class="mt-1 text-3xs font-mono text-[var(--ink-3)]">{{ c.sub }}</div>
      </div>
    </div>

    <!-- 次指标 -->
    <div class="rounded-lg border border-[var(--line-1)] bg-[var(--surface-1)] px-4 py-3">
      <div class="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-7 gap-x-4 gap-y-3">
        <div v-for="c in secondaryCards" :key="c.label">
          <div class="text-3xs text-[var(--ink-3)]">{{ c.label }}</div>
          <div class="mt-0.5 text-xs font-mono font-semibold" :class="tone(c.toneValue)">{{ c.value }}</div>
        </div>
      </div>
    </div>

    <!-- 当前持仓 -->
    <section class="rounded-lg border border-[var(--line-1)] bg-[var(--surface-1)] p-4">
      <h2 class="text-xs font-semibold mb-2 text-[var(--ink-1)]">{{ t('admin.account.pos.title') }}</h2>
      <BaseEmpty v-if="!positions.length" :text="t('admin.account.pos.empty')" />
      <div v-else class="overflow-x-auto">
        <table class="table w-full" :aria-label="t('admin.account.pos.title')">
          <thead>
            <tr>
              <th scope="col">{{ t('admin.account.pos.symbol') }}</th>
              <th scope="col">{{ t('admin.account.pos.side') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.size') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.entry') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.mark') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.margin') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.upl') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.pos.liq') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in positions" :key="posSymbol(p) + posSide(p)">
              <td class="font-mono font-semibold">{{ posSymbol(p) }}</td>
              <td>
                <span :class="posSide(p) === 'short' ? 'down' : 'up'">
                  {{ posSide(p) === 'short' ? t('admin.account.pos.short') : t('admin.account.pos.long') }}
                </span>
              </td>
              <td class="col-num font-mono">{{ fmt(posSize(p), 0) }}</td>
              <td class="col-num font-mono">{{ fmt(posEntry(p)) }}</td>
              <td class="col-num font-mono">{{ fmt(posMark(p)) }}</td>
              <td class="col-num font-mono">{{ fmtU(posMargin(p)) }}</td>
              <td class="col-num font-mono" :class="tone(posUpl(p))">{{ fmtU(posUpl(p)) }}</td>
              <td class="col-num font-mono">{{ fmt(posLiq(p)) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 在途挂单 -->
    <section class="rounded-lg border border-[var(--line-1)] bg-[var(--surface-1)] p-4">
      <h2 class="text-xs font-semibold mb-2 text-[var(--ink-1)]">{{ t('admin.account.orders.title') }}</h2>
      <BaseEmpty v-if="!orders.length" :text="t('admin.account.orders.empty')" />
      <div v-else class="overflow-x-auto">
        <table class="table w-full" :aria-label="t('admin.account.orders.title')">
          <thead>
            <tr>
              <th scope="col">{{ t('admin.account.orders.symbol') }}</th>
              <th scope="col">{{ t('admin.account.orders.dir') }}</th>
              <th scope="col">{{ t('admin.account.orders.type') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.orders.price') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.orders.size') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.orders.notional') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.orders.margin') }}</th>
              <th scope="col" class="col-num">{{ t('admin.account.orders.lever') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="o in orders" :key="o.ordId || (o.instId + String(o.px))">
              <td class="font-mono font-semibold">{{ o.name || o.inst || o.instId }}</td>
              <td :class="o.side === 'sell' ? 'down' : 'up'">{{ o.side_label || o.side }}</td>
              <td class="font-mono text-3xs">{{ o.ord_type || '--' }}</td>
              <td class="col-num font-mono">{{ fmt(o.px) }}</td>
              <td class="col-num font-mono">{{ fmt(o.sz, 0) }}</td>
              <td class="col-num font-mono">{{ fmtU(o.notional_usdt) }}</td>
              <td class="col-num font-mono">{{ fmtU(o.margin_usdt) }}</td>
              <td class="col-num font-mono">{{ o.lever || '--' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
