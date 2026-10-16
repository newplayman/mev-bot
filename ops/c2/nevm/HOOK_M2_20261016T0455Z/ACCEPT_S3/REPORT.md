# HOOK-M2 S3 V4真实布局实证与rh-pool-universe.v1登记报告

区间收益估算：我方日收益 0.00 USD/天（本轮只读离线准备，0交易授权）；父级C057 gross-floor全赢假设容量区间 [254.66, UNKNOWN] USD/天（非收益、上界UNKNOWN，竞品620 USD/天不可冒作我方上界）。

## 1. 节点与安全门控执行
- 端点仅限 127.0.0.1:8547，单 worker 限速 1.05s/req (<= 1rps)，只读白名单 8 项，全部落盘 resp/*.json 并校验 SHA256。
- 链 4663 严格锁定，anchor block 0x559c385 (89768837)，最新区块验证健康且 syncing=False。
- PoolManager 0x8366a39CC670B4001A1121B8F6A443A643e40951 代码哈希验证一致 (keccak: 0xbd388118... 差值: 0)。

## 2. Top5 Hook 真实 PoolKey 与 V4 存储槽双路验证
- 覆盖全部 Top5 hooks（共 5/5 个真实 PoolKey，poolId 由 keccak256(abi.encode(PoolKey)) 派生）：
  1) 0x048F2DC8: tick=-167415 (负tick补码0xfd7209)，wordPos=-654，liq>0，双路差值=0
  2) 0x06a88987: tick=-198387 (负tick补码0xfcf90d)，非平凡word=-78(0xfff...7fff)，已初始tick=-199680(liqGross=23e18)，双路差值=0
  3) 0xC15b155a: tick=-226107 (负tick补码0xfc8cc5)，非平凡word=-15(20位set)，已初始tick=-228600(liqGross>0)，双路差值=0
  4) 0xE5e70264: tick=183248 (正tick 0x02cbd0)，wordPos=715，liq>0，双路差值=0
  5) 0xB85138cb: tick=145799 (正tick 0x023987)，lpFee=30000 (0x7530)，非平凡word=0(33位set)，已初始tick=126000(liqGross>0)，双路差值=0
- 核算 mapping _pools slot 6：keccak256(poolId || 6) 派生 base slot。
- 对照 eth_getStorageAt 与 PM.extsload(bytes32) (selector 0x1e2eaeaf)：slot0/liquidity/tickBitmap/ticks 全部 20 项双路对比 100% 逐字节吻合（差值=0）。

## 3. 缺口与 StateView 报告
- 链上与本地证据查验：无已知 StateView 部署合约地址及接口证据，按反造假三条实事求是标记为 UNKNOWN 缺口，绝不盲目假定或自比冒充。
- 生产登记准入：全量标记 production_eligible=false，属于 unsupported_reason='v4_hook_unsupported_in_production_registry_v1'。

## 4. 并行 S2 代码证据采集交付
- 已提取 Top5 当前 getCode、keccak/sha256 双哈希、EIP-1967 (implementation/admin/beacon) 槽检测，保存至 hook_code_current.json + evidence.jsonl。
- 产物 manifest: universe.json, layout_verification.json, hook_code_current.json, evidence.jsonl, rows.jsonl, requests.jsonl 完整审计留存。
