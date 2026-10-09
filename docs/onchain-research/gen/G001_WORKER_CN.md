# G-001 Worker 交付记录

实现：`tools/onchain_research/gen_modt_watch.py`。每轮以一个 outer `eth_call` Multicall3 aggregate3 采 40 个固定实例，每链先校验 `eth_chainId`、Multicall3 部署代码；单视图失败独立记录，缺少部署时跳过该链而不运行超周期直调。JSON-RPC 方法固定为 `eth_chainId`、指定地址 `eth_getCode`、`eth_call`；view selector 由 verified ABI 的 Ethereum Keccak 签名测试核对，`0x0434fe0b`（heal）明确不在 allowlist。全局 pacer 约束所有 RPC/重试间隔 ≥2.1s。

状态文件按已成功字段增量保存，部分失败不清空 baseline；初次已 challenge 会告警。state change 或链上 `getDeviation()>0.003` 时追加 alert 并调用绝对路径 `t2-notify`；每个超阈周期均会再次通知，message 含链上 threshold 与 `isDeviant`。无 live 交易、签名或可变合约调用。OS `flock` 防重入，样本、raw RPC、告警、通知、心跳、PID、锁均存外置盘。

本次重采输出：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/samples.jsonl` 最后 40 条及 `heartbeat.json`；outer 请求/完整 raw 响应在 `raw_rpc.jsonl`；通知在 `notifications.jsonl`；逐视图错误在样本内。40 个实现均 source verified/exact-match；逐实例覆盖、市场 ID、借款 USD 和 T10 时间见清单。`blockscout_source_recheck_20261009.json`、`sourcify_source_recheck_20261009.json` 与对应源文件在同一外置目录。

真实 `--once --multicall` 输出：`{"coverage":{"alerts":6,"complete":39,"errors":3,"min_rpc_gap_s":2.1001851670007454,"oracles":40,"rpc_calls":48},"cycle_end_utc":"2026-10-09T10:39:52.129Z"}`。99.165s。错误仅一个 Ethereum 实例的 3 个依赖 view；其余 39 个完整。此前错用 selector `0x0434fe0b` 的探测实际 revert，raw 保留于 `raw_rpc.jsonl`，不是链上状态；已改成 Keccak 确认的 `0x89ab3532` 并重采全量。

验证：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`；7 项通过，含 keccak selector allowlist、Multicall3 ABI、global pacing、429 raw retry、baseline/failed sample、initial challenge、OS lock。所有测试 artifact 位于外置 `test_runs/`。

建议二级验收后启动（不在本次启动）：

```sh
DATA='/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt'
nohup env PYTHONDONTWRITEBYTECODE=1 python3 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt/tools/onchain_research/gen_modt_watch.py' --manifest '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt/configs/onchain_research/gen_modt_manifest.json' --data-dir "$DATA" --interval 300 >> "$DATA/nohup.log" 2>&1 < /dev/null &
```

停止命令：`kill "$(cat '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/watch.pid')"`。按任务限制本次未启动常驻监视。
