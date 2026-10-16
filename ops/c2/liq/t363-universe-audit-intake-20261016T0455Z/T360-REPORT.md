# T360 K1宇宙R2数据首轮独立审查报告

### 1. 任务与执行元数据
- **任务编号**: T360 (业务T352/T349) K1宇宙R2数据首轮非作者独审 (第1档第2次/独审第1轮).
- **作者与复核者**: author actual_pid=73255 (wt-liq-universe-quality-r2); reviewer actual_pid=7748 (读取自 CONTROLLER/dispatch.json), 独立非作者审查.
- **候选原件**: Mac ROOT `wt-liq-universe-quality-r2-20261016T035544Z/evidence-20261016T035544Z`, universe.json SHA256 `8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e`, 差值=0.

### 2. 8输入来源逐SHA与全量人口覆盖 (定向项1)
- **8输入SHA核验**: 全部8项SHA差值=0 (route_exec 491行/491tx/357池, comp_rows 203行/203tx/230池, exec_events 203行/203tx, stage1c 1616行/1616tx/223池, stage3 353行/353tx/113池, cand 1616项/1616tx/223池, r5 56项/56tx/62池, v2_fee 83行/SHA `5595032f...`).
- **R5真实条数**: 实际解析56条 (非硬编码, 差值=0).
- **203笔K1 exec_events逐事件覆盖核验**:
  - 全量分布: COMPLETE=79笔 (38.916%), PARTIAL=114笔 (56.158%), MISSING=10笔 (4.926%), 合计203笔 (差值=0).
  - 逐日COMPLETE覆盖: 10-08: 19/47 (40.426%), 10-09: 5/19 (26.316%), 10-10: 14/21 (66.667%), 10-11: 8/25 (32.000%), 10-12: 7/26 (26.923%), 10-13: 5/17 (29.412%), 10-14: 21/48 (43.750%).
  - 对照案例: COMPLETE `0x53086782...` (2 legs全支持: V2 0x8803...+V3 0x52e6...); PARTIAL `0x12b2e88b...` (1 leg V3 0x52e6...支持, 1 leg V4 0x8366...缺Initialize排除); MISSING `0x188df640...` (2 legs: V4 0x8366...缺Initialize + V2 0x002e...未验证工厂排除).

### 3. 请求抽核与5池字节级重解码 (定向项2)
- **3批独立raw req/resp抽核**: 另选seq 20, 50, 90 (与作者1/61/119独立), 16 calls/批. 重构req_sha256差值=0, 磁盘resp_sha256差值=0.
- **5池字节重解码覆盖**:
  1. V3 fixture `0x52e65B17...`: token0/1 match, factory match, fee_pips=100 (差值=0), tick_spacing=1 (差值=0), code非空.
  2. V2 fixture 30bps `0x8803c117...`: token0/1 match, factory `0x8bce...` match, fee_bps=30 (差值=0), code非空.
  3. V3非fixture `0x0275eD9A...`: token0/1 match, factory `0x1f7d...` match, fee_pips=10000 (差值=0), tick_spacing=200 (差值=0), code非空.
  4. V2 0bps `0x4c84F2CF...`: token0/1 match, factory `0xc802...` match, fee_bps=0 (差值=0), code非空.
  5. V2 25bps `0x2283688c...`: token0/1 match, factory `0xa95d...` match, fee_bps=25 (差值=0), code非空.
- **安全约束**: 所有支持池 token0 != token1 成立 (差值=0); code长度>2字节成立 (差值=0). engine_compatible未实证保持UNKNOWN.

### 4. V2费率表与V4排除边界 (定向项3、4)
- **V2表确权**: 表SHA `5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65`, 33池逐factory原getter绑定 (0x8bce... 28池/30bps, 0xa95d... 1池/25bps, 0xc802... 4池/0bps). 证明层级为"静态表匹配metadata", 0bps工厂定性为静态表K检查证明而非新链RPC. 16池因未验证工厂排除入fee_unverified.
- **V4排除**: 121池因缺链上Initialize证明排除入missing_initialize_evidence, 368池hook!=0排除, 45池缺key排除. 抽样验证原生ETH (currency0=0x000...000) 未伪称为WETH, 仅标为calldata推得.

### 5. Schema包装与evidence_ref可追溯性 (定向项5)
- **Schema包装不兼容**: R2顶层为supported_pools/excluded_pools, R1为pools/excluded, 两者wrapper key不兼容 (差异已标明). SCHEMA声明了v3.1 Rust类型映射, 但未与一级v3.1 loader实调, 建议一级显式增加映射适配.
- **evidence_ref定位**: 抽样索引evidence.jsonl第3行, 确切定位原始请求/响应/字段, 追溯差值=0.

### 6. Collector安全离线单测与双轨裁决 (定向项6)
- **离线安全单测**: 新目录隔离运行test_collector_safety_extended.py (10/10 PASS) 与原单测 (6/6 PASS). 验证failurepacer fail-closed, loopback 8547限定, 禁用proxy, 拦截302 redirect, 单响应16MiB cap, 拦截seq gap, 拦截同seq覆盖 (FileExistsError), 2次连续正常恢复.
- **缺口记录**: 发现collector未在本地校验batch内重复call id; 错误抛出后self.seq已递增可能在重试时产生seq gap.
- **双轨裁决**: 判据退化检测=False (总候选850>0, 支持299>0, 事件203>0). 动态装配裁决:
  - `registry_metadata` = ACCEPT_REGISTRY_METADATA_ONLY_NO_CAPITAL_RELEASE
  - `collector_safety` = ACCEPT_OFFLINE_SAFETY_AUDIT_NO_LIVE_NETWORK
  - `capital_release` = STRICT_REJECT_NO_CAPITAL_RELEASE (production_eligible全false, 严禁放行资金).
