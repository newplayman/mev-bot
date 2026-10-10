# N015 MultiversX 普查与严格循环套利复核交付说明（High 修复版）

- 任务目标：MultiversX 链只读普查；公开免鉴权 API；针对 v2 failure evidence 完成离线修复；统一 collector/verifier 判据；去重 distinct DEX swap；核验同一 signer 资产账本与中间资产 delta（资产 A 排除 dust）；严格排查跨 shard SCR 完整性与 tip 证据。
- 数据缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z-high`（总占用 < 25 MB，严格 <= 2 GB 限额）。
- 窗口与覆盖：
  - 时间窗口：UTC 2026-10-10T20:29:52Z 至 2026-10-10T21:29:52Z（3600 秒，时间戳 1791664192 至 1791667792）。
  - 总交易数：5,384 笔；智能合约调用交易（isScCall=true）37 分页去重后为 921 笔唯一交易。
  - 智能合约普查覆盖率：921/921（100% 全量覆盖）。
  - 背景抽样声明：原 100 笔背景随机索引未实际下载报文实体，抽样覆盖率记录为 UNKNOWN，不声称覆盖。
  - 跨 shard SCR 完整性：REST 返回报文缺少跨 shard 树状密码学闭合证明，完整性标为 UNKNOWN。
- 判据与算法修复：
  - 共享核心模块 `n015_multiversx_common.py`，保证 collector 与 verify 判据 100% 完全相同。
  - 严格循环判据：交易成功、同一资产 A 签名者 actual gross out > 0 且 actual gross in > 0 且 net profit > 0。
  - 资产 A 排除在 dust 检查之外；签名者及合约上的中间非 A 资产净变动绝对值必须 <= 1,000,000 raw units。修复评测器反例（A_out=100, A_in=110, signer_B_out=2000001 正确判为 False）。
  - 去重 actual DEX invocations，消除 main/SCR/event 重复计数问题（候选 1 和候选 2 均正确去重为 1 次 swap）。
  - 原生 EGLD 手续费另行核算成本，非手续费原生资产流动纳入中间资产核验。
- 普查结果与退化判定：
  - 实际证明严格循环套利笔数：0/921 笔；空集合标记 DEGENERATE。
  - 总体严格套利计数记录为：`UNKNOWN; prior 0/921 rejected`。
- 候选交易（3 笔排除例，均附浏览器链接、原始缓存 SHA256 与独立复核）：
  - tx1: `b1cd90e365a98ed0c532fb7f5b859d599744ff2dd8aae6d13df8958983b1fa27`（MEX 到 EGLD 单向聚合 swap，distinct swaps=1，出入资产不一致排除，SHA256: `b9eb1501ec4cfacdd4272ab0d10598ddf96fead4b2b056f91017a6dec34762f2`）
  - tx2: `574fbe83775b78621a6e3b150078fa56656f1387a7903cc069b07f9896718a00`（WEGLD 到 FOXSY 单向池 swap，distinct swaps=1，无返程腿排除，SHA256: `056f73b0e77283790b7fd784f976d191a2397da526de23f5e57f674d345fb7cb`）
  - tx3: `10dac384f33a7d55b7aa31e801227658ef46820d8e63731b13f81e39e42fc008`（removeLiquidity 失败交易 status=fail，distinct swaps=0 排除，SHA256: `77d656aeb160846e6e5c6b7570bbb91ea1dbde3676289b02303274dc5e1c9f31`）
- 会计分列：
  - 毛利：严格集合 n=0，毛利 UNKNOWN；未定价计数 3 笔。
  - 成功 fee：tx1 687106840000000 attoEGLD、tx2 407303230000000 attoEGLD。
  - tip：UNKNOWN（无证据证明 tip 为 0，MultiversX 原生无 EVM builder tip）。
  - 套利者失败费用：UNKNOWN（全网 5 笔 SC 失败累计 3892805000000000 attoEGLD 系普通业务失败，不可归因于套利者）。
  - USD 净额：UNKNOWN（旧窗口价格不用于真实净额折算）。
  - 日化公式：`known_strict_net / (window_seconds / 86400) / sampling_rate`；标记 UNKNOWN，禁止由空集推断总体为 0。
- 验收自测命令与实际输出（exit 0）：
  ```text
  $ python3 tools/onchain_research/n015_multiversx_verify.py --self-test
  === RUNNING MULTIVERSX N015 RIGOROUS SYNTHETIC TEST SUITE ===
  [PASS] Test 1: Synthetic Positive (Clean 2-hop Arbitrage) => strict_cycle=True
  [PASS] Test 2: Synthetic Negative (Signer B inventory change > dust) => strict_cycle=False
  [PASS] Test 3: Synthetic Negative (Single swap duplicated across logs/SCRs) => distinct_swaps=1, strict_cycle=False
  [PASS] Test 4: Synthetic Negative (Wrong owner / beneficiary mismatch) => strict_cycle=False
  [PASS] Test 5: Synthetic Negative (Missing / Incomplete SCR tree) => strict_cycle=False
  [PASS] Test 6: Synthetic Negative (Unreturned intermediate borrow delta > dust) => strict_cycle=False
  === ALL 6/6 RIGOROUS SYNTHETIC TESTS PASSED ===

  N015 MULTIVERSX CANDIDATES AUDIT (REAL DATA VERIFICATION):
  tx1 hash=b1cd90e365a98ed0.. func=aggregate status=success distinct_swaps=1 fee_atto=687106840000000 strict=False reasons=[INSUFFICIENT_DISTINCT_SWAPS_1_LESS_THAN_2]
  tx2 hash=574fbe83775b7862.. func=swapTokensFixedInput status=success distinct_swaps=1 fee_atto=407303230000000 strict=False reasons=[INSUFFICIENT_DISTINCT_SWAPS_1_LESS_THAN_2]
  tx3 hash=10dac384f33a7d55.. func=removeLiquidity status=fail distinct_swaps=0 fee_atto=429185000000000 strict=False reasons=[TRANSACTION_STATUS_NOT_SUCCESS; INSUFFICIENT_DISTINCT_SWAPS_0_LESS_THAN_2]

  AUDIT_SUMMARY: strict_proven=0/3; empty_set_degenerate=True; overall_strict_count='UNKNOWN; prior 0/921 rejected'; USD_net=UNKNOWN; tip=UNKNOWN
  ```
- 交付 Commit 与 Git 状态：
  - 分支：`nevm/n015-multiversx`，提交仅限于本任务授权命名路径。
  - `git diff --check` 与 `git diff --cached --check` 均无输出且退出码 0。
  - 最新 commit SHA 包含本说明最终版本，工作区干净。
