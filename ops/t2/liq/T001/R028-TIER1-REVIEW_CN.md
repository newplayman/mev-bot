# R028 trigger runner 一级审查（8b5f86c6，runner d390ca3c…）— NOT READY

整体：安全骨架可以接受（显式 live、runner SHA 校验、预飞 proof、只用探针 EOA、出现 UNKNOWN 即停）。但按现在的设计，**测不出我们想要的东西**，而且在 RH 上第一笔就可能停机。

## 阻断
- **B1 触发路径不在进程内（L88-113）**：靠轮询 JSONL 文件（每 50 ms、每次重新 open），光这一步就加 0–50 ms 延迟，远超竞争者的反应时间，测出来的“我方延迟”主要是轮询间隔。改为：feed 读取、触发识别、发送放在**同一进程**；或通过阻塞的 pipe/UDS 传事件，不允许文件轮询。recv→send 用同一进程的 monotonic_ns 计时。
- **B2 触发识别不能等回执（L78 receipt_log_verified）**：feed 里看到的已经是排好序的交易，触发必须在 recv 当下就从 calldata 判定（路由器/池地址 + swap 选择器）。只允许 `calldata_verified`；回执验证留作事后核对，不能放在触发路径上。
- **B3 gas 写死成 config.gas_limit=21000（L162）**：没有沿用 R011C 的 B1 做法（estimateGas + margin，上限是 hard cap）。L1 分量 >0 时交易会被拒，触发停机。每次签名前（或每 N 次）都要用 estimateGas+margin。
- **B4 无触发≠UNKNOWN（L386-390）**：已签名但未发出的交易，超时后不得标记 UNKNOWN 或保留 nonce。应记为 `NOT_SENT_DISCARDED`，丢弃 raw，继续等待，直到整个 run 截止。非目标池事件要跳过，不能抛异常（L391）。
- **B5 我方 Δseq 永远测不到（L342-359）**：我方的零值自转账不是 pool swap，进不了规范化流，所以 `our_seq` 恒为 None。位置改用 canonical 回执测量：触发交易、我方交易、首个同池 backrun 三者的 (block, tx_index)。feed seq 有就记，没有也不影响。
- **B6 journal 与预算**：R028 要用**独立的 journal 文件**。每条记录加 UTC 时间戳，按自然日汇总 SETTLED 花费，执行“日 ≤$1、到 10/16 累计 ≤$3”的上限。不要沿用 R011C 每路 ≤20 的样本上限：BR 已用 13，+20 必然被拒。R028 的上限另设为每 run ≤20 次触发、每天 ≤100 次触发。

## 次要
- 每次触发都新建 ThreadPoolExecutor（L284），改为预先建好；send 前的 prepare_send 调用了两次，可以合并。
- 竞争者定义“同池后续第一笔”只是近似，报告里保留这一标注即可。

## 下一步
luna medium 按 B1–B6 返修，限时 40 min，交 diff 给一级审。阶段 2 的 feed 测量照常进行；阶段 3 和阶段 2 不得同时占用 feed 连接。
