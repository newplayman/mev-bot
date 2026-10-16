# T500 R3 native 重基 / 钱路径调用图

## 冻结来源与导入

- `candidate-r3-native62241-20261016T145619Z/src/arb_candidate.py:28-37` 固定 `BASE`、R2、native、early_smoke、runtime pin；`:_checked_baseline` 从 `src/base/` 校验这些文件并导入 R2/native/head gate。native 是 T473 原字节 `62241a8a…1619f59`，early_smoke 是原字节 `9769d9e2…a18f4dd`。
- `src/arb_runtime_adapter.py:25-28` 导入 `arb_candidate as ac`、冻结 `sender_primitive` 与 T449 `frozen_bridge_binding`。桥仍是 T449 `bridge.py` 原字节 SHA `d8566d32…cc3959b9`；sender 和 POSTHOC-lite 仍复用同一个 `build(record)` 与 `decode_plan`。
- `candidate_digest()` 在 `src/arb_runtime_adapter.py:181-193` 对 coordinator 引用的文件逐项读字节；`src/base/create_entrypoint-audited-reference.py` 是 `src/create_entrypoint.py` 的精确副本，SHA `ca5f26c7…a167a4b`，补齐 T471 digest 实际依赖，未改写 create entrypoint。

## native proof 与锁/账本路径

- `verify_native_ledger()` 在 `src/arb_runtime_adapter.py:510-656` 验证 hash-chain、nonce 与累计支出，并保留 `last_proof_day` / `proof_covered_through_nonce`。`require_current_native_daily_proof()` 在 `:659-663` 要求 proof 日期等于当前 UTC 日且覆盖 nonce 精确等于 ledger `next_nonce`。
- `ArbCoordinator.readonly_preflight()` 在 `:1450` 起检查；proof gate 位于 `read_snapshot()`/RPC 前。`send_once()` 在 `:1491` 起，先于 `WalletLock` 做只读 proof gate（`:1506-1509`），进锁后再次读取并复核（`:1512-1514`）。缺当日 proof 或 proof 只覆盖 nonce 319、ledger 已推进到 320 都 fail-closed。
- reserve、single submit、receipt/实际 fee 校验及 settle 位于同一 `WalletLock` 范围内：reserve `:1543`，submit `:1580`，receipt/fee `:1592-1593`，settle `:1608`。UNKNOWN/stop 仍不重试；本单没有执行这个钱路径，也没有获取生产锁或写 ledger。

## submit 分支审查

- `ArbCoordinator.send_once(submit_post=None)` 的 `:1577` 将默认值变为 `official_submit_post(...)` callback，`:1578` 把它传给 `R2Submitter`；因此默认生产调用图会到达 `official_submit_post`，不是死码。
- `sender_primitive.py:48-71` 固定 `OFFICIAL_URL` / UA、主机 `rpc.mainnet.chain.robinhood.com`、HTTPS port 443、timeout 8.0 秒、单次 POST、无重试/回退。测试断言没有 `Authorization` header。
- `R2Submitter(post=None)` 的冻结 direct transport 分支不会由上述 coordinator 默认值触发；它仍是可调用分支，T471 的 `test_post_none_direct_branch_mocked_to_loopback_once` 独立覆盖。官方 callback 成功分支也由 T471 loopback 测试覆盖；T500 增加单次失败/no-retry mock。
- loopback 测试只用 127.0.0.1 或被替换的本地 HTTP 对象；没有 DNS、官方 RPC、feed、SSH 或外连。

## cross-sender source_files

- 复用的 `src/base/early_smoke.py:336-369` 对每个 `source_files` 项执行相对路径 `resolve(strict=True)`、读取真实本地字节并比 SHA；随后校验 provenance class、archive ID / RPC count。T500 合成夹具覆盖 valid、archive 缺文件、SHA 错误、未知 hook/source class；有效夹具 sender RPC count 为 0。没有读 T497 生产 ledger 或生产 archive。

- CLI 调用关系：`main()` 在 `src/arb_runtime_adapter.py:1654-1658` 进入 readonly preflight；仅非-readonly 分支在 `:1659-1660` 调 `ArbCoordinator.send_once()`。T500 未执行 CLI。
