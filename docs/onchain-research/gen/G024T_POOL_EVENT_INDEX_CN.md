二级验收附注：接受离线事件原值索引；357日志与原receipt字段、113tx与原RPC body一致。88池地址仅候选，pool_type V2/V3仅事件topic+shape家族，不证明官方部署/池ABI/真实route。token绑定、池状态、fullclosure/net/G015仍证据待齐。父补强日志逐项相等校验，不再仅比数量。

# G024T 候选真实池与标准Swap事件原值索引报告

- **执行定位**：G024T三级直接离线执行器，不改动公共M或父ops，成果统一置于外置目录。
- **输入基准**：四链冻结规范源（Ronin 50tx/877logs、Kaia 16tx/547logs、XDC 22tx/240logs、Fraxtal 25tx/1258logs），合计113笔tx、2922条receipt日志。
- **来源溯源**：全部113笔交易严格匹配`*.body`原始receipt文件，日志长度前后比对100%一致，source_bodySHA与路径已逐条外置落盘。
- **签名与形状准入**：基于运行时Keccak-256严格核验标准UniswapV2与UniswapV3 Swap事件signature与payload字节数（V2=3 topics/128B，V3=3 topics/160B），非标及未知topic一律归类UNKNOWN，不以emitter地址冒充池类型。
- **逐链统计汇总**：
  - **Ronin**：原tx 50笔，日志877条；标准Swap事件126条（V2: 65, V3: 61）；唯一池候选47个（V2: 19, V3: 28）；blockTimestamp完备已标UTC。
  - **Kaia**：原tx 16笔，日志547条；标准Swap事件38条（V2: 24, V3: 14）；唯一池候选19个（V2: 12, V3: 7）；来源无blockTimestamp，首末出现asofUTC如实记为UNKNOWN。
  - **XDC**：原tx 22笔，日志240条；标准Swap事件51条（V2: 2, V3: 49）；唯一池候选10个（V2: 2, V3: 8）；来源无blockTimestamp，首末出现asofUTC如实记为UNKNOWN。
  - **Fraxtal**：原tx 25笔，日志1258条；标准Swap事件142条（V2: 139, V3: 3）；唯一池候选12个（V2: 10, V3: 2）；blockTimestamp完备已标UTC。
  - **四链合计**：标准Swap事件357条，唯一候选池88个（去重按chain+address）。
- **缺状态阻碍与离线UNKNOWN边界（≤5项）**：
  1. **Token绑定缺失**：Transfer日志见到的地址仅为转账候选，无本地官方metadata不能确定token0/token1/decimals，严禁硬编码推断。
  2. **费率与池状态不可知**：未给静态配置或存储槽快照，fee/tickSpacing/current liquidity/reserve0/reserve1全部UNKNOWN，严禁模拟报价。
  3. **实时时钟与块时间缺证**：Kaia/XDC原始tx与receipt未含blockTimestamp，离线无法外推精确UTC发生时刻。
  4. **无Trace/InternalNative无法判闭环**：无法观测合约内部原生代币转移及私有结算，不能离线断定经济闭环或判定竞争bot。
  5. **无法证明活跃度与深度**：仅凭离线有限tx抽样无法推导池当前活跃余额与滑点耐受度。
- **成果交付位置**：
  - 数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024t/{events.json,events.csv,pools.json,pools.csv}`
  - 映射与日志：`provenance_manifest.json`、`stdout.log`
- **治理声明**：G015沿用证据待齐不自定档，三级不冒充父验收Accept，交付仅限于离线索引完成。
