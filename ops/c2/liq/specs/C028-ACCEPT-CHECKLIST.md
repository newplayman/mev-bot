# C028（C020 batch1 专用资金配置生成器）c2 验收清单

依据：INBOX「C027 预飞阻塞 → 用户决定今天补（13:17Z）」+「用户已授权（12:24Z）」；REPORT-C027-PREFLIGHT.md。
对照基准：09:36Z 批 1 实际所用 `c020-r4-20261012T0818Z/{controller-config-batch1-20261012T0936Z.json,fund-config.json}`（c2 13:2xZ 只读抽取，密钥路径未展开）。

## 生成器只写不执行；c2 跑测试 + 离线生成一份样例（假 key 路径 / 假 RPC）逐字段比对
| 字段 | 必须值 / 规则 |
|---|---|
| chain_id | 4663 |
| eoa | 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A（探针 EOA，tx 零值自转账 to=eoa、value=0） |
| key_file / auth.path | 只写路径引用，生成器与测试不读其内容；日志、报告不得打印 |
| starting_nonce | 生成时从链上 pending/latest 读取，两者必须相等（当前 256）；**不得硬编码** |
| gas_limit / gas_hard_limit / max_fee_gwei / priority | 与基准一致：21000 / 60000 / 0.05 / 0.001（如有改动须说明理由） |
| budget_usd | 1（日）；与 C006 共用账本 `shared_budget_ledger_path`，10/16 前累计 ≤$3，生成前要重算并 PASS |
| eth_usd | Coinbase 原始证据 + sha，age ≤3600 s，并有上界 |
| trigger_source | `feed`（**不得是 timed**；timed_* 字段若存在必须是惰性的，不被读取） |
| route_arms | `['rh_official']`，只有这一个 |
| delay_arms_ms / extra_delay_ms | `[0]` / 0 |
| max_triggers / batch n | 20 / 20 |
| run_timeout_seconds / batch_deadline_seconds | 1800 / 1800 |
| target_pool / candidate_pools / trusted_router_selectors | 由 evidence（f3c8a8a8…）和 registry（407f9c8c…）推导并核 SHA，与基准逐项相同（5 池 / 17 路由） |
| runner_sha256 | 99f9b550…（不可变 runner） |
| sidecar_sha256 | 4e935986… |
| controller / runtime | 6c0621dc… / 95d2f868…（de4b4879） |
| wallet_lock_path / feed_lock_path / probe_stop_stat_path | 与 C006 共锁；PROBE_STOP 只读 stat |
| execution_enabled | 生成器默认产出 false 或由激活步骤显式置 true；不允许静默为 true |

## 闸门与测试
- 生成器输入缺任一必需项（eth_usd 过期、链上 nonce 读取失败、SHA 不符、ledger 超额）→ 非零退出，不写文件（fail-closed），有测试覆盖。
- 正例：用 golden 输入（基准 evidence / registry / template 只读副本）生成，与基准逐字段相同（允许的差异只有时间戳、nonce、eth_usd、路径）。
- 不得修改或复用 `make_timed_config.py`（C006 timed 专用）。
- c2 复跑：生成器测试 + `test_c020_controller.py` + `test_c024b_import_failrate.py` 全过。
- 产出 `[DONE]` 报一级时附：生成器 sha256、测试尾行、样例配置与基准的差异表。
