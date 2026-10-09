[DONE] N013 SOL 深挖完成

完成了冻结 N012 600-slot / 710,063 tx 的离线归因，沿用 285 个严格候选。样本毛利 $112.468628，按覆盖率外推 $61,357.26/天；这只是候选子集毛利，不是全网收益或我方可达利润。

84 signer 已知成本口径扣除候选成功 fee/tip 和同 signer 全部失败 tx fee 后，合计约 $1,096.88/天；失败 9,790 笔、600,447,421 lamports。成功非候选成本与全成本仍 UNKNOWN。净额 signer 分布为 $10–300/天 5 个、>$300 9 个、$0–10 30 个、≤$0 40 个；top1 after-net share 410.34%，正分母被负净额抵消。

tip/gross 单笔 p50/p90 为 12.70%/58.96%，signer 聚合为 10.87%/53.02%；169 笔有 tip 的块内 tx 百分位 p50 为 60.15%，零 tip 为 52.71%。tip 是 Jito 使用代理，bundle_confirmed UNKNOWN。候选 A 仅 WSOL/USDC；实际环路交易 token 类型和新池年龄无法从冻结证据证明。低单笔、分散候选入口排序见主报告，不能据此推出我方可达净利。

3 笔原始交易（高 tip、零 tip、3-hop）精确复核及失败成本无重复断言均 PASS。完整报告：`docs/onchain-research/nevm/N013_SOL_DEEPDIVE_CN.md`；84 signer、285 candidate、分类 top3 与 SHA256 附件位于外置盘 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n013_20261009T205639Z`。
