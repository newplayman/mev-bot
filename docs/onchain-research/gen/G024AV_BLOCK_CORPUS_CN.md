# G024AV fullblock→receipt 语料生成器

只读扫描 `gen/g024d`、`gen/g024ab`，最多处理 1200 个来源内 `raw/` body；外置盘的 `g024av/repair-offline` 保存本次修复结果，既有 `g024av/out` 保留。

区块样本必须来自原始完整 block 的 `/result/transactions/i` 对象，并与同 ledger/chain namespace 的 receipt 原结果按 hash 配对。冻结请求只有在 id 对应、receipt 请求 hash 对应，或 block 参数为固定高度且 `fullTransactions=true` 时才标 `MATCH`。缺 intent 或 tag scope 记 `UNKNOWN`，但保留 SHA 可定位的原结果事实；明载冲突排除。

交易索引只取原字段并核对数组位置及 receipt 索引。重复原结果深等时保留全部 locator；冲突时排除。输入 body/ledger、生成器、输出文件的 SHA 清单在 `sha256.json`。

```sh
python3 tools/onchain_research/gen_g024av_block_corpus.py
pytest -q tests/test_gen_g024av_block_corpus.py
```

测试样例均为模拟输入，不是生产原件。真实候选不足按 `NOT_TESTED` 报告。分类只包含 status 0 failed（最多 3）及 status 1 单个标准 V2/V3 Swap 形状候选（最多 2）；M 仅诊断，native/internal/L1/FX/net/真实闭环均为 UNKNOWN。

父验收：550原body、1106账本行、94fullblock/1301原交易对象、53同链hash配对；12候选（3failed/9singleSwap），选3failed+2singleSwap，所有真实request binding UNKNOWN。

父小修排除清单稳定排序、明载request method/fullTransactions冲突排除；主11tests，最终输出外置 `gen/g024av/parent-review2/main-replay/`，原 `repair-offline/` 保留。

原样例 `failed` `0xc8e8ce60921528a931739d0d9e7a6d81bc2a943d829cac9d47f113e99aa8da85`：tx `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab/pulsechain/raw/pulsechain-000130-1fa3502e95a9.body#/result/transactions/41`；receipt `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab/pulsechain/raw/pulsechain-000164-06d33130ce06.body#/result`。SHA/原gas字段见输出provenance/facts。

原样例 `singleSwap` `0x308fe39a303d7d98c41d6193062f51c145473169fbef0efee977f171919d0086`：tx `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab/pulsechain/raw/pulsechain-000119-10a70a3db847.body#/result/transactions/39`；receipt `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab/pulsechain/raw/pulsechain-000144-498b69b47e85.body#/result`。SHA/原gas字段见输出provenance/facts。
