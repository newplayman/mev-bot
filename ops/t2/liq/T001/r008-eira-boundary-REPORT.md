[DONE] R008 EIRA 条件发送边界评估与离线原型完成；C3 production 仍 NOT_READY

- Branch `liq/r008-eira-boundary`，base `45e00f4878690257b229e816fe9311755a173ed3`，实现提交 `76983cc9f663f5badb91c738767c274c32944740`。
- 交付：`R008-EIRA-SEND-BOUNDARY.md`、`eira_conditional_prototype.py`、`test_liq_wsnet_eira_conditional_prototype.py`。
- 源码复核修正：geth@`260bc5dc` RPC handler 不检查 current head；Nitro@`ccc5c828` 入队 options，候选块 `PreTxFilter(header.Time)` 再校验。因此通用上游可提前接收后尝试进首个满足 S0 的候选块；Eira/RH 现场实现仍 UNKNOWN，排序与及时包含无保证。独立链路报告见根树 `ops/t2/liq/T001/r008-independent-REVIEW.md`。
- 秒量化采用 inward rounding：min=ceil(S0_ns/1e9)，max=floor(planmax_ns/1e9)；无有效整秒窗口 fail closed。当前 builder 的 latest-head≥S0 gate 是保守旁路限制，必然错过首个 S0 候选块；它不支持争首块，未接主树代码。
- 原 due→due+250ms、STOP/expiry/clock/quote/source/approval/nonce/budget 门不放宽；具体 C3 route 接线需独立批准与复核。
- `-32006`、`-32000`、所有未识别响应和 `-32005` 一律不重发、不当 canonical FAIL；UNKNOWN 必须保留 nonce/预算 reservation 并按 hash 对账。精确 timestamp 条件 `-32003` 独立分类为 `CONDITIONAL_REJECT`。
- EIRA 使用固定 az3 URL 与 `X-Api-Key` header，单 JSON body ≤32KB；request summary 不暴露 key、签名 bytes 或 body。
- 路线结论：暂不建议 EIRA 为 L1 主臂。最小改造提案是在预批准 attempt due 点复用所有本地 due+250ms、approval/event/manifest、clock/source、STOP/expiry、quote、nonce、budget 门，只给请求附加 S0 条件，不新增 latest-head wait；早发请求可能在前一候选块被拒，也不能假定可靠 hold。Eira/RH 获准现场验证前不选主路线。
- 任意 UNKNOWN、`-32006` 或条件拒绝歧义均不自动改 route/region/重发；nonce/预算保持现有 UNKNOWN 锁定并按 hash 对账。
- Eira 文档 free-key 上限 2/s、5 burst、20/10s、20,000/day；key tier 未知，原型无 429 自动重试。C3 runner attempt offset 至少 1000ms，100ms multi-plan 原本即拒绝；每 event 一笔 EIRA 可满足速率约束，不代表包含/收益。
- RTT 1–3ms 与 az3 1.2–1.7ms 为 R-008 一级输入；本任务无现场测量。BR / official 同口径现场 RTT 来源 UNKNOWN。
- 测试输出：`python3 -m pytest -q tests/test_liq_wsnet_eira_conditional_prototype.py` → `9 passed in 0.01s`；`python3 -m py_compile ...`、`git diff --check` 均 exit 0。
- `git status --short --branch` → `## liq/r008-eira-boundary`（clean）。无真实密钥读取、真实 endpoint/HTTP 调用、wallet/资金/交易、节点访问或运行进程改动。
- [NEED-APPROVAL] Ohio 现场认证/零发送验证、真实 route 限额、Level-1 route pin/ACK、manifest/schema/runtime 配置均未验证。需用户批准及获准且不在禁触 `~/rh` 内的凭据引用；本任务无真实认证、send 或 key 读取权限，生产保持 NOT_READY。
- 本轮仅改规格/报告，代码、真实联线与主树 runtime 均未改；文件仍≤40行，无需重跑代码测试。
- 主要依据：Eira 官方 https://eiranodes.dev/docs/send-http；Ethereum ERC-7796；OffchainLabs Nitro sequencer.go、go-ethereum txoptions.go / conditionaltx.go（详见规格文件）。
