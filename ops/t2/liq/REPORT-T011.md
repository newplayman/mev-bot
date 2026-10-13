[BLOCKED] T011 C027 续2：预算与批前互斥检查通过，激活尝试在 feed 前失败

- 用户授权 stage-budget 按 09:35Z 方式重跑一次；从 runner `src` 根目录、同 `PYTHONPATH` 调用后 PASS。今日 `$0`、累计 `$0.0627742242384663010`；proof SHA `0b60f36aa20954d5ca878c8727800db83f33298d320cb2a27aab32a6908279b6`，共享 ledger SHA `c083e47e5f247705eb9f69a109da7eac32ae5ded0205b9903f10dd34f00423c3`。
- 批前：c109 0 B，watcher pending/plans/attempts=0；Mac supervisor/mirror/bridge 停止；PROBE_STOP/FEED_FROZEN absent。nonce latest=pending=256，chainId=4663。无输入按一级 14:10Z 裁决视作 C006 不续期。
- SIGTERM PID 619499 后 sidecar 942823 退出，feed/wallet lock 释放。RH feed guard 未封禁，1/6 attempts；其他 :443 sockets 已核实属于 Tailscale、Base S0 observer 和 Base shadow observer。
- 14:17:06Z 单次 C020 `--activate` 在连接 feed 前失败：root controller config 指向不存在的 `trigger-pack/r040-rust-feed`；同 SHA 二进制实际位于 `recorder-pack/r040-rust-feed`。按失败即停，未修配置或重试。
- 无 feed 连接、signer load、签名、广播或 batch；journal 91 行 SHA 未变，nonce 预读 256。长录制仍停止，记录间隙未闭合；批次结束时间/触发数/发送数/结算数/gas 均 N/A。
- 完整证据见 `REPORT-C027.md` 与 `REPORT-C027-PREFLIGHT.md`。本次 `[BLOCKED]` notify c2-liq 后核对 `/Volumes/My Passport/Local-Migrations/codex-t2/logs/events.jsonl`。
- 继续条件：一级修正并审查 sidecar 路径；随后恢复 24 h 长录制，再按当时有效授权重做完整预飞。
