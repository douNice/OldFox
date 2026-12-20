<div align="center">

# OldFox · Gate Edition

**Self-Hosted 24/7 Gate.io V4 USDT-M Perpetual AI Quant Workstation**

[English](README.en.md) · [简体中文](README.md) · [Gate 20% Fee Rebate](https://www.gatesee.com/share/LAOMOBIJ)

</div>

---

## What it is

**OldFox** is a single-venue, self-hosted live trading workstation for **Gate.io V4 USDT-settled perpetual futures** (`BTC_USDT`, `ETH_USDT`, `SOL_USDT`, ...). One process runs the whole chain: market data and factors → multi-seat AI decision → risk gates → order placement with exchange-side protective legs → ledger and post-trade review.

Open `http://127.0.0.1:8080` and you get the live dashboard, AI decision timeline, strategy review, trade ledger and an admin console.

## Highlights

- **Native Gate V4 plumbing**: HMAC-SHA512 signing with `id_string` precision safety; `api.gateio.ws` for live and `fx-api-testnet.gateio.ws` for sandbox, with zero cross-venue state leakage.
- **Synthetic OCO protection**: full TP/SL lifecycle over `/api/v4/futures/usdt/price_orders`, including native `amend`, TP1/TP2 scale-out legs and instant post-fill mounting.
- **30-second cloud protection watchdog**: an independent loop verifies coverage and expiry, renews strictly replace-then-cancel, sweeps orphan legs after a position goes flat, and repairs gaps automatically.
- **Multi-seat AI council**: trend, momentum, quant and CIO roles vote independently, then consolidate into a final action with confidence; models and reasoning effort are configurable per seat.
- **Quant factor library**: Gate `contract_stats` long/short ratio, taker net flow, open interest and funding, combined with trend, volatility and structure factors — all sourced from Gate public endpoints.
- **Strategy review & self-evolution**: post-trade attribution, risk audit, cadence audit and momentum analysis over closed samples, distilled into reusable experience rules.
- **Trade ledger**: entry/exit averages, fees and funding netted out, holding time, exit attribution (AI take-profit, timeout break-even, TP trigger, stop-out) and CSV export.
- **Two themes**: light by default (minimal white + fox orange), one-click dark, with contrast-checked alert colors.
- **Risk gates**: per-trade risk budget, same-direction position cap, margin usage cap, daily MTM circuit breaker and leverage ceiling — all hot-configurable from the admin console.

## Screenshots

| Live dashboard | AI decision timeline |
|---|---|
| ![Dashboard](src/api/docs/images/v920_dashboard.png) | ![Decisions](src/api/docs/images/v920_decisions.png) |

| Decision detail drawer | Strategy review |
|---|---|
| ![Drawer](src/api/docs/images/v920_cot_drawer.png) | ![Review](src/api/docs/images/v920_review.png) |

| Trade ledger | Admin console |
|---|---|
| ![Ledger](src/api/docs/images/v920_ledger.png) | ![Admin](src/api/docs/images/v920_admin_strategy.png) |

## Quick Start

### Docker (recommended)

```bash
git clone https://github.com/laomobiji/OldFox.git
cd OldFox
cp src/api/env.example src/api/.env
# Fill in Gate API Key / Secret Key and your LLM credentials
docker compose up -d --build
```

### Windows host

```powershell
git clone https://github.com/laomobiji/OldFox.git
cd OldFox
copy src\api\env.example src\api\.env
# Edit src\api\.env, then start
.\start.ps1
```

> Building the frontend requires Node.js ≥ 20 (Vite/Rolldown depends on `node:util.styleText`).

## Minimal configuration

The only mandatory entries in `src/api/.env`:

```dotenv
# Gate V4 — two-key auth, no passphrase
GATE_API_KEY=...
GATE_API_SECRET=...

# live or sandbox
ASTRA_GATE_ENV=live            # demo = sandbox

# Any OpenAI-compatible Chat Completions provider
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
LLM_API_KEY=...
LLM_MODEL=deepseek-v4-1-flash-261017
```

Every other risk parameter (per-trade risk ratio, same-direction cap, margin usage cap, daily loss breaker, max leverage) is editable at runtime under **Strategy → Risk** in the admin console — no restart required.

## Official Gate invitation & compliance attribution

- **20% fee rebate for new accounts**: [gatesee.com/share/LAOMOBIJ](https://www.gatesee.com/share/LAOMOBIJ) (code `LAOMOBIJ`)
- **Opt-in channel attribution**: orders attach `X-Gate-Channel-Id` **only** when explicitly enabled by the operator and `ASTRA_GATE_CHANNEL_ID` is configured. Off by default.

## Risk notice

This is a self-hosted trading tool, not investment advice. Perpetual futures are leveraged and you can lose your entire balance. Run the full flow in sandbox (`ASTRA_GATE_ENV=demo`) and make sure stop-loss coverage stays at 100% before going live.

## License

See [LICENSE](LICENSE).
