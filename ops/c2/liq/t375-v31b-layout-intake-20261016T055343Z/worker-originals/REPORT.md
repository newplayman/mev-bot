# T370 v3.1b Preflight Real-Chain Layout Crosscheck Report

## 1. 运行配置与前置检查
- 执行器: agy2 gemini-3.8-flash effort high (dispatch actual_pid: 72783)
- 固定块高度: N = 89840430，起始 canonical hash = 0x58afc91283b30409934b3bf20ff4ae7e6e163f9e05699bda46e8ec5f3aee0512，结束 hash = 0x58afc91283b30409934b3bf20ff4ae7e6e163f9e05699bda46e8ec5f3aee0512 (hash 差值 = 0)
- 网络前置: chainId = 0x1237 (4663), eth_syncing = False, head_age <= 30s (实测 1s)

## 2. 引擎源码解码器定位与证据层级
- 源码文件: `rh_preexec/src/g2_universe.rs` (SHA256: `0104f4f16289ab028c172f3e220ff87c7b0fa814a9f0358c2d6e83108f58f1da`)
- 核心行号: 行 273 `packed_reserves` (V2 slot 8), 行 274 `signed_tick_of`, 行 327 `sqrt` (V3 slot 0), 行 326 (V3 slot 4)
- 证据层级: 实际已冻结解码逐位公式隔离交叉核验 (明确比对 slot 0 bits 0..159 为 sqrt, bits 160..183 为 signed24 tick, slot 4 为 liquidity)
- 引擎字段使用: 用到字段=[sqrtPriceX96, tick, liquidity]; 未用字段=[observationIndex, observationCardinality, observationCardinalityNext, feeProtocol, unlocked]

## 3. V2 对账结果 (全量 33 池)
- 总池数: 33 / 33 (覆盖率: 100.0%)，通过数: 33，失败数: 0
- 费用分桶覆盖: fee_bps=0 (n=4, 差值=0), fee_bps=25 (n=1, 差值=0), fee_bps=30 (n=28, 差值=0)
- 对账数值: reserve0 差值 = 0, reserve1 差值 = 0, blockTimestampLast 差值 = 0 (33/33 池全部一致)

## 4. V3 对账结果 (选 12 池，覆盖多工厂与夹具)
- 选池总数: 12 (>=10 条件满足), 包含 0x52e6 夹具池: True
- 标准布局通过数: 8 / 12 (含 0x52e6 夹具池，sqrt 差值 = 0, tick 差值 = 0, liquidity 差值 = 0)
- 结构性槽位偏差池数: 3 (PRECHECK_BLOCKED):
  * 0x0759985D218520B758d257D17C8b1e8050adf42C: slot 0 存储工厂地址, sqrt 差值=482443720421996229886436546038435490962968934536, tick 差值=198317
  * 0x0E40080f39C897B93a60EaDfD2B45ffb3e143b39: slot 0 存储工厂地址, sqrt 差值=972499769898120327957417671489122726953833296269, tick 差值=158433
  * 0x090f2f033c16fE92e28f0204435590548AEDc3F0: slot 4 与 liquidity 不匹配, 差值=1011040173296276770542
- 链上调用 revert 池数: 1 (UNKNOWN):
  * 0x05E146F995aA70d0BF8481Ee3D27368A537a8e0D: slot0() 调用直接 revert (已知非标准 Algebra 变体池)

## 5. 离线反例检验 (3 个反例)
- 反例 1 (同 N 篡改 slot0 最低位): diff = 1, 状态 = REJECTED_BY_CRITERIA (真拒不认 0)
- 反例 2 (空存储字 0x): 触发 ValueError, 状态 = REJECTED_BY_CRITERIA (真拒不认 0)
- 反例 3 (跨 20000 块历史位移 getter): diff = 3222850609070552102424, 状态 = REJECTED_BY_CRITERIA (真拒不认 0)

## 6. 抽检核验与判据退化说明
- 抽检 3 条原始 req/resp: V2 池 0x10B95A... (diff=0), V3 夹具 0x52e6... (diff=0), V3 阻塞池 0x075998... (diff!=0) 字节哈希与报告数字一致
- 判据退化报告: V2 fee_bps=25 样本量 n=1 (过小)，显式标 DEGENERATE，但不影响字段全等事实
- 最终裁决: PRECHECK_BLOCKED (V2 全量通过；V3 标准池通过，但检测出 3 个槽布局偏差变体池及 1 个 revert 池，依规硬阻断资金放行)
