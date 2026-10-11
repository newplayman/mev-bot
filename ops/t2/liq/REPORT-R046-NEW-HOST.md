[DONE] 新实盘机目标已切换；feed仍冻结，未连接feed/发送端点
- 今后一律18.188.1.151（ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151），不再访问旧3.18.104.246；历史证据保留旧机来源，不改写。
- 新机实际hostname ip-172-31-17-139，uptime约22min；只读SSH可达。
- 根只读核查own recorder/sidecar/runner活动进程=[]；FEED_FROZEN.json与旧probe reconciliation-root.json已迁移存在。
- 新机未发起官方feed连接，也未执行RPC/BR探测、签名或广播；旧PID不可当新机存活PID。
- feed-guard分支6ea9f29a仅核提交存在；尚未声称根审查/部署/验证，Rust sidecar内部重连必须一起核查。
- 门禁验收前首批/第二批feed探针继续暂停，不自动恢复录制、不做换IP试连。
- 无feed定时路径可继续；1f06ea2a空跑证据保留，但null块/CANCELLED接口阻断及真实预测缺失尚未解除。
- 后续发送需在新机重新核全部SHA/独立预飞/预算carry/nonce；旧nonce256与约0.063USD仅历史快照。
- 一级总交接已读相关机器/权限/feed条款：docs/onchain-research/HANDOFF_20261012_CN.md；本线交接目标已更新。
