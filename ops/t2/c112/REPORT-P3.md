[BLOCKED] P3 fork 彩排脚本已交付，待 c2 提供本地 fork 代理并运行链上步骤

## 交付物

- `tools/base_liq/sender/fork_rehearsal.py`：实现 Anvil Base fork 启停、默认 Anvil 测试账户、`deploy_s1.py` 预检 SHA 输出与钉死、部署后校验、S1 idx128 发送、receipt/利润断言、`reconcile_daily.py` 对账，以及 LIVE_STOP、累计净亏、余额不足三类停机检查。
- `tools/base_liq/sender/RUN_P3_CN.md`：运行要求与命令。Anvil 退出使用 SIGINT 并等待最多 60 秒。
- `deploy_s1.py` 预检模式现在在无预置 pin 时输出源码、creation、runtime 三个哈希；部署模式要求三项 pin 均与当前源码/字节码匹配。
- `sender.py` 将回执写入 `results.jsonl` 供每日对账；累计净亏达到 $10 时写 `circuit_breaker.json` 和事件，后续循环 fail closed。

## 本地验证与阻塞证据

- `forge build`：exit 0。
- `deploy_s1.py` 无广播预检：exit 0，`b5_ancestor=true`；source SHA-256 `53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4`，creation SHA-256 `5a09e654ffa25f5210e229937831b44d0734d843e2832b487b488301546d4629`，runtime SHA-256 `f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532`。
- 执行 `python3 tools/base_liq/sender/fork_rehearsal.py` 输出 `{"anvil_started": false, "mainnet_broadcast": false, "reason": "BASE_FORK_URL is unset", "status": "BLOCKED"}`，退出码 2。当前环境没有 c2 的本地 counting proxy，未启动 Anvil fork、未部署、未发送；三条停机的链上原文证据因此尚未产生，需 c2 在提供 `BASE_FORK_URL` 后运行脚本并回传 stdout JSON。
- sender 非 Anvil 广播单测：29/29 PASS；research 单测：17/17 PASS；相关 Python 文件 `py_compile` 通过，`git diff --check` 通过。
- 净亏 latch 离线 smoke：累计净值 -$10 时写入 circuit breaker 并抛出停止信号。

## 范围说明

彩排仅将 RPC 配置到本机 Anvil。为按规格走历史 idx128 sender 集成路径，脚本的抵押品审核、repay 与深度字段明确是本地测试 fixture，不代表该市场已经通过 S1 §7 主网审核；S0 对照也是测试记录。停机 fork 场景使用 Anvil 本地状态和测试账户，不触碰主网私钥或广播。
