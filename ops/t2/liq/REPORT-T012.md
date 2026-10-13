[BLOCKED] C027 续3：Ohio SSH 连接关闭，远端 SHA 与开批闸门无法复核

- 时间：2026-10-12 14:24Z；工作区可读写，分支 tip `c451ecf7`。本报告只记录 C027，不触碰工作树中其他改动。
- 用户本轮授权只把 controller config 的 `sidecar_binary` 改到 recorder-pack 下已审的 `r040-rust-feed`，SHA 必须等于 `4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25`；其余参数/步骤不变。长录制本轮不重启。
- 尝试只读连接 `ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@3.18.104.246 ...`，实际输出：`Connection closed by 3.18.104.246 port 22`。因此未从远端验证 sidecar/config/fund-config/ledger SHA，也未复核 C109、watcher、feed guard、钱包锁、PROBE_STOP、C006、链上 nonce 或 balance。
- fail-stop：未改远端配置；未运行 verify-only 或 stage-budget；未启动 feed/控制器；未签名、广播或发送；批次未开始，没有 batch-end 时间。长录制维持先前停止状态，未重启。
- 先前 14:17Z 记录只证明当时 accepted sidecar SHA 存在于 recorder-pack，以及当时预读 nonce 256、stage-budget PASS；不替代本次新鲜远端校验。
- 下一步阻塞条件：SSH 可用后，在同一获批连接中先精确核对 accepted sidecar SHA 与所有批前闸门；只有全部通过才允许单次继续 C027。任一不匹配即停。不得把本报告当作 C027 完成。
