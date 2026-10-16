# HOOK-M2 S3 V4真实布局实证与rh-pool-universe.v1登记报告(r2)

收益区间：我方策略日收益未知（本单为只读/离线准备，0交易授权、未实盘测算收益，不以0替代UNKNOWN）；父级C057全赢假设容量区间 [254.66, UNKNOWN] USD/天（min=254.663354858 USD/天，IQR/上界UNKNOWN；全赢假设非我方实际收益，竞品620 USD/天不可冒作我方上界）。

## 1. 节点与安全门控执行
- 端点仅限 127.0.0.1:8547，单 worker 限速 1.05s/req (<=1rps，含health)，只读白名单 8 项，每请求先fsync账本。
- 链 4663 严格锁定，固定截止 10/16 10:55:06Z；固定当前新head 0x55aa1c4 (2026-10-16T05:20:33+00:00) 并读5hook当前代码。
- 严格状态机：sync/age>30s进PAUSED，60s复查2正常恢复；chain/HTTP/JSON异常直接停止不重试；P4_WINDOW保留。

## 2. Top5 Hook 真实 PoolKey 与 V4 存储槽双路验证
- 覆盖全部 Top5 hooks（共 5/5 个真实 PoolKey，poolId 由 keccak256(abi.encode(PoolKey)) 派生）：
  1) 0x048F2DC8: tick=-167415, wordPos=-4, 未取得非零tick样本(liqGross=0), 双路差值=0
  2) 0x06a88987: tick=-198387, 非平凡word=-78, probedTick=-199680, liqGross=350837371457998, 双路差值=0
  3) 0xC15b155a: tick=-226107, 非平凡word=-15, probedTick=-228600, liqGross=1109369973955122, 双路差值=0
  4) 0xE5e70264: tick=183248, wordPos=3, 未取得非零tick样本(liqGross=0), 双路差值=0
  5) 0xB85138cb: tick=145799, 非平凡word=0, probedTick=126000, liqGross=40182678928414232885, 双路差值=0
- 对照 eth_getStorageAt 与 PM.extsload(bytes32)：20项双路逐字节完全一致（差值=0）；复用旧账0重发业务请求。
- 样本性质划分：共 3 池取得非零已初始化tick与置位bitmap样本，2 池明确未取得非零tick样本，不声称5池全非平凡。

## 3. 本地可信源码与语义自洽实证
- 本地源码 PoolManager.sol (SHA: 3b6ab111dadf..., Line 93 `mapping(PoolId=>Pool.State) _pools`) 对应slot 6。
- 语义自洽：PoolId来自完整PoolKey且有历史log佐证；sqrtPrice与tick符合TickMath边界；bitmap置位与ticks存储对应。
- 缺口与准入：无已知StateView合约地址(标记UNKNOWN)；源码到PM runtime缺编译器完全重编译闭环，判定为PARTIAL。
- 生产登记：5池全量 production_eligible=false，属于 unsupported_reason='v4_hook_unsupported_in_production_registry_v1'。

## 4. 并行 S2 代码证据采集交付
- 当前最新head 0x55aa1c4 下采集Top5当前getCode与EIP-1967代理槽，对比老快照(0x559c385)哈希一致。
- 去除未经反汇编的opcode断言(委托S2 PC解析)；产物 hook_code_current.json + evidence.jsonl + universe.json 完整交付。
