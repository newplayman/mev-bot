[DONE] C001-LH1-BIND — L-H1 trace PoolKey 补齐池绑定与 28 笔重放重算

- 卖腿池分布：28 笔已核实清算共 36 个 swap 事件（27 个 V4、9 个 V2）。所涉 V4 池 3 个：
  1) `0x0d662a58...db33deb3`：USDG/NET (fee 9000, ts 90, hook None)；
  2) `0x486c838e...06b1bd`：wsNET/SHROOM (fee 50000, ts 500, hook None)；
  3) `0x1e34edcc...278528`：ETH/SHROOM (fee 0, ts 5000, hook `0xc52fc5...54c0`)。
- 绑定覆盖率：3/3 (100%)。主池 `0x0d662a58...` 由 trace PoolKey 解析并校验 `keccak256(PoolKey) == poolId`，补齐等价绑定（`binding_source=TRACE_POOLKEY_KECCAK`），消除 Initialize 缺失。
- 卖腿归属判定：按 trace swap 方向与 BalanceDelta 判定。28 笔中仅 1 笔涉 wsNET V4 池（0xb497 块 81009043），但该 swap 为买入 wsNET（amount0 = -6.42e15），非卖腿；其余 27 笔 wsNET 清算在解押后通过 unwrap/外部路径或对手方吸收，主池 swap 均为 USDG/NET 或 V2 USDG/NET，故 28 笔中面向 wsNET 的卖腿池 swap 均为 0。
- 模拟汇总：18 个场景组（x=1/2/5% × $1k/$5k/$20k × USDG/wsNET）每组 eligible n=0（门槛 n=5 全部标 `DEGENERATE`），总判 `INCOMPLETE`；504 场景全部保留原值标 UNKNOWN，不硬编数字。
- 30 天频率与日均净额：因真实卖腿未直接向该 V4 池卖出 wsNET，单次净额为 UNKNOWN，日均净额为 UNKNOWN（未硬假设 USDG=USD 或捏造频率）。
- 策略可行性判断：在当前 28 笔真实清算路径下，套利者未向 V4 池单边砸出 wsNET，因此在 [P*(1-x), P] 预置 wsNET/USDG 单边流动性无法捕捉到预期卖腿成交，当前数据不支持该预置式策略的可行性。
- UNKNOWN 清单：非 wsNET 卖腿的 USD 折算净收益、清算后 10 min 价格估值差、30 日清算日均净额。

附录：2 笔真实样本
- 样本 1：tx `0x0239ef38ee7b0fc77536170472fc17c48f679a3dbd22ed356b5cac7f73b344e2`
  - PoolManager swap: PoolKey=(currency0=0x5fc5360d...d168, currency1=0xca9c78dd...0edf, fee=9000, tickSpacing=90, hooks=0x00)
  - keccak256(PoolKey): `0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3`
  - BalanceDelta: amount0 = +329,987,641, amount1 = -1,641,752,308 (USDG 买入 NET，非 wsNET)
- 样本 2：tx `0xb4979b63e6568362a1b38f071d75250fdc404dd2c9cdd8d2fe90c36fef3a9af7`
  - PoolManager swap: PoolKey=(currency0=0x63c12667...86ea wsNET, currency1=0xab093def...5b29 SHROOM, fee=50000, tickSpacing=500, hooks=0x00)
  - keccak256(PoolKey): `0x486c838ed8cf56e9a2f502f9b2ae36442cae63900b27a03cf6c527f5ad06b1bd`
  - BalanceDelta: amount0 = -6,424,534,581,782,191, amount1 = +650,050,173,672,884,315,901 (池流出 wsNET，为买腿非卖腿)
