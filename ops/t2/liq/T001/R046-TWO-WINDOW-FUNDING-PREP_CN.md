# R-046 双批次资金路径离线准备

状态：代码候选供根线 review；本文件不启动 live runner、feed 或资金操作。

## 批次和判据

- IMMEDIATE：根线审完 diff/SHA、zero-send preflight PASS、预算与 single-feed gate PASS 后立即跑首批 50 笔，`rh_official` / `blockrazor_us` 各 25；不等待旧 02Z 时段。此 worker 不执行这些 live 条件。
- MARKET：2026-10-12 14:00–19:00 UTC 再跑 50 笔，各 route 25；必须沿用已核验 IMMEDIATE journal 后续写出的 carry。两批累计目标各 route 50、总计 100，旧预算历史不清零。
- treatment A 请求延迟 0 ms，B 请求延迟 8 ms。每 route/batch 25 笔，IMMEDIATE 为 official A/B=13/12、BlockRazor=12/13；MARKET 反转分配，因此每 route 跨批各 25 个 A 和 25 个 B。nonce-route-group 由 seed 唯一计划并落盘 requested/actual monotonic 时间；任意错配为 UNKNOWN。
- 开始间隔最少 6 s（高于5s门槛并保留 BlockRazor 6s）；批次最多 50 笔/600s、supervisor 660s。预签名 TTL 60s；热路径不新增 RPC；UNKNOWN 停止、不重试、不释放 nonce，journal 追加并对账。
- 每批需至少 25 个来自 canonical receipt logs 的不同 Swap 区块。selector proxy、NO_SWAP、缺失 receipt 不计。IMMEDIATE 单批结果可独立 PASS；累计判定须两批各完整50、路由/分组身份校验通过，否则显式 DEGENERATE 或 UNKNOWN 并排除总判。
- 金额上限沿用每 UTC 日 $1、累计 $3；零 value、empty calldata；仅既定 EOA 与 accepted runner runtime key-file reference。负结果可接受、甚至预期；结论需由实测字段与判据变量生成。

## Ohio 独立只读预飞

- Ohio 使用既有官方 RPC 与获批 canonical RPC 独立读取 chain、latest/pending nonce、余额及区块费用；比较两源字段并执行既有 freshness、预算、nonce、chainId=4663、唯一 feed slot 检查。preflight `key_opened=false`；全部 PASS 前不载入 runner signer。
- amd-mi50 的 `127.0.0.1:8547` 与共享研究 lease 只适用于该研究主机 RPC 工作，不适用于 Ohio。Ohio runner、refresh preflight 与 controller 不调用该本地 head gate。
- preflight/reconcile 继续只读；任一源 UNKNOWN、两源差异、超时、nonce/预算/feed gate 失败均停止，不重试发送、不释放 nonce。

## 恢复和交付边界

- IMMEDIATE 在 pause 前装好 signal handler；只校验后 SIGINT 既有 R-046 recorder PID；有限等待 recorder/全部 sidecar 与本任务 process group 退出、lock 空闲且 feed connection=0 后，预算/journal reconcile，再按同一绝对 recorder deadline 的剩余时间只恢复一次。MARKET 不暂停 recorder，先确认 lock 空闲/无既存 feed。缺证据即阻止启动。
- Ohio 只读查询记录旧 recorder PID 1086049 / child 1200405 仍存活，故不能把当时的 lock-free 样本当作当前启动许可。本 worker 没有发信号或恢复服务。
- Rust/sidecar 未修改，复用接受 SHA `d57e712f…906ae`；无 Cargo build。包审核须核对完整 runner/controller/config/mode SHA、旧 binary SHA、budget carry/source SHA 与实测 PID/lock/feed 证据。未做发包、preflight、live、资金或 feed 操作。
- 同 trigger/same-pool/profit-tier/k=0 属事后对手分析，不是 probe 的 route 前置条件；probe 按随机种子每 nonce 单 route。结果独立输出 `posthoc_opponent_analysis`；当前样本没有利润档字段时状态为 `UNKNOWN`，不改写 probe coverage verdict。
