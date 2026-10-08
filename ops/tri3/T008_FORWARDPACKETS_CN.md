# T008 离线双池并行路线可执行实验数据包 (FORWARD PACKETS)

## 1. 核心架构与第一性原理

本任务严格基于全量 12,403 笔原始 Basis 交易数据（`T005_basis.jsonl`），独立原始重构满足低调用方分布（$\text{from} \le 5$）、最小有效样本（$n \ge 5$）且共享池上下文极低（$\text{sharedpoolcontext} \le 10$）的 6 条双池并行路线，构建 6 个彼此严格不相交（12 leg incidences disjoint, 0 重复池）且与真实 Rust 引擎架构（Commit `9c6884f0f1c923ffa84c197da8913b9856125939`）完全对齐的离线固化实验数据包（Frozen Forward Packets）。

### 核心约束与审计公理
1. **零预写死结论**：脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量动态拼装、能随数据翻转；明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止形容词替代精确计算**：任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与数值差；无法换算则显式标注「无法折算，原因是 X」。
3. **退化判据显式隔离**：对样本量 $n < 5$ 或分母接近 0（$< 10^{-9}$）的指标显式标记为 `DEGENERATE`，并排除出总裁决。
4. **严格两池闭包与无联合体污染**：每个数据包的监视列表（`watchlist.json`）仅包含自身 2 个池、1 个交易对、1 个组合（1 pair, 1 combo, 2 pools, 0 incidental pools），绝对禁止将 12 个池合并为联合体引入额外交易对。
5. **执行身份严格隔离**：
   - Public Owner / 调用方身份：`0x25fdb76eb2208a6f03231ef3fc8076cabd316726`。
   - On-chain Executor 合约身份：`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
   - 严禁将 Owner 标记为 Executor，二者地址严格不相等，混淆判据恒为 `False`。
6. **9c 源码与协议规范保真**：
   - 遵循 `rh_replay/src/types.rs` 中 `ExportedWatchlist` 与 `PairIndex` 加载规范。
   - 原生与封装地址：原生零地址 `0x0000000000000000000000000000000000000000` 保持 raw 原生值；假想的 0x0 -> WETH 归一化必须显式独立声明，不作为当前证据；USDG（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`）严禁别名为 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）。
   - V4 Hooks 哨兵：未配置或零地址 hooks 统一设为 `0x0000000000000000000000000000000000000000`；严禁使用 V4 PoolManager 单例地址（`0x8366a39cc670b4001a1121b8f6a443a643e40951`）冒充池哈希标识符。
   - 协议 venues 严格来源于 raw basis。严禁伪造未受支持的手续费或代币符号。
7. **5 项输入文件哈希冻结**：
   每个数据包包含 5 项输入文件：
   - `watchlist.json`：独立生成的双池监视列表。
   - `pool_whitelist.json`：仅含该路线 2 个池的白名单列表。
   - `pair_persistence.json`：基线快照不可变只读副本。
   - `plan_config.json`：基线快照不可变只读副本。
   - `tax_cache.json`：基线快照不可变只读副本（当前未通过运行时认证）。
8. **Supervisor validate_config 地面真值检验**：
   使用 `wt-census-t007m-cleanupsignals`（Commit `e962f3aa0610e306ba1f85691413022ab9417f83`）的 `validate_config` 源码作为地面真值模式，离线校验每个数据包的 `experiment_config.json`。
9. **未来路径声明与零文件删除**：
   配置仅指向未来远端路径 `/data/census_work/t008_forward_<id>/inputs` 与 `/data/hotpath_gates/9c.../rh-engine-shadow`。测试与生成过程中严禁调用 `os.unlink`、`os.remove`、`shutil.rmtree`，所有临时 fixtures 严格保留在外部 TMPDIR。
10. **执行状态声明**：数据包生成本身处于 `PLANNED_NOT_RUN` / `DATA_PROPOSAL_ONLY`，授权释放字段为 `null`，不进行任何远端暂存或在线执行。

---

## 2. 6 条并行路线独立重构事实与优先级排序

基于 `T005_basis.jsonl` 原始元数据独立提取出的 6 条合格双池并行路线按照如下优先级规则排序：
- **诊断优先级（第一梯队）**：纯净无 Hook 的同构池对优先，用于基线引擎报价与状态同步诊断。
  - Rank 1: `packet_01_diag_v4v4`（两池均为 nonhook Uniswap V4）
  - Rank 2: `packet_02_diag_v3v3`（两池均为 plain Uniswap V3 / Ramses V3）
