# SPEC L2：RH 慢速股票代币两跳价差（Ohio 机，先影子）

## 目标
T9 验证过：慢速而且没人吃的两跳机会中有真实部分，约 $0.34–1.17/h，多数是股票或 ETF 代币在 V3 与 V3/V4 之间的配对，单笔净利多 < $1。
用**零新增成本**（Ohio 机 + 现有两跳合约 + 官方 RPC，RTT 约 2 ms）先跑 48 小时影子，确认能拿到多少。之后再由用户决定是否用小额 gas 上线。
优先级低于 L1，不得占用 L1 的执行器资源。

## 必读
- `T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md` Part B（REAL 簇清单、池子与代币、税伪影名单：NET 的 V2 池转账税为 5%）
- `T6_RH_NO_NODE_FEASIBILITY_CN.md` Q2
- 现有执行合约与 Ohio 上的旧引擎：先读 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/HANDOFF_20261009_CN.md` 和 `ops/STATUS_BOARD_CN.md`，确认已部署的套利合约地址、它支持哪些池型，以及 Ohio 机 `~/rh` 下的 `MIGRATED_TO_NODE` 守卫。**不要删除守卫**；新程序用独立目录和独立入口。
- 报价：`contracts/UniversalOpportunityQuoter.sol`（T9 用 state override 的 eth_call 复现过，误差 < 0.1%）

## 做法
1. 白名单：取 T9 中判为 REAL 的池子与路径，加上同类股票或 ETF 代币对，排除税币和 T9 的伪影名单。
2. 每个区块（或每 N 个区块）从 Ohio 机轮询：用 multicall/eth_call 给白名单路径报价；记录连续为正的区块数、规模和净利（扣 gas 估算）。
3. 影子判定：只记录"会发送"的时刻，不签名、不广播；事后检查该机会是被他人吃掉，还是自然消失。
4. RPC 预算：对官方 RPC 总共 ≤5 rps。遇 429 就降频，并把限额记录下来。
5. 跑满 48 小时后报告：
   - 可执行机会数和净利分布；
   - 持续 ≥2 块的占比；
   - 被他人抢走的比例；
   - 若上线，预计每日净额，标明样本窗口，不外推；
   - 上线需要的改动（现有合约是否原样支持这些路径）。

## 验收
影子程序在 Ohio 机上稳定运行 48 小时，有心跳文件；报告中的数字可追溯到日志。上线命令另行由一级审过、用户执行。

## 执行器建议
agy flash 写轮询与报价脚本；路径和合约兼容性核对交给 luna medium。
