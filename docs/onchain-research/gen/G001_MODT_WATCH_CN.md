# G-001 MODT 只读监视

- 清单：`configs/onchain_research/gen_modt_manifest.json`；40 个实例、46 个 T10 市场、借款约 `$430,900,800.81`。T10 多数快照为 `2026-10-09T08:32:14Z`，Polygon 为 `08:34:20Z`。
- 覆盖限定：复用 T10 的 136 个 Unknown oracle 地址及已有 Blockscout 扫描；分类 40 MODT、96 其他、扫描错误 0。不是全链枚举。
- 40 个实现均有独立源码证据：Ethereum 由 Blockscout `verified=true`；Polygon/Base/Arbitrum 由 Sourcify `runtimeMatch=exact_match`。阈值判定统一读合约 `getDeviation()` 与 `deviationThreshold()`。
- 已核源码公式：9B 与 Base 用 `abs(primary-backup)/backup`；cC319、Polygon、Arbitrum 用 `abs(primary-backup)/floor((primary+backup)/2)`。Challenge 到期后仍须 `isDeviant()` 且有人调用 `acceptChallenge()` 才切换，非自动。
- 真实同状态 ecE51（`2026-10-09T10:37:17.519Z`）：selector `0x89ab3532` 返回 raw `15595778009709824`（1.55957780097098%）；primary `84852041627945619668800000000`，backup `83538947386195603480487268217`；阈值 5%、`isDeviant=false`、未 challenge、expiry 0、timelock 10800s。
- 最新全量只读周期（`10:38:12.964Z`–`10:39:52.129Z`，99.165s）：40 sampled、39 complete；仅 `0x9E1031D287416b45C89d62780768d35dF24DF4Be` 的 `backupPrice/getDeviation/isDeviant` 三个 view 失败，原始错误保留。
- 所有 4 链 Multicall3 `eth_getCode` 非空。48 外部 RPC 请求，最小间隔 2.100185s；aggregate3 仅含固定只读 selector。
- 6 个实际 `>0.003` 偏离通知已送达，消息带链上阈值与 `isDeviant`；这不代表可 challenge。Mock 测试不通知。
- 原始响应/样本/错误/告警/通知/心跳：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`；ecE51 同状态专项响应为 `ecE51_sameblock_multicall_corrected_20261009.jsonl`。
- 离线验证：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`（7 tests pass）。不在交付中启动常驻进程。
