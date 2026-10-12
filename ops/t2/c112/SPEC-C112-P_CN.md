# SPEC C112-P：Base 零值自转账探针（测我方反应块数 R）

- 批准：用户经一级于 2026-10-12 批准。日 gas ≤$1、累计 ≤$5。注资由用户本人向探针地址转 ≤$5 的 Base ETH。
- 派发：c2-gen。执行：codex t2-c112。

## 目标
测量"看到信号 → 发出交易 → 上链"相差几个块（R），以及落在哪个 flashblock，分两个信号通道各 20 笔：
- **FB 通道**：收到块 N 的第 i 个 flashblock 后立即发送。i 要覆盖 0–10，每档约 2 笔。
- **NH 通道**：收到块 N 的 newHeads 后立即发送。
对每笔记录：信号块 N、信号 flashblock 序号 i、信号收到时刻（ns）、签名完成时刻、发送请求返回时刻、上链块 M、块内 tx_index、上链所在的 flashblock 序号（通过 flashblocks 流中出现该 tx hash 的那个 index 确定）、gas 用量、L1 费、总费用。由此得到 R = M − N。

## 部署
- 主机：新实盘机 `ubuntu@18.188.1.151`（`ssh -i ~/.ssh/aws-rh.pem`），目录 `~/base/c112p/`。只在 `~/base/` 下工作，不碰其它目录和进程。
- 运行时：Python 3 + 最少依赖（websockets、eth-account 或等价库），装在 `~/base/c112p/venv`。flashblocks 用 brotli 解码；python brotli 模块不可用时，经 ctypes 调系统 `libbrotlidec.so.1`（参考实现：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/d/c112d_probe_r2.py` 的 `brotli_dec`）。
- 端点：
  - flashblocks：`wss://mainnet.flashblocks.base.org/ws`，1 条连接。
  - newHeads：`wss://base-rpc.publicnode.com`，1 条连接。
  - 发送与收据：`https://mainnet.base.org`；`https://mainnet-preconf.base.org` 只在验证可用后才作备选。

## 程序结构（代码在 `tools/base_liq/probe/`）
1. `keygen.py`：在目标机生成新 EOA，私钥写入 `~/base/secrets/probe_key`，先 umask 077，再 chmod 600。**只打印地址**；文件已存在则拒绝覆盖。
2. `preflight.py`：只读检查，任何一项 UNKNOWN 或失败都以非零退出：
   - chain_id = 8453；
   - 探针地址余额 > 0，且足够跑 40 笔（按当前 baseFee 加 L1 费估算）；
   - nonce 可读；
   - 两条 WS 能连上并在 10 s 内收到数据；
   - 停止开关文件 `~/base/c112p/PROBE_STOP` **不存在**；
   - 费用账本可写。
3. `probe.py`：
   - 交易：type-2 交易，to = from，value = 0，data 为空，gas = 21000；maxPriorityFee 取固定小值（默认 0.001 gwei，可配置），maxFee = 2 × baseFee + priority。
   - 同一时刻最多 1 笔在途：上一笔上链或超时（30 s）后才发下一笔。两笔间隔 ≥10 s。
   - 每笔发送前：检查停止开关文件；从费用账本（`fees.jsonl`，按收据算实际费用）累计今日和总计，若加上本笔预估会超过日 $1 或总 $5，就停止。ETH 价用启动时 `-eth-usd` 参数，或保守取 $5,000。
   - 发生 4xx / 429、nonce 冲突、上链超时、余额不足、任何未预期状态，都立即停止并写原因。
   - 输出：`results.jsonl`（每笔一行，字段见"目标"）、`fees.jsonl`、`events.jsonl`、`summary.json`。summary 按通道和信号 flashblock 序号 i 给出 R 的分布、上链 flashblock 序号分布、发送请求返回耗时分布。
4. `run_probe.sh`：nohup 启动，`nice -n 10`，日志写在目录内。参数 `--channel fb|nh --n 20`。

## 测试（在 Mac 上，不连主网）
- 单元测试：交易构造（value=0、to=from、chain_id=8453），费用上限逻辑，停止开关，flashblock 消息解码（用 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/d/` 下的样本或自造的 brotli 样本）。
- 对 anvil 做端到端冒烟：`anvil --chain-id 8453`，用 anvil 的测试账户和 mock 的信号源跑 3 笔。

## 交付
- REPORT-P1：代码与测试结果（不含主网），写明在目标机上的部署和运行命令。若沙箱无网络或无法 SSH，标 `[BLOCKED]`，由 c2-gen 部署。
- 主网运行顺序：keygen → 报地址给 c2-gen（地址经 c2 → 一级 → 用户，由用户注资）→ 余额到账后 preflight → FB 20 笔 → NH 20 笔 → REPORT-P2（只放 summary 数字）。
