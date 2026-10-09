# G-001 MODT 只读监视

- 清单：`configs/onchain_research/gen_modt_manifest.json`；监视43个 T10 MODT / MODT-compatible 实例、49个市场、借款约 `$773,236,472.21`。
- 覆盖边界：T10 的136个 Unknown oracle 地址均可追溯；40个源码已验证，补入 RH USDe/USDG 和2个 Monad view-compatible 实例（源状态 UNKNOWN）；另93个保留在 `coverage_unknown`，不推断为非 MODT。不是全链枚举。
- 40个实现有独立源码证据：Ethereum Blockscout `verified=true`；Polygon/Base/Arbitrum Sourcify `runtimeMatch=exact_match`。RH/Monad源码未验证，样本明确标 UNKNOWN。
- 已核源码公式：9B 与 Base 用 `abs(primary-backup)/backup`；cC319、Polygon、Arbitrum 用 `abs(primary-backup)/floor((primary+backup)/2)`。其余实例只报告链上 `getDeviation()`，不推断未验证公式。
- 告警为 `getDeviation >= 0.70 * deviationThreshold`，threshold 与 timelock 每实例读取；消息还带 `isDeviant`，不把提醒等同 challenge 资格。
- RH USDe/USDG（`0xE64849bd4AD03DfaBbe02bb521de19997a19055f`）同状态样本：primary `1e24`、backup `999762480000000000000000`、getDeviation raw `237548211225565`、阈值0.5%、isDeviant=false、未 challenge、lock57600s。
- Monad 两个源 UNKNOWN 实例阈值均1%、timelock14400s；采样时均未 challenge、isDeviant=false，精确返回值及原始响应保存在外置样本。
- 最新周期 `10:48:27.302Z`–`10:50:21.537Z`（114.233s）：43 sampled，42 complete；仅 Ethereum `0x9E1031D287416b45C89d62780768d35dF24DF4Be` 的3个依赖 view 失败，原始错误保留。55请求，最小间距2.100301s。
- 六链 Multicall3 运行时代码 SHA256 均与已核 Ethereum 参考一致；单 outer `eth_call aggregate3` 采同一状态。若hash不匹配，计算全周期预算后才启用单次只读call fallback。
- 最新周期无实例达到各自阈值70%告警线或发生状态变化，因此未发通知。mock 测试不通知。
- Raw RPC、样本、覆盖错误、告警、通知、心跳：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`。ecE51专项同状态取样为 `ecE51_sameblock_multicall_corrected_20261009.jsonl`。
- 离线验证：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`（8 tests pass）。已由二级验收后nohup启动，现PID84700；启动及停止核对见REPORT-G001.md。
