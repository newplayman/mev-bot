# GHN 三笔 RH 样本净额核验

- 范围：固定 3 笔候选、区块 82204615 与 82460259；不是全波、全周或 fleet 估计。
- 原始来源：`gen/gh_rh_incumbent/final-repair/repair-out8/`；9 个原始引用实际对应 7 个不同 HTTP body SHA。
- 新 RPC：仅家庭 RH `192.168.3.111:8547`，chainId gate `0x1237`；26 次池/代币调用、2 次区块头及5次候选 token 核验，串行共33次。
- 三次重复参数（共享 token 的 `getCode`、`decimals`，另有重复 chainId gate）在审计中显式列出；未从调用数或预算中隐去。
- 区块 82460259 两个 Swap emitter 的同块 token0/token1、decimals、factory 返回值及 slot0 已从 RPC 原始响应重建；可给 token1/token0 spot MTM 比率，不能当可执行报价或 USD。
- 区块 82204615 V4 manager 有代码；Transfer token 的 decimals 有链证据。另两枚净流 token 的同块 decimals 为 18，symbol() 提示为 `AAPL` / `COST`，但 symbol 不是身份或 backing 证明；V4 poolId 到 token 映射、hooks 及 manager 官方部署身份仍 UNKNOWN。
- 未从本地 P3 配置/原件证实 RH canonical WETH、USDC 与同块池；USD 价格/上下界及严格已实现净 USD 为 UNKNOWN，不用主网价、symbol 或稳定币 peg。
- 每笔保留原始 `from`/`to` 分账、整数 token/native 净流与执行 gas；收款方受益归属、L1 fee/链费规则、flash/库存结算均未证，不合并、不充零。
- 非现金库存的 spot 估值只属 MTM。P3 指针 `GH_RH_INCUMBENT_CN.md`：14,458 笔、14,278 已估值、180 未知，净估值 $2,450.61 / 22.64h；与本样本严格实际净利差额 UNKNOWN，口径不同。
- 排除与缺口：不外推 10.6k/day、46k/day、捕获率或周量；不做广域链采集。基础设施成本 UNKNOWN，G015 UNKNOWN。
- 新外置产物：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ghn_sample_net/final-repair-out4/`；原始新 RPC body 与账本在同目录 `rpc/`。
- 离线重建：`PYTHONPATH=. python3 tools/onchain_research/ghn_sample_net_audit.py --out '<DATA>/final-repair-out4'`；审计：追加 `--audit-only`。
- 回归使用实际旧修复 raw 与新 RPC raw：`python3 -m unittest tests.test_ghn_sample_net tests.test_ghn_sample_net_audit -v`；含错 ID/hash、伪 decimals、重复 wrap、第三方归属及 MTM 冒充 realized 反例。
- manifest 绑定原 manifest/ledger/replay SHA、7 个 unique source bodies、请求 params/ID/body SHA、预算 journal、代码 SHA、stdout 与输出 SHA；完整 fleet 目标未完成。

二级第二最终有界附注 T196：6tests/PYTHONPATH=.离线RPC重建及verify_final_output实际样本文档深比通过；父33新bodySHA/ID/params/预算actualbytes、两同块池ratio整数与高精度复算、四摘要篡改拒绝。新增163025字节，共享含保守baseline513请求452723170字节。只接受本次已落盘样本取证；最初26调用的collector源码SHA系事后重建，不认作派发时原件SHA，混合block的token摘要map不充同块全域证明。通用collector默认262144预留却最多读64MiB、缺stage300累计限制/失败恢复等未认可，不能直接复用或继续采集；本33请求实际均在预留内。有USD现金结算与费用缺口时net仍UNKNOWN，CLI --audit-only只核RPCbundle，最终输出须另verify_final_output深比。无第三审/补采。
