[DONE] G-011 有界普查交付；完整市场普查证据不足
- 执行器：Codex Luna high，按一级续作指令接管两次 agy 验收失败的同一任务；未派生新执行器。
- 报告：`docs/onchain-research/gen/G011_NEW_MECHANISMS_CN.md`，25 行，SHA256 `7b6ab2988eaf875c7b144c41e86ddc08bee13edde2ab1457f1a516e48f3eb8c1`；交付提交 `f57fb87e1a4d06ad941ec3bffc82be0f3499a08f`。
- 窗口内有官方首发/主网上线来源的4项：Morpho Midnight、Term V2/Terminal 1、JustLend SBM V2（既有协议新结构）、Powfi（主网开放，设计测试网早于窗口）。每项列明角色/门槛、候选收入和最低证伪法；没有实测净利润结论。
- SODAX官方首发2025-05-05，排除；Theo thUSD创建块24837116为2026-04-08 19:35 UTC，排除；SATO无有日期的官方首发来源，资格UNKNOWN并排除。DefiLlama listedAt/adapter start不作为上线证据。
- 覆盖限制：仅对适配器候选抽样并核对能取到的官方首发内容；其他AMM、拍卖、RWA/股票代币、意图网络未逐项核完。不得称全市场穷尽。
- 官方原始来源快照及SHA256均保存在外置目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g011/luna_high/sources/`；Morpho `50f7745b018a5282be94a0ab7d5af6aca3d975f7ce040e9e68cfb1ed42d8d28a`；Term `59e95c86259bd54df0ae3b1975b0442eeb9237333c76bd181ccb242ca2ad4e2b`；JustLend launch text extract `773b3982bde37a5c942133ccd155c6d8dba36fc939a9852ecb6a1201d5c5762f`（官方支持页curl 403，web文本已快照）；SBM V2 docs `9ba372950aa61ca013d54c0c7cda27324d3f0c0471c59806d609bb7a3e6058d7`；Powfi mainnet rendered-source extract `724bb9335aaa5ad9a6d7c56de1e6add63026553aa8b9cf22dd73e0c682d6e3ff`、mainnet HTML `8e1669452d5d5c242a2935eb2e53e2a71036543b37047612e50113c2dee83721`、testnet `46b9e81d3ebb5ad050cd14836031e7be04996f28339cb6a6b18fda52546e510a`；SODAX `6a16a269cfcfe850cb0bc6909941fe534aa97a5806df9999f378908800726a61`。
- 实际核查：`wc -l docs/onchain-research/gen/G011_NEW_MECHANISMS_CN.md` → `25`；`shasum -a 256 ...` → 上述SHA；`git diff --check` exit 0、无输出。未新增代码或测试。
- 前次验收错误修复：Morpho改引官方2026-07-21上线公告；不再把adapter block作为首发/部署证明。Theo、SODAX不再纳入窗口内项目。更早失败：agy commit `391fe5fcbc750699cf6fdbc0a97cc90b2efa42f8`把Morpho adapter block误作首发；repair1 `db31747aec20f491beeebc55337a6aeee139e13d`仍保留窗外Theo并硬编码日期/区块。日志：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g011/agy.log`、`.../repair1/agy.log`。
- 待一级后续决定：若需要全市场穷尽，应另定可审计的官方公告/部署数据集与覆盖标准；本次已交付有界可信结果。