- **条件优先级（第二梯队）**：触碰 Hooked V4 或 V2 协议的路线，按已知现金收益降序排列，显式声明为条件性路线。
  - Rank 3: `packet_03_cond_V2_hookV4`
  - Rank 4: `packet_04_cond_V2_plainV3`
  - Rank 5: `packet_05_cond_hookV4_plainV3`
  - Rank 6: `packet_06_cond_hookV4_plainV3`

### 6 个数据包事实总览

| 编号 | Packet ID | 类别 | 池对 (Pool 0 / Pool 1) | Token 资产对 | 协议组合 | $n$ | $\text{from}$ | $\text{ctx}$ | 已知净收益 (USD) | 未知笔数 | 诊断状态 |
| :---: | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **P1** | `packet_01_diag_v4v4` | 诊断类 | `0x0a81a8...`<br>`0xcf49aa...` | `0x238e40...`<br>USDG | `nonhookV4+nonhookV4` | 5 | 5 | 6 | 0.0893132418879537747 | 0 | `DIAGNOSTIC_NONHOOK_V4_V4` |
| **P2** | `packet_02_diag_v3v3` | 诊断类 | `0x1cd650...`<br>`0x9b977d...` | USDG<br>`0x9b2357...` | `plainV3+plainV3` | 5 | 5 | 8 | 0.072643140870796960 | 0 | `DIAGNOSTIC_PLAIN_V3_V3` |
| **P3** | `packet_03_cond_V2_hookV4` | 条件类 | `0x590eb1...`<br>`0xec6372...` | WETH<br>`0xc72c01...` | `other_v2_0x8bceaa40+uniswap_v4` | 59 | 5 | 7 | 1.1111721128655206661 | 0 | `CONDITIONAL_HOOK_OR_V2` |
| **P4** | `packet_04_cond_V2_plainV3` | 条件类 | `0x0d3a56...`<br>`0xe53377...` | WETH<br>`0x56a98d...` | `other_v2_0x8bceaa40+uniswap_v3` | 11 | 4 | 8 | 0.133110498879676292 | 3 | `CONDITIONAL_HOOK_OR_V2` |
| **P5** | `packet_05_cond_hookV4_plainV3` | 条件类 | `0xd77dcd...`<br>`0xf50165...` | WETH<br>`0xc0f1a4...` | `uniswap_v4+uniswap_v3` | 5 | 3 | 4 | 0.047197331707769818 | 0 | `CONDITIONAL_HOOK_OR_V2` |
| **P6** | `packet_06_cond_hookV4_plainV3` | 条件类 | `0x7d8481...`<br>`0xfbadff...` | `0x3df364...`<br>USDG | `uniswap_v3+uniswap_v4` | 5 | 5 | 9 | 0.0213289087049666201 | 0 | `CONDITIONAL_HOOK_OR_V2` |

---

## 3. 12 池腿不相交性 (Disjointness) 与闭包审计

在生成的 6 个数据包中共计提取出 12 个池腿（$6 \times 2 = 12$）：

| 检查项 | 实际计算值 | 预期基准值 | 差值 | 判定结果 |
| :--- | :---: | :---: | :---: | :--- |
| 总池腿出现次数 (Total pool leg incidences) | 12 | 12 | 0 | 完全一致 |
| 去重后唯一池数量 (Unique pool count) | 12 | 12 | 0 | 完全一致 |
| 跨数据包池重叠数 (Cross-packet pool collisions) | 0 | 0 | 0 | 严格不相交 (Disjoint) |
| 每个数据包包含池数 (Pools per watchlist) | 2 | 2 | 0 | 严格双池隔离 |
| 每个数据包包含交易对数 (Pairs per pair_index) | 1 | 1 | 0 | 严格单交易对闭包 |
| 12 池联合体污染 (12-pool union additional pairs) | 0 | 0 | 0 | 无额外交易对污染 |

---

## 4. 输入文件固化与 SHA256 清单 (Immutable Hashes)

每个数据包目录结构统一如下：
```text
T008_offline_forwardpackets/
├── packet_01_diag_v4v4/
│   ├── experiment_config.json
│   ├── packet_manifest.json
│   └── inputs/
│       ├── pair_persistence.json
│       ├── plan_config.json
│       ├── pool_whitelist.json
│       ├── tax_cache.json
│       └── watchlist.json
├── packet_02_diag_v3v3/...
├── packet_03_cond_V2_hookV4/...
├── packet_04_cond_V2_plainV3/...
├── packet_05_cond_hookV4_plainV3/...
├── packet_06_cond_hookV4_plainV3/...
├── t008_forward_packets_index.json
└── worker_delivery.json
```

### 4.1 基线不可变快照文件哈希
所有数据包中引用的 3 项基线快照文件哈希保持严格一致：
- `pair_persistence.json`: `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` (54,230,145 字节)
- `plan_config.json`: `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` (797 字节)
- `tax_cache.json`: `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` (600,536 字节)

### 4.2 独立生成文件哈希清单

| Packet ID | `watchlist.json` SHA256 | `pool_whitelist.json` SHA256 |
| :--- | :--- | :--- |
| `packet_01_diag_v4v4` | `47bf906ea345541f29893f15ef9d7a1dbe6ce92f26a843d7f55de21eb3536328` | `be6674929ec738e4b8bd6394572bde6e781d52478134fd84903afa4d0eddea7d` |
| `packet_02_diag_v3v3` | `da44b20fc6c39178385ff21356f916fb29654efc14a2f9001b964344fe38da64` | `9b32bf5a92a54fb72a1e0586e0fc21da421f24d1a1cb2c2c6fe9bf767b45bbbf` |
| `packet_03_cond_V2_hookV4` | `a9b5f9015c92c974c82b1cf56b8e8f8102a0a2df367f08c5c7db66e60b2eb2ca` | `dff673feff121fa208c772e0aebaa788a56241a8775aa7d018cb1eb719266120` |
| `packet_04_cond_V2_plainV3` | `db0b0805174092b70f074d2847d07943d3e69f88d7575dfa3d31df0a51c41617` | `f31206f3661be4d8eb348f92161a0624ce3438e788bc5f67bece2019468903c6` |
| `packet_05_cond_hookV4_plainV3` | `b68aa4bf68ae24f5a2f1a63cb73dd98150a00609bcf7e1c12140eeb2e258a5c3` | `e2a4be5a9a13bdf25b29b46ee3873ea26ae4116ba997576f6b3e71d3a5a8f0ad` |
| `packet_06_cond_hookV4_plainV3` | `bc9f4ae09f90f230da3bf27494bf0d53664c39833cbef78dbb70bcdd222aa894` | `7be2901c5ba9d1ba95e0c8b6711818ea1b0da7c6ae184db2cb8b628dfca1153d` |

---

## 5. Supervisor validate_config 地面真值与变异测试

使用 `wt-census-t007m-cleanupsignals` 中的 `validate_config` 函数对所有数据包生成的 `experiment_config.json` 进行了离线验证：

1. **正向离线校验**：
   - 6 个数据包的 `experiment_config.json` 全部通过 `validate_config(cfg, enforce_paths=False)` 检验。
   - 校验通过率：$6/6 = 100\%$。
2. **变异失效拦截测试**：
   - **缺失输入文件**：故意移除 `input_sha256` 中的 `watchlist.json`，正确抛出 `ValueError("CONFIG_INVALID_INPUT_FILE_DIGEST_watchlist.json")`。
   - **非法 SHA 长度**：将 SHA 改为 63 字符，正确被拒绝。
   - **意外引入 Legacy 二进制**：在 `binaries` 中加入 `legacy` 节点，正确抛出 `ValueError("CONFIG_UNEXPECTED_LEGACY_BINARY...")`。
   - **混淆 Owner 与 Executor**：若设置 `owner_address == executor_contract`，正确触发身份混淆保护拦截。

---

## 6. 固化源宗系 (Frozen Source Lineage)

| 构件项 | 固化依据与哈希 |
| :--- | :--- |
| **Git 源码提交** | `9c6884f0f1c923ffa84c197da8913b9856125939` |
| **Supervisor 源码提交** | `e962f3aa0610e306ba1f85691413022ab9417f83` |
| **Block-Final 二进制 SHA256** | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` |
| **未来输入挂载目录** | `/data/census_work/t008_forward_<id>/inputs` |
| **未来二进制执行路径** | `/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow` |
| **Public Owner 地址** | `0x25fdb76eb2208a6f03231ef3fc8076cabd316726` |
| **On-chain Executor 合约** | `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d` |

---

## 7. 测试套件与零删除合规证明

测试套件位于 `tools/chain_census/test_t008_forwardpackets.py`，执行结果如下：
```text
Ran 11 tests in 0.890s

OK
```
11 项测试完整覆盖：
1. 6 个数据包与 12 池腿严格不相交（12 leg incidences disjoint）。
2. 9c 监视列表模式与单交易对闭包（ExportedWatchlist / PairIndex）。
3. 原始元数据等价性核对（T005_basis 权威性）。
4. 5 项输入文件哈希冻结。
5. 优先级排序（诊断优先，条件在后）。
6. 执行身份隔离（Owner != Executor）。
7. Supervisor `validate_config` 离线校验与变异拦截。
8. 变异元数据与池重复非法性。
9. 源码宗系真实 Git 字节与提交冻结。
10. 退化判据自动标记与动态结论拼装。
11. 零文件删除原则（保留 fixtures，严禁 unlink/remove/rmtree）。
