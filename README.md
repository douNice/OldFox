<div align="center">

# 老狐狸 OldFox · Gate 专版

**自托管 7×24 Gate.io V4 USDT 永续合约 AI 量化决策与控制终端**

**简体中文** · [English](README.en.md) · [系统文档](https://github.com/laomobiji/OldFox) · [Gate 官方 20% 返佣通道](https://www.gatewebsite.com/share/LAOMOBIJ)

</div>

---

## 它是什么

**老狐狸 OldFox** 是面向 **Gate.io V4 USDT 本位永续合约**（`BTC_USDT`、`ETH_USDT`、`SOL_USDT` 等）的单所自托管实盘终端。一个进程跑完整条链路：行情与因子 → 多席位 AI 决策 → 风控闸门 → 下单与云端保护腿 → 台账与复盘。

浏览器打开 `http://127.0.0.1:8080` 即可获得实盘看板、AI 决策时序流、策略复盘、交易台账与后台控制台。

## 核心能力

- **Gate V4 原生链路**：HMAC-SHA512 直签，严格优先读取 `id_string` 避免大整数精度截断；行情统一走 `api.gateio.ws`（实盘）/ `fx-api-testnet.gateio.ws`（沙盒），无跨所状态污染。
- **独立价格条件保护（Synthetic OCO）**：基于 `/api/v4/futures/usdt/price_orders` 管理止盈止损双腿，支持原生 `amend`、分批止盈 TP1/TP2 拆腿，以及成交后瞬时补挂。
- **30 秒云端保护看护**：`protection_watchdog` 独立巡检持仓覆盖率与到期时间，先挂后撤地续期，回收平仓后残留的幽灵保护腿，缺口自动补齐。
- **多席位 AI 投委会**：趋势 / 动量 / 量化 / CIO 四类角色分别表态，汇总为最终动作与置信度，支持自定义模型与推理强度。
- **量化因子库**：`contract_stats` 大户多空比、taker 净额、持仓量与资金费率，叠加趋势、波动与结构因子，全部来自 Gate 公开数据。
- **策略复盘与自进化**：按已平仓样本做战绩归因、风控审查、节奏审计与动能分析，沉淀为可回读的经验规则。
- **交易台账**：开平仓均价、手续费与资金费率净扣、持仓时长、出场归因（AI 主动止盈 / 超时保本 / TP 触发 / 止损平仓），支持 CSV 导出。
- **双主题**：默认浅色（极简白底 + 狐狸橙），深色一键切换，告警色对比度经过校验。
- **风控闸门**：单笔风险预算、同向持仓上限、保证金占用上限、单日 MTM 熔断、杠杆上限，全部可由后台热配置。

## 界面预览

| 实盘看板 | AI 决策时序流 |
|---|---|
| ![实盘看板](src/api/docs/images/v920_dashboard.png) | ![AI 决策](src/api/docs/images/v920_decisions.png) |

| 决策详情抽屉 | 策略复盘 |
|---|---|
| ![决策详情](src/api/docs/images/v920_cot_drawer.png) | ![策略复盘](src/api/docs/images/v920_review.png) |

| 交易台账 | 后台控制台 |
|---|---|
| ![交易台账](src/api/docs/images/v920_ledger.png) | ![后台控制台](src/api/docs/images/v920_admin_strategy.png) |

## 快速启动

### Docker（推荐）

```bash
git clone https://github.com/laomobiji/OldFox.git
cd OldFox
cp src/api/env.example src/api/.env
# 编辑 src/api/.env：填入 Gate API Key / Secret Key 与大模型配置
docker compose up -d --build
```

### Windows 本机

```powershell
git clone https://github.com/laomobiji/OldFox.git
cd OldFox
copy src\api\env.example src\api\.env
# 编辑 src\api\.env 后启动
.\start.ps1
```

> 前端构建需要 Node.js ≥ 20（Vite/Rolldown 依赖 `node:util.styleText`）。

## 最小配置

`src/api/.env` 里真正必须填的只有这几项：

```dotenv
# Gate V4：只需双钥，不需要 Passphrase
GATE_API_KEY=...
GATE_API_SECRET=...

# 实盘 / 沙盒
ASTRA_GATE_ENV=live            # demo = 沙盒

# 大模型（任选一个兼容 OpenAI Chat Completions 的供应商）
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
LLM_API_KEY=...
LLM_MODEL=deepseek-v4-1-flash-261017
```

其余风控参数（单笔风险比例、同向持仓上限、保证金占用上限、日亏熔断、最大杠杆）可在后台「策略控制 → 风控配置」热改，无需重启。

## Gate 官方邀请与合规归因

- **新户 20% 手续费返佣**：[gatewebsite.com/share/LAOMOBIJ](https://www.gatewebsite.com/share/LAOMOBIJ) · [国际站](https://www.gate.com/share/LAOMOBIJ)（邀请码 `LAOMOBIJ`）
- **可选渠道归因**：仅当管理员显式开启且配置 `ASTRA_GATE_CHANNEL_ID` 时，下单请求头才附带 `X-Gate-Channel-Id`；默认完全关闭。

## 风险声明

本项目是自托管交易工具，不构成投资建议。永续合约带杠杆，可能损失全部本金。上线实盘前请先在沙盒（`ASTRA_GATE_ENV=demo`）跑通完整流程，并确认止损保护覆盖率始终为 100%。

## 许可证

见 [LICENSE](LICENSE)。
