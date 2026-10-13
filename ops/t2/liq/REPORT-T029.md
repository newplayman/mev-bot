[DONE] T-029 C034 暂存同步与 rehearsal

- 新机 `18.188.1.151`，复用 T-025 workspace `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/workspace`；复制 C034 controller、runner、generator、manifest 及同步用的 controller template，逐文件 SHA 全匹配。详见 [SHA 表](T029-SHA-CHECKS.tsv)。
- 新配置在 T-025 workspace 的独立 `output/t029/` 下：live controller config SHA `fd6f9f9b3949226baadb4398dbe459a42d83d83c8c316500683a1c380daa2e39`；generator 输出 fund config SHA `25c02b44abbdeeca70f51248454cd9f812e4b6587f4cb0053aa67cb06c80f1f7`。参数 feed / `rh_official` / 0 ms / 20 / nonce 257 / 日 `$1` / 累计 `$3` / 1800 s；认证仅文件引用。新鲜 Coinbase ETH-USD 只读 quote 时间 `20:50:59.810Z`，SHA `1c63d809…dbeefa38`。
- 首次 rehearsal 在 feed lock 闸因 socket 路径 106 B 停止，sidecar 未启动；改用同 workspace 的 `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/t029` 短 root（socket 90 B）后重跑成功。无代码或接受 SHA 变更。
- 最终状态 `REHEARSAL_READY`，30/30 gates PASS（T-027 原 29 闸 + C034 路由闸）；20/20 逐笔 `authorized=dispatch=rh_official` PASS。完整 [闸表](T029-GATES.tsv)、[逐笔路由表](T029-ROUTES.tsv)。
- 只读预飞 `chainId=4663`、nonce `257/257`、`key_opened=false`；stage-budget PASS（今日 `$0`、累计 `$0.0627742242384663010`）；shared journal SHA 前后不变 `83fe87685132ba94a9604ee7444be5e01bb7ef9b6aea72231fdbc4168d10d05f`。rehearsal 显示 `external_feed_network=false`、`signing=false`、`broadcast=false`，停在 `execute_fund_subrun` 前。
- C034 controller 的一个 gate 文案仍写“nonce 256 available”，但本轮生成配置与只读预飞均为 257，实际校验 PASS；这是日志期望文字过期，不影响 nonce/config 校验。C034 指定 SHA 未改，已原样记录。
- 未激活、未停录制、未加载交易 key、未签名或发送；RH feed 使用本机 loopback mock。长录制 R040 仍为 1 个进程；同一 gzip 文件 5 秒内由 15,668,857 增至 15,743,040 bytes，确认持续写入。
