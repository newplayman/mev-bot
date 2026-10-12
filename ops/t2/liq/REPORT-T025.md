[DONE] T-025

- 新机：`ip-172-31-17-139`；部署暂存 `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/workspace`，最终 rehearsal root `/home/ubuntu/ohio_research/c020r2/output`；Unix socket 路径 70 B（<104）。
- 原 manifest SHA `92e693888fbb31aa197ecd7ada9693de4ab843b36b2bb5c1b7c13edd34058bb3`；执行候选 manifest SHA `a0691f89073d94a3b29498b9c2f80f48cd946b2504eee749115ccd5188d765f5`；34/34 文件/二进制逐项 SHA PASS，见 [SHA 明细](T025-SHA-CHECKS.tsv)。
- 输入 SHA：R028 模板 `82c6ed01883f025b647e34a424bf2545028d9b1618c567984717d230944a2fbf`；registry `407f9c8c47bbe571d19c809ec98f76c24931056777bf836b03ed48667f140a1f`；target evidence `f3c8a8a82bb34feeb0e36721aaf89aa4932dfadc6f737ab95dca1785d655d1bb`；golden fixture `8ada22ada9ee381e85bd15389e2e67d93c1f5b1ddc943c8955802e9ccf00bf8a`。
- C028 生成器 SHA `2840f2cfaec58d227c35e70c94b6d35770c13fc6902ac45aace34f9c273771e2`；生成配置 SHA `a8d4897558febf956bfe2359ca3dca779dc37bfb26037141efd25efaed0a3eb2`；feed/rh_official/0 ms/20、EOA 零值自转账、$1/$3/1800 s、nonce 256；凭证只用引用。
- stage-budget PASS：当日 `$0`、累计 `$0.0627742242384663010`；只读 RPC preflight PASS（pending/latest=256/256，chainId 4663，key_opened=false）；共享 journal 前后 SHA 相同 `1587022bee2d5189e8a3b12a7d9da6688b2d77a76686b50284658ed00bece00c`。
- runtime 使用长录制同一 venv，`PYTHONPATH=暂存 workspace`、`PYTHONDONTWRITEBYTECODE=1`、`RUST_FEED_URL` 已设；`--rehearse` 将 sidecar feed 指向本机 loopback。下表为真实 rehearsal 输出；所有 29 个 gate PASS（同类 SHA 子闸合并展示，逐项见 TSV）。

| 闸门 | 期望 | 实际 | 结果 |
|---|---|---|---|
| 候选与 V2 文件 SHA | manifest 全匹配 | 28/28 PASS | PASS |
| runner 与同树 r011/funds_path/runpack | 4 个 SHA 匹配 | 4/4 PASS | PASS |
| R040 现场 SHA | `4e935986…c5bb25` | 同左 | PASS |
| stage-budget | PASS | PASS；当日 0、累计 0.0627742 USD | PASS |
| C028 batch1 配置 | feed/rh_official/0 ms/20 | 匹配 | PASS |
| feed 锁/进程闸 | 暂存可用、无冲突 | loopback only | PASS |
| 主机包管理闸 | PASS | PASS | PASS |
| PROBE_STOP/预算/journal | 无 STOP、预算通过、journal 合法 | PASS | PASS |
| 10 个 V2/运行时依赖子闸 | SHA 匹配 | 10/10 PASS | PASS |
| R040 sidecar 启动 | accepted SHA | PASS | PASS |
| feed source | 单连接 | 1 个本机 mock 连接 | PASS |
| 每批主机包管理闸 | PASS | PASS | PASS |
| 每批 STOP/预算/journal | PASS | PASS | PASS |
| rh_official nonce | pending=latest=256 | 256/256 | PASS |
| canonical/rh_official 预飞 | 只读、key_closed | chainId 4663；key_opened=false | PASS |
| 目标池/selector evidence | 与 C028 config 绑定 | schema/hash 校验通过 | PASS |
| ARM sequence cutoff | golden 事件已入队 | seq 0 | PASS |
| PRE_ARM_DRAIN | 清除 cutoff 前队列 | drained=1 | PASS |
| 预飞/证据/nonce/预算绑定 | 全通过 | `R011CProductionAdapter` + `ReadOnlyR028Journal` | PASS |
| 执行边界 | execute 未调用 | stopped before `execute_fund_subrun` | PASS |
| 共享 journal | SHA 不变 | 同上 SHA | PASS |

- 失败→修复→重跑：暂存包先后缺 `feed_recorder.py`、`r029_offline_decoder.py`、Keccak fallback；已纳入 runtime SHA pins 与 manifest。系统 Python 缺 `eth_account`，改用长录制实际 venv；失败留下的旧 socket 未删除，最终改用新短路径 root。
- 回归：`python3 -m pytest -q ops/c2/liq/tests/test_c020_controller.py` → `33 passed`；controller SHA `112e91270a179a592d580012505a1eb962ab2ee646ba4f568707e191946240e6`。
- 收尾：状态 `REHEARSAL_READY`，mock feed 外网=false；只读 RPC 已执行，key_opened/signing/broadcast=false，sender=UNARMED；未连接官方 feed、未加载 key、未签名、未发送、未停录制。真实钱包锁/C006 抢锁和真实官方 feed 连接未在 rehearse 覆盖；长录制 PID 1137834、1137836 仍在运行。
