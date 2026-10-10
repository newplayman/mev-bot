# N015-ICP 交付报告

- 窗口与区块：UTC `2026-10-10T22:10:56Z..2026-10-10T23:10:41Z`，高度 `[38989119, 38990148]`，时长 3585s。
- 母体与采样：母体区块 `1030` 笔，均匀抽样 `36` 笔（抽样率 3.495%）。
- 严格循环判定：样本内严格循环数量 = `0`（判据状态 `DEGENERATE`，排除出总判）。
- 核心事实与Scope：ICP 原生 Canister / ICRC Ledger 资产以 Canister ID (`ryjl3-hexaa-aaaaa-aaaba-cai`) 唯一定义；Owner 为 Principal + Subaccount；跨 Canister 异步交互非单原子事务，无单事务闭环保证；DEX 历史无免 key 公开 HTTP REST 端点。
- 费用与成本分列：标准 Ledger 手续费 `10,000 e8s`（0.0001 ICP / 约 $0.000313 USD）；Cycles 计算成本与同 Actor 失败成本缺链上全量日志列 `UNKNOWN`；DEX 手续费缺原子成交列 `UNKNOWN`；Binance ICP 参考价 `3.134` USD。
- 指标折算：日化收益公式为 `Window_Net / (Window_Sec / 86400) / Sampling_Rate`；由于 n=0 导致判据退化，不将空集合外推为全链 0，全链严格上限与我方可达净额列 `UNKNOWN`；覆盖比因费用缺项列 `UNKNOWN`。
- 排除断言：3 笔真实样本余额守恒 (`in == out + fee`) 与排除断言 100% 实跑通过；合成用例正 1 负 6 翻转断言 100% 通过。
- 研究建议与分类：`低成本待命（建议，待一级裁决）`（不因 100 USD 阈值关闭，待一级裁决）。
- 存证哈希：Manifest SHA256 `bfb2241b28121662af2beb4970556cefd1990bb0674661d002e242ccf803fed3`；定价源 SHA256 `89b0b390eb425cd5fc5373a7633411849da6d0b1922b264ee106961f31a243e1`；缓存目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ICP/20261010T231042Z`。
