[BLOCKED] T-023：nonce 256 reconcile 已完成；部署前 runner SHA 绑定冲突，batch1 未启动

- 本地授权 SHA 全匹配：controller `e79dd69d…`、runner `f3738b21…`、transport `2d8a3f4d…`、funds_path `d85b8ccf…`、runpack `4085c721…`、reconcile `da827ee4…`、manifest `46222008…`。
- Step 1 使用 C033c CLI 完成，只读查询后 append-only 写入 `RECONCILED_NOT_ONCHAIN`：rh_official / Alchemy transaction 与 receipt 均 null；pending/latest 均 256；SEND_START 年龄 7818.85 s；录制 SHA `4badf470…`、2598 行、0 命中、最大间隔 0.296085 s。journal 终态已复核。
- Step 2 部署前发现授权版本内绑定不一致：controller `e79dd69d…` 的 `ACCEPTED_RUNNER_SHA256` 固定为 `99f9b550…`，manifest `runner_sha256_required` 也为 `99f9b550…`；本轮授权 runner 是 `f3738b21…`。`verify_accepted_runner()` 会拒绝该 runner，ProductionBackend 预飞无法通过。
- 按“不符即停”未部署代码、未运行 stage-budget 或 ProductionBackend 预飞、未停长录制、未激活 batch1、未签名或发送。仅 reconcile CLI 代码副本放在目标机 `/tmp/c033-reconcile-c020-nonce256` 执行 step 1。
- 目标机 `ip-172-31-17-139` 长录制仍运行，PID `1137834/1137836`。继续需审核一组相互匹配的 controller / runner / manifest SHA；本轮不自行修改已授权代码或 manifest。
