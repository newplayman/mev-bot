[BLOCKED] T-032 C020 batch1 v2 执行前核验

## 结果

依用户授权步骤①进行只读检查后发现 live controller config 未绑定生产锁，批次执行停止。未读取 nonce、未重跑 rehearsal、未停止长录制、未激活 controller、未连接 feed、未签名或发送交易。

## 核验

远端主机：`18.188.1.151`（只读 SSH）

| 检查项 | 期望 | 实际 | 结果 |
|---|---|---|---|
| live controller config SHA-256 | `53f6ab8a1c0a2931` 前缀 | `53f6ab8a1c0a293146d0c17e1f201187e17b31b2e8952bece142df26405e2db7` | PASS |
| `feed_lock_path` | 生产 `liq-feed.lock` | `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/output/t031/feed.lock` | FAIL |
| `wallet_lock_path` | 生产 `probe-wallet.lock` | `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/output/t031/wallet.lock` | FAIL |
| `fund_config_path` | 授权 fund config | `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/output/t031/fund-config-batch1.json` | 路径与 T-031 记录一致；步骤①整体仍 FAIL |

远端命令仅打印配置 SHA 和上述非凭证路径字段；没有输出配置中的凭证或秘密字段。

## 停止原因与后续

授权要求 live config 绑定生产锁，且任一检查不符即停止。当前固定 SHA 的配置仍绑定 T-031 暂存锁，因此不能拿该文件作为生产激活配置。需要重新生成并审查绑定生产锁的配置及其 SHA 后，才能重新执行步骤①；本报告未修改远端文件或配置。
