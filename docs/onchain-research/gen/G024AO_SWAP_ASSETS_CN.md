# G024AO：PulseChain Swap 原整数资产方向

- 状态：`PARTIAL_METADATA_UNKNOWN`；只处理冻结 G024AB 50 样本，不采集网络数据。
- G024AB 严格复放：50/50 tx、50/50 receipt 原 RPC result exact join；166/166 Swap 日志与 getLogs body 全字段匹配，0 unmatched。
- 事件主题由运行时 Keccak-256 计算；V2 严格 4-word ABI，V3 严格 5-word ABI，amount 使用 256-bit two's-complement。
- `amount0/amount1` 为 pool 视角：正数流入池，负数流出池；V2 另列四个原始方向值。
- 全部 166 条事件输出至外置 `g024ao/out/swap_events.csv`，包含 tx/emitter/block/logIndex、原 topics/data、receipt body 路径/id/SHA 与解码整数。
- 示例 V2：tx `0x001e09656a4d8c856508e75b3af900dce25ad8a3eda9664888a7b78d035bb0fc`，emitter `0xae8429918fdbf9a5867e3243697637dc56aa76a1`，block 27765865 / logIndex 485；amount0=-446458967331995051445，amount1=81084742581330063158843。
- 示例 V3 同一 tx：emitter `0x3311bf503b5cd93fdb37776cb22dd47b75bf5a28`，block 27765865 / logIndex 491；amount0=-31405662590，amount1=11327558849980。
- 两例原 receipt body：JSON-RPC id `pulsechain-000017`，`pulsechain-000017-8e99b934b94d.body`，SHA-256 `8e99b934b94d2e0b090fb2b223ec2f6fe1574dcd2449a528c34c03f8a2439b00`。
- 12 emitter 分母按 50 receipt 中严格 Swap 频数重算；未入选 emitter 仍输出，metadata 标为 `UNKNOWN_NOT_IN_TOP12`。
- G024AK 108/108 dispatch/post 有原 body SHA/id，但 ledger 无原始 `eth_call params`；无法把请求、selector、emitter 绑定。不得用 `emitters.json`、`pool_state`、provenance 或调用顺序补真值。
- 因此 12/12 metadata 均 UNKNOWN，token0/token1 与 metadata block UNKNOWN；没有稳定映射或 target-pre-tx 断言。未来只有 params、selector、block tag、JSON-RPC id、body SHA 与 ABI 结果全部一致才可接受。
- 若历史 metadata block 与 Swap event block 不同，输出 `temporal_mismatch`；同块也仅表示 post-state，不能说明交易前状态。
- 未推导 pool/bot/route/报价/净利，不换算 USD，不填零费用，不给 G015 定档；未知保持 UNKNOWN。
- 运行输出与完整输入/输出 SHA：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ao/out/`。
- 验证：`pytest -q -p no:cacheprovider tests/test_gen_g024ao_swap_assets.py` → 10 passed；覆盖真实原样本、同 hash 篡改拒绝、AK SHA/selector/block 绑定失败、V2 shape 与 V3 signed 边界。
