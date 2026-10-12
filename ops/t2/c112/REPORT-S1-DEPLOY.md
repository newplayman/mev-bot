[BLOCKED] S1-DEPLOY：无广播预检通过，但当前环境缺少授权热钱包运行条件，未向 Base 主网广播。

## 已完成核验

- 按 `ops/c2/gen/P3_FORK_REHEARSAL_PASS.json` pins 运行 deploy_s1 无广播预检，输出 `status=preflight_only`、`broadcast=false`、`b5_ancestor=true`。
- 三项哈希与 pins 完全一致：源码 `53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4`；创建字节码 `5a09e654ffa25f5210e229937831b44d0734d843e2832b487b488301546d4629`；运行时字节码 `f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532`。

## 阻塞条件

- 当前执行主机为 `Mac-mini.local`；配置中的 `live_host_id` 为 `TBD_TIER1`，与当前主机不匹配。
- `s1_config.live.json` 配置 `live=false`，而 `deploy_s1.py` 的主网部署分支调用 `validate_live_config`，要求 `live=true`。未改动该配置，遵守本次“LIVE 保持 false”。
- 配置引用的热钱包 key 文件在当前环境不存在；因此无法在广播前验证签名账户与指定 owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3` 一致。没有访问或读取任何私钥。
- `prelaunch_check.py` 依赖已部署合约地址，部署未发生，故未运行。

## 交接

请在持有授权热钱包文件、`live_host_id` 正确且 LIVE 保持 false 的部署主机上，由一级提供仅部署用的安全配置/闸门后重跑。当前 P3 PASS 中的 owner 是 Anvil 测试账户，不能作为本次热钱包 owner 证据。
