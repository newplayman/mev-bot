[BLOCKED] C027 续6：canonical 预飞失败；按授权恢复 24 h 长录制

- 时间/主机：2026-10-12 UTC，新机 `18.188.1.151` / `ip-172-31-17-139`；没有连接已删除旧机。初次 SSH 默认身份拒绝，改用授权 `~/.ssh/aws-rh.pem` 后验证成功。
- 14:42Z fresh preflight proof 原为 PASS（chainId 4663、nonce latest/pending 256、`key_opened=false`）；其后重新运行 accepted `r046_refresh_preflight.py`，返回 `approved_canonical_endpoint_or_auth_invalid`。新预飞未通过，故没有 C020 `--activate`。没有签名/广播/资金调用；未获取本轮最新 nonce。
- Controller `6c0621dc…9ebb4`、runtime `95d2f868…0838c`、batch1 config `d698ca19…9068b`、immutable runner `99f9b550…b25ef`、root-launch `9cba48e7…1ec9`、sidecar `4e935986…8bb25` 的 SHA 均匹配。stage budget proof `0b60f36a…8279b6` PASS，coverage complete，today `$0`、累计 `$0.0627742242384663010`。
- 批前事实：PROBE_STOP/FEED_FROZEN absent；预测文件 0 B / inode 2895564；C006 pending/plans/attempts 均空；probe-wallet/feed lock 空闲，无 C020/sidecar 进程。Feed guard 未封禁，实际 tag `robinhood-chain-sequencer-feed` 可连接、无活跃 lease、2/6 次。
- 按用户续6失败分支，经精确 feed tag guard、锁和 stop-marker 检查后，14:48:04Z 启动 accepted `root-launch.py`，参数按原 launcher：recorder-pack 下 runtime、r040 binary、R041 registry、86400 秒。wrapper/runtime/sidecar PID `1014095/1014101/1014104`；guard 当前记录 1 个活跃 lease、3/6 次。新录制文件 `/home/ubuntu/ohio_research/r046-longrec-c027-fallback-20261012T1445Z/run/feed-20261012T14-0000.jsonl.gz` 已生成（297619 B）；runtime 与 sidecar 存活。
- C020 batch1 本轮未开始，按指令延期至明天。无触发/发送/结算/gas 数据；不报告为 `[DONE] C027`。
