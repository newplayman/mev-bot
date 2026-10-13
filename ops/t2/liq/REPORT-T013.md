[BLOCKED] C027 续4：sidecar 启动失败，batch1 未进入资金子运行

- 时间：2026-10-12 14:33Z；新机 `18.188.1.151` 主机名核实为 `ip-172-31-17-139`。旧机 `3.18.104.246` 未连接。
- `recorder-pack/r040-rust-feed` SHA256 与已审值一致：`4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25`。只改 controller config 的 `sidecar_binary`；配置 SHA `b7e104be…` → `d698ca19…`，断言其他 JSON 字段不变，mode 0600。
- 远端 `--verify-only` PASS：batch1 20 笔 `rh_official`、0 ms；网络/密钥/签名/广播 false。immutable R028 只读预飞 PASS：runner SHA `99f9b550…`、chainId 4663、latest/pending nonce 256/256、`rh_official` PASS、`key_opened=false`；proof SHA `07958af2ecb2d61b06ada6b8d8e1671c322e3873df2e7266e75f8c6bb72da665`。
- 启动前闸门：stage-budget proof PASS（SHA `0b60f36a…`），今日 `$0`、累计 `$0.0627742242384663010`；C006 watcher pending/plans/attempts 空，c109 预测文件 0 B；Mac mirror/bridge 本机未运行；PROBE_STOP、FEED_FROZEN absent；feed/wallet lock 空闲；feed guard 未封禁，1/6 attempts，0 failures；共享 journal 91 行、SHA `982a5ae4…`。
- 唯一一次 `--activate` 于 14:32:59Z 启动，14:33:13Z 退出。失败在 `start_single_feed_and_recorder()`：`RuntimeError: sidecar startup failed: 1; Error: NotPresent`。未进入资金子运行；无签名、广播、触发、发送或结算。
- 收尾只读核验：无 C020/runtime/sidecar 进程，feed lock FREE；journal 91 行且 SHA 未变；feed guard banned=null、attempts 2/6、consecutive failures=1、backoff 300s、无 live lease。长录制未重起。
- 按 fail-stop 不再重试。C027 无 batch start/end，触发/发送/结算/gas N/A；本报告不是 `[DONE] C027`。详情同步至 `REPORT-C027.md`。
