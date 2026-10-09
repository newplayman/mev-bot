[DONE] G-001 MODT 只读监视已交付

工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt`，分支 `gen/g001-modt`。实现提交 `2a5664e8` (`Add read-only MODT watcher and verified manifest`)。

交付文件：`tools/onchain_research/gen_modt_watch.py`、`configs/onchain_research/gen_modt_manifest.json`、`tests/test_gen_modt_watch.py`、`docs/onchain-research/gen/G001_MODT_WATCH_CN.md`、`docs/onchain-research/gen/G001_WORKER_CN.md`。

清单覆盖 T10 已扫描 Unknown oracle 的 40 个 MODT 实例、46 个市场、借款 USD 430,900,800.81；其余 96 个分类为 other，136/136 地址已进入已有扫描，扫描记录 0 错误。此为 T10 候选覆盖，不是全链枚举。40 个实现均有 Blockscout `verified=true` 或 Sourcify `runtimeMatch=exact_match` 证据。逐市场 ID、borrow、快照 UTC 在清单；源码/API 原始材料在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`。

实现读取经链 ID 与 Multicall3 部署代码核实的4链，固定只读 selector 经 Ethereum Keccak 回归，禁止 JSON-RPC batch、交易方法、`heal()` selector 和任何状态变更。所有 outer RPC / 重试共享 ≥2.1 秒间距。实时监视每轮 aggregate3 读取每实例状态、主备价、链上 `getDeviation()`、threshold、challenge/timelock；state 跨重启存储，错误字段不清 baseline，OS lock 防重入。实际偏离超 0.003 每轮告警并带 threshold 与 `isDeviant`，不会把阈值告警等同 challenge 资格。

真实 `--once --multicall`：40 samples，39 complete，1实例3个视图失败；48请求，最小间距 2.100185167 秒，4链 Multicall3 代码非空。UTC周期 `10:38:12.964Z`–`10:39:52.129Z`，99.165 秒。错误为 Ethereum `0x9E1031D287416b45C89d62780768d35dF24DF4Be` 的 `backupPrice/getDeviation/isDeviant`，原始失败响应和样本已保留。6条实际通知 `delivered=true`。

ecE51 更正样本 UTC `10:37:17.519Z`：`getDeviation()` selector `0x89ab3532` raw `15595778009709824`，即 `1.55957780097098%`；primary `84852041627945619668800000000`、backup `83538947386195603480487268217` 同一 aggregate3 state；阈值 5%、`isDeviant=false`、未 challenge、expiry 0、timelock 10800s。记录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/ecE51_sameblock_multicall_corrected_20261009.jsonl`。

更正之前错用 selector `0x0434fe0b` 的试验返回 revert；raw 保留且被当作失败采样，不是链上写入或状态。Keccak 测试确认该 selector 属于 `heal()`，不在 allowlist；正确 selector `0x89ab3532` 已全量重采。

验证命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`。实际结果 7 tests `OK`；另 `compile(): OK`、`git diff --check` 通过。测试 notifier 使用 mock，不发测试告警；所有测试文件位于外置盘 `test_runs/`。未启动常驻 watcher。

二级验收后建议启动命令与停止命令见 `docs/onchain-research/gen/G001_WORKER_CN.md`。安全限制内无阻塞事项。
