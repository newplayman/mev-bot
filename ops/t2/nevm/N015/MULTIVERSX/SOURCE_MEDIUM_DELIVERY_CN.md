# N015 MultiversX 普查与严格循环套利复核交付说明

- 任务目标：MultiversX 链只读普查；公开无需注册 API；冻结 1 小时窗口，完成智能合约交易全量普查及背景抽样；验证 DEX swap 真实路由、ESDT/原生资产出入、gas 及失败交易；执行严格循环套利判据与独立断言。
- 数据缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z`（总占用 < 20 MB，严格 <= 2 GB 限额）。
- 窗口与覆盖：
  - 时间窗口：UTC 2026-10-10T20:29:52Z 至 2026-10-10T21:29:52Z（3600 秒，时间戳 1791664192 至 1791667792）。
  - 总交易数：5,384 笔；智能合约调用交易（isScCall=true）：921 笔。
  - 智能合约普查覆盖率：921/921（100% 全量覆盖）；背景交易均匀抽样：100/5384（seed=42）。
  - 速率限制与安全：所有请求速率严格 <= 0.5 rps（间隔 2.05s），无 429 报错，全部原始 HTTP bytes 及 SHA256/状态码/延迟落盘保存。
- 判据与结果：
  - 严格循环套利判据：交易成功、同一资产 A 签名者 actual gross outflow > 0 且 actual gross inflow > 0 且 net profit > 0、DEX swap 调用数 >= 2、中间非 A 资产合约净变动绝对值 <= 1,000,000 raw units。
  - 实际证明严格循环套利笔数：0/921 笔。
  - 判定结果：空集合标记 DEGENERATE，日化收益标记 UNKNOWN。
- 候选交易（3 笔排除例，均附浏览器链接、原始缓存 SHA256 与独立复核）：
  - tx1: `b1cd90e365a98ed0c532fb7f5b859d599744ff2dd8aae6d13df8958983b1fa27`（MEX 到 EGLD 单向聚合 swap，SHA256: `b9eb1501ec4cfacdd4272ab0d10598ddf96fead4b2b056f91017a6dec34762f2`）
  - tx2: `574fbe83775b78621a6e3b150078fa56656f1387a7903cc069b07f9896718a00`（WEGLD 到 FOXSY 单向池 swap，SHA256: `056f73b0e77283790b7fd784f976d191a2397da526de23f5e57f674d345fb7cb`）
  - tx3: `10dac384f33a7d55b7aa31e801227658ef46820d8e63731b13f81e39e42fc008`（removeLiquidity 失败交易，SHA256: `77d656aeb160846e6e5c6b7570bbb91ea1dbde3676289b02303274dc5e1c9f31`）
- 会计分列：
  - 毛利：严格集合 n=0，毛利 UNKNOWN；未定价计数 3 笔。
  - 成功 fee：tx1 687106840000000 attoEGLD、tx2 407303230000000 attoEGLD。
  - 失败交易：5 笔，累计 fee 3892805000000000 attoEGLD（0.0038928 EGLD / 0.0157 USD）。
  - tip：0。
  - 日化公式：`known_strict_net / (window_seconds / 86400) / sampling_rate`；严格集合为 0，标记 UNKNOWN。
- 交付 Commit 与 Git 状态：
  - 交付 Commit SHA：`dac3504e1bb000e0b1c044ae3cb371cd7253487e`（后续含本文件最终校验更新见 git HEAD）。
  - `git diff --check` 与 `git diff --cached --check` 均无输出且退出码 0。
  - 分支：`nevm/n015-multiversx`，提交仅包含本任务命名路径文件。
- 验收自测命令与实际输出（exit 0）：
  ```text
  python3 tools/onchain_research/n015_multiversx_verify.py --self-test
  COUNTERFACTUAL_MUTATION candidate1_strict_before=False after=True => PASS (criterion flips; synthetic only)
  N015 MULTIVERSX CANDIDATES AUDIT:
  tx1 hash=b1cd90e365a98ed0.. func=aggregate status=success swaps=2 gas_fee_atto=687106840000000 strict=False
  tx2 hash=574fbe83775b7862.. func=swapTokensFixedInput status=success swaps=3 gas_fee_atto=407303230000000 strict=False
  tx3 hash=10dac384f33a7d55.. func=removeLiquidity status=fail swaps=0 gas_fee_atto=429185000000000 strict=False
  strict_proven=0/3; empty_set_degenerate=True; USD_net=UNKNOWN
  ```
