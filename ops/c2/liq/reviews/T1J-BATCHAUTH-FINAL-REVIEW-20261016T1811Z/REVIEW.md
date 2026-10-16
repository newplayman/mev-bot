# T1J 审批量授权可贴终版 USER-AUTH-FINAL.txt（2026-10-16T18:11Z）——ACCEPT，可交用户本人在 t2-liq 贴

文件：ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt
SHA256：7d241507a03179e2（完整值见下方 sha256 行）

## 与 R7（79e4293f）逐段 diff：仅 2 处，均为措辞
1. 删除首行“…草稿（供一级审，NOT_READY，禁止现稿执行）”抬头（保留会使 t2 自核读到“禁止现稿执行”→永远 0 发送）。
2. 末段“此草稿/一级裁决…”改为“一级裁决…”，去掉自指。
其余全文逐字相同，额度/帽/熔断/路线/自闸条款未动。

## 关键条款复核（均与用户历次决定一致）
- 次数：≤20 笔真实套利，探针 0。提交开始即计次，UNKNOWN 也计，跨 UTC 日与进程退出不重置。
- 资金：单笔 gas 最坏成本 ≤1e14 wei；UTC 日 gas 帽固定 5e14 wei（取 min(5e14, R2 日帽 1e15)，不依赖 FX）；168h 累计 ≤2e15 wei；余额底线 4e14 wei。
- 熔断：连续回滚 10 或当日回滚实费 ≥3.9e14 wei 即停；status1 净亏一次停；UNKNOWN 一次停。
- 记账（用户 17:00Z 决定）：扩展账本 genesis 绑原生账本 SHA 与基线 next_nonce 320；每笔签前链上 latest=pending=扩展账本 next_nonce；原生 SHA 须不变；不追加任何 daily_proof。
- 路线：首轮仅纯 V3；含 V2 由 decoder fail-closed 拒绝且不计发送次数。
- 自闸（用户 18:00Z 决定）：FINAL-BINDINGS 以一级提交 ART 的“首轮批量逐 SHA 终审 ACCEPT”记录为唯一绑定源；t2 启动前按 commit 读取、实盘逐项核 SHA、核全部前置 PASS，任一不符即 0 发送；用户不需再贴第二次。
- 时限：本轮截止 2026-10-18T00:00:00Z；R2 窗口至 2026-10-21T19:38:20Z。

## 仍未满足的前置（贴出后不会立即发送）
实时候选通道重启、sender 最终版非作者独审+一级 A 审、实盘 readonly 到签前 PASS、POSTHOC 最近 20 条 ≥14/20、一级首轮终审记录。
7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e  ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt
