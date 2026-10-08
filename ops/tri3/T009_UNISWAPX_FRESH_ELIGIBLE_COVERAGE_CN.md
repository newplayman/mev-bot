# T009 UniswapX 新鲜期资格与本地全元数据覆盖普查报告

## 1. 执行准则与判据基准说明

- **结论动态性**：所有判定由具体判据变量拼装生成，不预设任何主观结论。结论为负是客观事实，不作粉饰。
- **计算严谨性**：严格禁止以形容词替代计算，所有对比指标均给出具体数值与绝对差值（delta = 0）；无法折算之处显式注明原因。
- **退化发现（Degenerate）**：当前规范 Quoter 成功解析样本量 n = 2。对于总体转化率或市场比率推断，因样本规模远低于大数推断阈值（n < 10），显式标记为 `DEGENERATE`，并彻底排除出全局胜率总裁决。
- **元数据与流动性边界（LOCAL_METADATA_PRESENT != Liquidity）**：本地元数据目录（Local Catalog / Watchlist）存在记录仅证明该交易对在离线图谱中存在池定义，**绝不代表链上实际承接能力或有效流动性深度**。严禁将元数据登记等同于实际承接。
- **历史快照与不可执行声明**：本地全量元数据与候选池清单来源于历史阶段快照（`pools_whitelist.20261005a.json`、`pool_registry_v4keys.20261003r.json` 等），属静态 partial 快照，不具备当前链上可执行性。
- **缺失与未知规范**：池费率缺失或代币精度缺失时，严格标记为 `UNKNOWN` / `None`，严禁假设 fee 0 或默认 18 精度；全篇禁止捏造价格与美元符号估值。
- **环境隔离**：纯本地元数据图谱分析与离线凭证校验，零 RPC/网络交互，零写操作侵入。

---

## 2. 输入清单与来源凭证（Input Manifest）

所有输入文件之路径、文件大小（Bytes）、SHA256 校验和及数据源说明如下表所示：

| 输入标签 (Label) | 路径 (Path) | 字节数 (Bytes) | SHA256 校验和 | 数据源说明 (Source) |
|---|---|---|---|---|
| `canonical_quoter` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_actual_quoter_resolved_success_1218Z.json` | 1920 | `13e78d58f9322dbb07719517cd762adec7b0b20992f6093c479b3c865763fdcd` | Primary 规范解析成功 Quoter 实际结果（含 2 笔真实订单） |
| `fill_matches` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/primary_fill_fresh_snapshot_1220Z/primary_success2_fill_matches.json` | 1888 | `ea3e19949e789d9164381819cb0c8c89007965b4d58fe80f9a5e359e9e4f0da1` | Primary 真实新鲜期链上 Fill 关联日志凭证 |
| `watchlist` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json` | 2476270 | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | T007b 影子输入扩展观察池元数据（有效池 2457 个） |
| `token_registry` | `data/token_registry.json` | 702675 | `fdadb741a421c1857ea75c87120f883dce312861e0040f07137fda41af1a8f44` | 代币元数据注册表数据库 |
| `whitelist` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/pools_whitelist.20261005a.json` | 241612 | `ac0397b34cc0d58a068f76756b307d8245613c24f58187681ac0e2d3e5fc55c0` | 阶段候选池白名单（3606 个池/哈希条目） |
| `tax_cache` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/taxcache_20261007a/rh_tax_probe_cache.engine.20261007a.json` | 563716 | `25333701736ef8971982a43317df0fd3522330f3b2592562452be4aa405b007f` | 阶段税率探测缓存记录 |
| `catalog_manifest` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_eligible_local_catalog_manifest.json` | 1379 | `90c8ee837817456a4d0349c888585d0967fa1739f163cccd84a08b7f54fabb45` | 阶段刷新全量目录清单（历史快照，partial，当前不可执行） |

---

## 3. 普查对象与 Exact Hash Join 凭证关联

### 订单 1：0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910
- **固定高度与状态（Pinned Head）**：
  - 区块高度：`83299775`
  - 区块哈希：`0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8`
  - Nonce 清除状态：`nonce_clear_at_pinned_head = True`
  - 截止时间戳（Deadline）：`1791461326`
- **货币单位（Monetary Units）**：
  - 输入代币：`0x5fc5360d0400a0fd4f2af552add042d716f1d168`（USDG，Global Dollar，精度 UNKNOWN，不默认 18）
  - 输入原始数量：`3930330475` raw units
  - 输出代币：`0x45242320dbb855eea8fd36804c6487e10e97fcf9`（TENDIES，精度 18）
  - 输出原始数量：`782292361378071747674661` raw units
  - 接收者：`0x55e1d60c15174e9e06d7e125169933feace1de46`
  - 价格折算说明：无预言机喂价支持，不进行美元估值换算。
- **链上成交凭证（Onchain Fill Evidence）**：
  - 关联交易哈希：`0xfc5345c1ff8e8bdfb06931be6868eb17245e0a82230ce43dd841f82c200ab1b3`
  - 成交区块高度：`83299776`（16 进制 `0x4f70dc0`，紧跟 pinned head 83299775 后 1 个区块）
  - 日志索引：`0x43`（67）
  - Filler：`0xe0763177d7e80e290fc4fea055fae11f5024f687`

### 订单 2：0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006
- **固定高度与状态（Pinned Head）**：
  - 区块高度：`83299897`
  - 区块哈希：`0xb4134c48a78abed3b0fa57cec73da60e85203a9f8c6a9b3138f4acc1ae111d86`
  - Nonce 清除状态：`nonce_clear_at_pinned_head = True`
  - 截止时间戳（Deadline）：`1791461333`
- **货币单位（Monetary Units）**：
  - 输入代币：`0x56910d4409f3a0c78c64dd8d0545ff0705389870`（Index，The Index，精度 18）
  - 输入原始数量：`376729490485842360445733` raw units
  - 输出代币：`0x0000000000000000000000000000000000000000`（原生代币 ETH）
  - 输出原始数量：`1839265167468428748` raw units
  - 接收者：`0xa69376f6cc35d911741f7e8c0659480a551cd1bc`
  - **原生代币保留与包装提案**：
    - 签名输出声明保留为原生 ETH：`signed_output_preserved_as_eth = True`
    - AMM 路由显式包装提案：`amm_routing_wrapped_proposal = True`，AMM 路径对齐为规范包装代币 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`），交易路由执行完成后附加显式 unwrap 步骤交付原生 ETH。
- **链上成交凭证（Onchain Fill Evidence）**：
  - 关联交易哈希：`0xe47b0ea23494c23f235d5681252c8d798d49e98d306cd9bb0bb1e6a7b148fb1e`
  - 成交区块高度：`83299903`（16 进制 `0x4f70e3f`，紧跟 pinned head 83299897 后 6 个区块）
  - 日志索引：`0x19`（25）
  - Filler：`0xe0763177d7e80e290fc4fea055fae11f5024f687`

---

## 4. 具体交易对本地全元数据覆盖（Concrete Pair Metadata Coverage）

### 4.1 订单 1（USDG <-> TENDIES）覆盖分析
- **标准 V3 直接池缺失性**：
  - `has_standard_v3_direct = False`（官方标准 Uniswap V3 Factory 下无直接 USDG-TENDIES 池）。
  - **元数据覆盖判定（Direct missing V3 not entire pair noLiquidity）**：本地元数据中存在 3 个非标准直接池（2 个 compatible V3，1 个 V4+hooks），因此该交易对在图谱中存在元数据路径，`direct_missing_v3_not_entire_pair_no_liquidity = True`。
  - **裁决标签**：`LOCAL_METADATA_PRESENT: direct_count=3, two_hop_count=4`（仅代表本地元数据存在记录，不作为链上实际承接能力的证明）。
- **直接路径计划（<= 4 Direct Plans）**：
  1. 池 `0x14b23a8482833c87ea60215941fb20ffe044ca37`：
     - Venue: `other_v3_factory_0x5481864d`（Factory: `0x5481864ddd46a2d798df0925c23b7846e776e5e3`）
     - 费率: 3000（30.0 bps），分类: `compatible_v3`，引擎协议状态: `PLANNED_CODEPATH`
  2. 池 `0x857dbd922b72b9643d4ffe9e7268def9be56dd6c`：
     - Venue: `ramses_v3`（Factory: `0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8`）
     - 费率: 20000（200.0 bps），分类: `compatible_v3`，引擎协议状态: `PLANNED_CODEPATH`
  3. 池 `0xfee96a0e7cf4a544f2b42a163eee51be5cb0920f04099ab41662f6d33419a6ab`：
     - Venue: `uniswap_v4`（Singleton 无工厂）
     - 费率: 15000（150.0 bps），Hook: `0x0000000000000000000000000000000000000000`（无定制 Hook，单例原生），分类: `v4_hooks`，引擎协议状态: `PLANNED_CODEPATH`
- **2-hop 路由计划（<= 4 Concrete 2-Hop Plans）**：
  - 选取已知中间代币 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）：
    - 路径 1: `USDG` -> (池 `0x028779ca5d91c7f016acb98e0afa5102f4e436e4` Ramses V3 500) -> `WETH` -> (池 `0x237609918f330add285b8bc5f8f2922283d1c4c5` Uniswap V3 10000) -> `TENDIES`
    - 路径 2: `USDG` -> (池 `0x028779ca5d91c7f016acb98e0afa5102f4e436e4` Ramses V3 500) -> `WETH` -> (池 `0x2aa3a2427721d09df521b24440bec50f44ec7255` Other V3 2000) -> `TENDIES`
    - 路径 3: `USDG` -> (池 `0x028779ca5d91c7f016acb98e0afa5102f4e436e4` Ramses V3 500) -> `WETH` -> (池 `0x3facf288173c4646251bda1c611ee138fa52254a` Other V3 2500) -> `TENDIES`
    - 路径 4: `USDG` -> (池 `0x028779ca5d91c7f016acb98e0afa5102f4e436e4` Ramses V3 500) -> `WETH` -> (池 `0x57ef4615c14d84079c1f807f3503ed3f42fefe36` Other V3 10000) -> `TENDIES`
  - 两跳跳跃连续性（hop continuity）：严格验证 `hop1.token_out == WETH == hop2.token_in`。

### 4.2 订单 2（Index <-> ETH/WETH）覆盖分析
- **标准 V3 直接池存在性**：
  - `has_standard_v3_direct = True`（池 `0xd29893ffac8b29ec4db2cfe0cdb3fe1377c028ff` 属于 Uniswap V3 标准 Factory）。
  - **裁决标签**：`LOCAL_METADATA_PRESENT: direct_count=3, two_hop_count=4`。
- **直接路径计划（<= 4 Direct Plans）**：
  1. 池 `0x2a55f1415a26b5612e7c9a401a862d0692f3d1db`：
     - Venue: `other_v3_factory_0x1ac9db4a`，费率: 10000（100.0 bps），引擎状态: `PLANNED_CODEPATH`
  2. 池 `0x6f2469103a6047f9022229bca0cd71d48facfb44`：
     - Venue: `other_v3_factory_0x16494a80`，费率: 3042（30.42 bps），引擎状态: `PLANNED_CODEPATH`
  3. 池 `0xd29893ffac8b29ec4db2cfe0cdb3fe1377c028ff`：
     - Venue: `uniswap_v3`（Factory: `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`）
     - 费率: 10000（100.0 bps），分类: `standard_v3`，引擎协议状态: `INSTALLED_CAPABILITY`（满足代码安装与具体池费率边界）
- **2-hop 路由计划（<= 4 Concrete 2-Hop Plans）**：
  - 选取已知中间代币 USDG（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`）：
    - 路径 1: `Index` -> (池 `0x1883efafdbc8620604f7d0e83a37a381606ea8c22b62db96f295cabb9c2f0dbf` Uniswap V4 25866) -> `USDG` -> (池 `0x028779ca5d91c7f016acb98e0afa5102f4e436e4` Ramses V3 500) -> `WETH`
    - 路径 2: `Index` -> (池 `0x1883efafdbc8620604f7d0e83a37a381606ea8c22b62db96f295cabb9c2f0dbf` Uniswap V4 25866) -> `USDG` -> (池 `0x0759985d218520b758d257d17c8b1e8050adf42c` Other V3 3000) -> `WETH`
    - 路径 3: `Index` -> (池 `0x1883efafdbc8620604f7d0e83a37a381606ea8c22b62db96f295cabb9c2f0dbf` Uniswap V4 25866) -> `USDG` -> (池 `0x078a1a6a976e9a8fe565eddd69a436725ff79529` Other V3 3000) -> `WETH`
    - 路径 4: `Index` -> (池 `0x1883efafdbc8620604f7d0e83a37a381606ea8c22b62db96f295cabb9c2f0dbf` Uniswap V4 25866) -> `USDG` -> (池 `0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad` Uniswap V4 8388608) -> `WETH`
  - 两跳跳跃连续性（hop continuity）：严格验证 `hop1.token_out == USDG == hop2.token_in`。

---

## 5. 引擎支持与依赖状态标注（Engine Capability & Dependencies）

### 5.1 引擎能力与已安装运行时边界
- **已安装能力（INSTALLED_CAPABILITY）**：
  - 必须同时满足：
    1. 协议核心代码已安装（`uniswap_v3`）；
    2. 工厂地址匹配标准 V3 工厂；
    3. 具体池输入参数边界完备（费率大于 0 且有效已校验）；
  - 仅拥有工厂地址来源**不能**判定为已安装运行时。
- **计划代码路径（PLANNED_CODEPATH）**：
  - `uniswap_v4`（支持 V4 单例与 Hook 执行）。
  - `ramses_v3` 与第三方 V3 兼容工厂。
  - `v2` 兼容池。
  - 缺少具体输入参数边界的标准 V3 池。
- **观察池与白名单独立成员判定**：
  - 仅存在于 `extra_registries` 的池其 `watchlist_present` 严格置为 `False`。
  - 存在于 `pools_whitelist.20261005a.json` 的池其 `whitelist_present` 置为 `True`。

### 5.2 报价前置依赖项清单（Pre-quote State Dependencies）
- `fee_bps_verified`（池费率 bps 校验）
- `pool_unlocked`（合约无死锁）
- `current_sqrt_price_x96`（当前实时价格开方根点数）
- `active_liquidity`（当前有效区间流动性）
- `tick_current`（当前价格 tick）
- 对携带非零 Hook 的 V4 池，附加依赖 `hook_permissions_and_state_<hook_address>`。

---

## 6. 统计核验与差值汇总表

| 普查检验指标 | 实际值 | 目标值 | 绝对差值 (Delta) | 状态裁决 |
|---|---|---|---|---|
| 规范 Quoter 成功订单数 | 2 | 2 | 0 | EXACT_MATCH |
| Nonce 清除订单数 | 2 | 2 | 0 | ALL_NONCE_CLEARED |
| 链上 Fill 关联凭证数 | 2 | 2 | 0 | ALL_FILL_MATCHED |
| 直接路径覆盖订单数 | 2 | 2 | 0 | ALL_DIRECT_COVERED |
| 2-Hop 路径覆盖订单数 | 2 | 2 | 0 | ALL_TWOHOP_COVERED |
| 样本总体推断率判据 | DEGENERATE (n = 2 < 10) | - | - | EXCLUDED_FROM_DECISION |

### 裁决总结
- 两笔订单在各自 pinned head 均确证为 `nonce_clear_at_pinned_head = True`，并在随后区块（+1 及 +6 区块内）被实际链上 Fill。
- 订单 1（USDG-TENDIES）无标准 V3 直接池，但通过 3 个第三方 V3 及 V4 直接池，以及经由 WETH 的多条 2-hop 路由实现完整元数据覆盖；确证「缺失标准 V3 并不等同于该对无本地元数据」。本地元数据存在（`LOCAL_METADATA_PRESENT`）不代表链上流动性承接能力。
- 订单 2（Index-ETH）拥有标准 V3 直接池（已安装引擎能力），输出要求为原生 ETH，严格保留原生签名输出并通过 WETH 显式包装路由达成。
- 全套 17 项边界单元测试与反转测试（含 extraonlypool watchlistFalse、defaultmissing、boolfalse、metadata!=liquidity、缺addr0拒）全部通过（耗时 0.05s）。
