# G-001 Worker 交付记录

实现：`tools/onchain_research/gen_modt_watch.py`。清单覆盖43个监视实例；40个实现源码独立验证，另有3个源 UNKNOWN 的 MODT / MODT-compatible 实例仅按成功的只读 view 读取监测。余下93个 T10 候选及其市场完整保存在清单 `coverage_unknown`，未据此宣称非 MODT。候选总数136，来源为已有 T10/Blockscout 记录，不是全链枚举。

Endpoint 固定 allowlist 共6链，启动逐链核 `eth_chainId`。Multicall3 在六链执行 `eth_getCode`，要求运行时代码 SHA256 等于已核的 Ethereum 官方参考；匹配时一实例一 outer `eth_call aggregate3`。不匹配时按 2.1s 全局间隔估算整个周期，预算可容纳才允许直接只读 view fallback，否则记录错误并跳过。JSON-RPC 方法限制为 `eth_chainId`、固定 Multicall3 `eth_getCode`、`eth_call`；view selector 用 Ethereum Keccak 测试核对，`0x0434fe0b`（heal）不在 allowlist。无 JSON-RPC batch 或变更调用。

告警条件是 `getDeviation >= 0.70 * 每实例 deviationThreshold`；threshold、timelock、`isDeviant` 都逐实例读取。挑战状态初次已激活或状态变化也告警。state 跨重启持久化且仅成功字段更新；partial error 不清 baseline。OS `flock` 防重入；raw RPC、样本、alert、notification、heartbeat、PID、lock 全在外置盘。真实告警才调用绝对路径 `/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify`；mock notifier 不发送。

补充地址来自 T10 c4663/c143 与 T5 已知 RH USDe/USDG。RH Proxy EIP-1167 实现 `0x6a16d6fe1ba26e6ba52fda03972b1fe2e31ca729`；Monad两代理实现 `0x2fb531f44409359144fac6e43b8c913a8098265c`。Monad Sourcify HTTP404，三者 source_status 均 UNKNOWN。六链 ID、代码hash和RPC原始证据在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`。

真实最终 `--once --multicall`：43 samples，42 complete，1实例3个依赖view错误；55外部请求，min gap 2.100300833s，cycle 114.233s（`2026-10-09T10:48:27.302Z`–`10:50:21.537Z`），6链 runtime hash均匹配。没有地址达到70%实例阈值或状态改变，故本周期无告警。RH same-state样本 UTC `10:45:14.707Z`：primary `1e24`、backup `999762480000000000000000`、getDeviation raw `237548211225565`、threshold `5000000000000000`、isDeviant=false、未challenge、lock57600s；该实现源未验证，公式保留 UNKNOWN。

原始多视图错误地址 `0x9E1031D287416b45C89d62780768d35dF24DF4Be`，failed views 为 `backupPrice/getDeviation/isDeviant`；已记录，不清状态baseline。历史早期样本和通知保留但已被最终阈值规则取代，不作为最终告警结论。

验证命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`；8 tests `OK`；Python `compile(): OK`，`git diff --check` 通过。测试产物位于外置 `test_runs/`。

二级验收后再启动（本次未启动）：

```sh
DATA='/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt'
nohup env PYTHONDONTWRITEBYTECODE=1 python3 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt/tools/onchain_research/gen_modt_watch.py' --manifest '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt/configs/onchain_research/gen_modt_manifest.json' --data-dir "$DATA" --interval 300 >> "$DATA/nohup.log" 2>&1 < /dev/null &
```

停止前先 `ps -p "$(cat '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/watch.pid')" -o command=` 确认是本 watcher，再执行 `kill "$(cat '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/watch.pid')"`。
