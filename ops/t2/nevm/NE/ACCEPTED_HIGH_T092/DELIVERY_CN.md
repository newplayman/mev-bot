# NE HIP-4 BTC 日度二元四周成交量：一次性 high 返修

## 判定与历史归档排查

冻结终点为 `2026-10-11T09:43:20Z`。四个不重叠滚动周见 `RESULT.json`，均因已结算 BTC 日度 outcome ID 覆盖未证完整而保持 `UNKNOWN`；USD 成交额及上下界均为 null。不能把缺少 ID/页误报为 0；即使部分读数小于 $3M，也不触发放弃。若日后证明完整周 volume `<$3M` 才放弃，完整周 `≥$3M` 或有证下界 `≥$3M` 才候选交一级。负结论可接受，甚至预期，不粉饰。

目标 worktree 中未找到用户所指的 `T2_AUDIT_T091.json`（本线路径与该文件不在此 worktree）；未覆盖或改写本轮保留 raw。主网 outcomeMeta 有 309 outcomes / 25 questions，当前仅一个 BTC `priceBinary, period:1d`：outcome 10997、expiry `20261012-0600`。questions 中有 `settledNamedOutcomes` 字段，但它只关联 named question outcomes，不能证明独立 Recurring BTC 日市场历史完整。spotMeta 为 503 tokens / 330 spot pairs，未提供按日度 BTC market 的历史索引。原始 outcomeMeta、spotMeta、metaAndAssetCtxs 和两侧 candles 共 5 个最终 raw 均保留；早期另 3 次探测 raw 在指定目录缺失，无法从最终 raw 重建其响应，故不作为数据证据。

官方 [Info endpoint schema](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint) 描述按已知 coin 和时间范围取 `candleSnapshot`，上限为最近 5000 根；未列出历史 outcome ID/settled market 枚举。官方 [Outcome asset ID 文档](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids) 说明 outcome IDs 来自 `outcomeMeta`；官方 [Spot API](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot) 把 `outcomeMeta` 标为 testnet-only。该文档标注与本轮 `https://api.hyperliquid.xyz/info` 的主网有效响应并存，不能据文档标签否认实测主网市场。官方 SDK 的 [HIP-4 volume 示例](https://github.com/hyperliquid-dex/hyperliquid-python-sdk/pull/295/files) 使用 outcomeMeta 暴露的 ID 请求 candle，但没有历史 ID 枚举步骤。由此确认的是：在公开官方 schema / 客户端例子中，当前读数方法可用，完整 settled ID archive 接口未得到证明；不是“市场不存在”。

两侧 candles 的字段 `T,c,h,i,l,n,o,s,t,v` 保存于外置 raw，每侧一响应；candle `T` 超过冻结终点，因此不记入任一完整周。quote 为 USDC，但没有独立同窗口 USDC/USD 价带，本轮 USD 折算保持 UNKNOWN。两侧同时出现的 n/v 不作为两笔成交相加。真实响应 SHA、请求、字段和实际状态见 RESULT.json；5 个响应状态均 HTTP 200、最大 136601 bytes。8 次累计 probe 的早期 3 份原始响应未保留，不能宣称 8 份都可独立核验。

## 可复跑离线推导与验收

- 推导：`python3 tools/onchain_research/derive_ne_hip4_result.py '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/20261011T094225Z' ops/t2/nevm/NE/RESULT.json`
- 实际输出：4 个 chronological windows；2026-09-13→09-20、09-20→09-27、09-27→10-04、10-04→10-11，全部 `UNKNOWN`；最新周从已知快照仅见 ID 10997，历史每日 ID 覆盖不足。
- 实测：`python3 -m unittest tools.onchain_research.test_ne_hip4_volume -v` → 6 tests passed；包括阈值翻转、缺覆盖不作 0、maker/taker 相同 `tid` 去重、close×base volume 近似换算与无 tid 拒绝。
- 真实 raw：`outcomeMeta` 96806 B SHA256 `c59dec96d9b73f163ea76b1325a2c510440a5f109f6d8311059cf56ceefae5dc`；`spotMeta` 136601 B `a84545ef4addc99185c5124f216902af6375ea43e8c64637bb546e3738863fc5`；`metaAndAssetCtxs` 71830 B `ac66430c60e58537d1951440e5ad137ee142e40bb0147894f2e31c481940475c`；两侧 candle SHA 在 RESULT。
- 原始采集器与 raw 所属源 commit 为 `fcc837ac2c17912cb4fccd8a945264adc12aa7bd`；早期 baseline 是 `8cd42cc57c12fd3f423a554a70f18915993cac53`。本轮新增离线推导器与交付文件的最终 commit 记在 REPORT，三者不能混写。
- 本轮只加离线 derive utility 和交付；不启动 14 天观察，无后台监督，无网络重试补采。文档 `NE_HIP4_VOLUME_CN.md` 共 9 行（≤15）。
