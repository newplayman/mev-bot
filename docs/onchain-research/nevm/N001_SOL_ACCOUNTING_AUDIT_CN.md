[DONE] N001-SOL 会计桌面初稿抽查

范围：只读检查 N001 初稿、READY、manifest、recent/24h 两份 gzip block；未调用 RPC，未改 agy 工作树。未验收三笔套利：以下是两笔失败交易和一笔多 DEX 成功候选。

版本口径已由 INBOX N-004 裁决：统一用 RPC 接受的最高版本（当前为 1）作为唯一数据集，逐笔保留 `transaction.version` 并报告版本分布；v0 不另建样本。诊断记录：manifest 对 slot 454924265 的 v0 请求返回 HTTP 200、JSON-RPC `-32015`，明确要求 max supported version 1；同 slot 的 v1 请求成功。该 v0 错误说明旧请求方式会令整块不可读，按 N-004 应以 v1 重取并留在同一抽样集。

抽样复算：近期文件 `official_getBlock_recent_slot_454924265.json.gz` 解压后 `parentSlot=454924264`、blockTime `1791563028`、1,090 笔；manifest body SHA256 `16192dee726d6f6e7ad3e612cffe6b054517d0c1d0d52144017426ed86c1645b`，压缩文件 SHA256 `635055dbbea18edd075b0bd5c71c2748016198acc8576c25ad92f51dfa41ae9e`。

- tx index 19，签名 `5UxyDG4hAG75DpCV7tYe8U9nd5Yd3jvbCjUZBPX2gddwiFX28aBDPa1hAAgpRVWrGRMKkayniWSz1L5X8jTFm4ai`；fee payer `29ve3xsgCEYELRdMpWm5km1ZBFJEe7XURfwWGrcxRHoX`；fee 105001 lamports；SOL Δ = 1885935201−1886040202 = −105001；SPL owner Δ 空；meta.err `InstructionError[3, Custom:6005]`。
- tx index 23，签名 `SxHYhQiK9TXXHTTsDrP9Zqv5bnTXJ57m6i4DXCyF1LG8CfVnpLSUEJcA13GJARWEqxTKsCvomGJ5ptL8RojvjqJ`；fee payer `HckQ93Xqjjo8mwt5pNPWvyCTZXQZ858rvzmm7ZRrZg9t`；fee 9000；SOL Δ = 81503148224−81503157224 = −9000；SPL owner Δ 空；meta.err `InsufficientFundsForRent`。
- tx index 32，签名 `5NPTFPhMGJrzirZ8ZyirGP1FfW1nQpfbHickuAegLEsCviC9ASBm4vU8eDGoDmC47rGWCuUQxEg54cUj77jc7eko`；fee payer `78Bo7xxGWBEvqbh3VMKvkFG4Z63cXKSJ2LCEXAanhN7a`；fee 5000；SOL Δ = −6000；owner USDC mint `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v` Δ `+681` base units；meta.err null；logs 有 Orca invoke 1 次、Meteora DLMM invoke 3 次及另一未列 program `cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG`。它是多 DEX 成功候选，不据单笔/单块断言已验收套利；dust、完整路由归因及 USD 价格仍须按采集口径审查。

会计修订：`preBalances/postBalances` 的 fee payer SOL Δ 已含 `meta.fee`；token Δ 应以 owner+mint 聚合整数 `uiTokenAmount.amount`，ATA 新建/关闭缺失侧仅在能由指令证明时按 0。不要再从净 Δ 扣 `meta.fee` 或 Jito tip；fee/tip 只做分项解释与核对。SOL Δ 超出 fee 的部分（如 index 32 多 −1000 lamports）先列未归因流量；ATA rent、转账、tip 须由 System 指令/内层指令分别识别。失败 tx 的 fee 已真实扣除，按失败成本单列。

24h 文件 `official_getBlock_24h_slot_454592265.json.gz` 解压后 parentSlot 454592264、blockTime `1791475281`、1,319 笔；manifest body SHA256 `bc9574be155ed1ed36606f831847c0369e336716646306117db01e49bdb22a96`，压缩文件 SHA256 `d6a175fb7f9a3c28ded66a554ece98ac4fda5c6daf1e2ac5017b4e1083089fa8`。抽 index 0：签名 `4F7SztBdAEHUGUbkYE1XDjgeAiGaHZx5xfbwYxLCSJKVhNhswnWii6m9pDepSx374KeGJVeV8SKJ8X33oSuDcwx2`，fee payer `5kWXVFJnYgajBPJfJwDBbCXhwLPoky9mgyXPZEwb7oh6`，fee 61373，SOL Δ −61373，SPL owner Δ 空，err null；不是套利验收样本。

程序 ID 核对：初稿将 `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P` 标作“PumpSwap Bonding Curve”，命名不准确；Pump 官方资料将它用作 Pump bonding-curve PDA seeds 中的 Pump program ID，PumpSwap AMM ID 是 `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`（[官方 PumpSwap 文档](https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_SWAP_README.md)）。Phoenix 字符串 `PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY` 与 [Ellipsis Labs 官方仓库](https://github.com/Ellipsis-Labs/phoenix-v1) 完整 ID 一致，并非此处可证的截断错误。manifest probes 只有 getHealth/getSlot/getEpochInfo/getFirstAvailableBlock/getBlock/getBlocks；没有 getAccountInfo/getMultipleAccounts，故表中 Raydium/Orca/Meteora/Phoenix/Pump/Jupiter “均已链上校验 executable”以及 Jito 账户链上验证均无 manifest 证据，需删除该断言或逐项补证后再写。

限额：官方 clusters 文档给 40 次/RPC/10 秒；半限额为 2 rps。manifest 的 getBlock 响应头 `x-ratelimit-method-limit:6`、remaining 5/4/3，但未给窗口，不能据此声称 0.5 rps 安全。若确认为 6 次/10 秒，半限额是 0.3 rps，建议取 0.25 rps；窗口未核实前须标 UNKNOWN 并按实际限额文档半限额控制、监看 429/Retry-After，不承诺头限安全。

最小修订：更正 Pump 与 PumpSwap 两个 ID/名称；Phoenix 标注官方仓库一致但本批未做 executable RPC 验证；撤销“所有 ID 链上验证”“字段 100% 具备”等无证据结论；fee/tip 不二扣，native Δ 与 ATA rent 单独解释；限额头窗口未知；按 N-004 统一 v1、逐笔记录交易版本与分布。参考：`N001_READY.json`、`probes/manifest.json`、上述两份 gzip 原始文件（路径 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/probes/`）。
