# 更新日志

## v1.0.0 · 老狐狸 OldFox（2026-12-10）

首个正式版本：完成品牌重塑、默认浅色主题，并把执行链路完全收敛到 Gate。

### 新增

- **品牌与视觉**：产品更名「老狐狸 OldFox」，全站标识、页面标题、SEO/JSON-LD、favicon 与后台字标统一；默认浅色主题（`#e04819` 狐狸橙），深色可一键切换并记忆偏好。
- **界面**：K 线背景品牌水印移除；决策详情抽屉不再显示「已达持仓或同方向配额」这类正常节流提示。
- **数据源**：因子取数从 OKX 公开接口整体切换到 Gate `/futures/usdt/contract_stats`（账户多空比 `lsr_account`、taker 净额、持仓量、标记价），新增共享只读 helper `scripts/venues/gate_public.py`。
- **文档**：`/docs` 全量截图替换为当前实机画面（看板 / AI 决策 / 决策抽屉 / 复盘 / 台账 / 后台）；README 与 README.en 重写。

### 修复

- **P0 平仓被拒**：Gate 要求下单 `text` 以 `t-` 开头，原先直传内部 `clOrdId` 导致止损/平仓单被整单拒绝（曾连续 1 小时无法平仓）。新增 `gate_order_text()` 统一净化。
- **P0 保护腿裸奔**：移动止损把触发价推到现价错误一侧后，Gate 持续拒单，仓位长期无保护。现在按现价 ±0.3% 拉回有效一侧，宁可立即触发也不裸奔。
- **P1 策略复盘长期失败**：复盘引擎硬编码 `venue == "okx"` 过滤，Gate 成交永远 0 样本；改为按版本身份取数后，复盘恢复真实统计。
- **保护腿重复重建**：Gate 部分张数腿（`initial.is_reduce_only`）被读取层丢弃，看护程序误判裸奔并反复重建；读取兼容后，30 秒看护周期稳定零告警。

### 升级说明

- 仓库历史为全新起点，配置与数据目录不变（`src/api/data/*.json` 不入库）。
- 请勿沿用旧版 `dist`：前端构建需要 Node.js ≥ 20（Vite/Rolldown 依赖 `node:util.styleText`）。
- Gate 仅需 `API Key + Secret Key`，不需要 Passphrase。

### 验证

- 后端：`test_version` / `test_seo` / i18n parity 共 27 passed；venue 与 trading 相关测试新增失败 0。
- 前端：`vue-tsc` 0 error，`npm run build` 成功。
- 实机：`GET /` 200，`/api/v1/health` 版本 `1.0.0`，止损保护覆盖率 100%。
