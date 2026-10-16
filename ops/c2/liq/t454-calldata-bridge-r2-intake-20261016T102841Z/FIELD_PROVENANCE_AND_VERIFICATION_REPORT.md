# 最小离线 Calldata 桥逐字段来源表与核验报告

> **执行批次**：`wt-liq-t449-calldata-bridge-agy-r2-20261016T101323Z`  
> **时间戳**：`2026-10-16T10:13:23Z`（本地对应时区 2026-10-16 18:23）  
> **执行角色**：三级工程师（第一档第2次迭代，授权写码+离线测试）  
> **审计底线**：0 RPC、0 网络连接、0 密钥、0 签名、0 提交、禁止任何删除操作。

---

## 一、 执行摘要与交付结论

根据一级 T1J 10:06 裁定，本任务构建最小离线 Calldata 桥，用于连接真实 Nodestate would-send 记录并重建 `ArbExecutorV3.executeArbN` 调用的最终未签名 calldata。该模块产出标准 `calldata_bridge.v1` 架构，同时向 POSTHOC-lite 与 T447 最小 sender 提供通用稳定接口，两端共享单一冻结源，不维护两套代码。

### 核心结论速览：
1. **真实数据（N89990566 和 N89991226）核验**：
   - **宏观字段 100% 确定**：`event_id`、`block`、`owner`、`target`、`quote_token`、`amount_in_wei`、`min_profit_wei`（由 `gas_cost + safety_margin` 唯一确定）、`deadline`（由 `head_ts_s + 60` 唯一确定）、`max_block_number`。
   - **路由拓扑与参数 100% 确定**：每腿的 `venue`、`pool`、`token_in`、`token_out`、`zero_for_one`、`sqrt_price_limit_x96`（V3 按 zero_for_one 赋极限值，V2 为 0）、`pool_key`（V2 严格编码为 `abi.encode(uint24 feeBps)` 单 word，V3 为空）。
   - **尾腿 minOut 100% 确定**：最后一腿输出直接由 `discovery.amount_out_wei` 经 `haircut(amount_out) = amount_out - amount_out * 10 // 10000` 唯一计算得出。
   - **关键缺项（MISSING）**：在真实日志 `nodestate-events-would-send-selected.jsonl` 中，**中间腿的前缀报价输出（prefix quotes 即 `outs[0..N-2]`）以及当时的池历史储备（pool reserves / tick windows）原件并未保存**。
   - **裁定与原则**：严禁暴力碰哈希或主观猜测中间腿数值。桥实现严格遵循 Fail-Closed 原则，检测到中间腿缺项时准确输出 `missing_fields` 并标记 `bound_status: "UNKNOWN"`，绝不伪造 PASS。
2. **合成正例与负例 100% 验证**：
   - 合成正例在提供完整中间腿时，ABI 编码器精确还原 calldata，长度与 SHA256 100% 匹配，状态为 `BOUND`；
   - 安全生成 `cd0`（minProfit=1）补丁，经 ABI roundtrip 验证，仅在第 132 字节 offset 修改该字，其他 100% 保持不变；
   - 错 SHA、错 bytes、缺字段、坏 ABI 均 100% 安全拒绝；
   - 离线网络审计拦截器（`sitecustomize.py`）经单元测试验证，可物理拦截任何 socket 外连。

---

## 二、 冻结源码与输入文件 SHA256 校验清单

所有规则与逻辑严格对标冻结文件，逐项比对哈希值：

| 文件类别 | 文件路径 / 名称 | 字节大小 | SHA256 校验哈希 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **冻结规则源码** | `frozen-source/g2_calldata.rs` | 24,168 | `fa94e00f53e306afc537c51bb71c899b8c138cf071b18a78f2764fbb560d4224` | 校验通过 |
| **冻结规则源码** | `frozen-source/g2_universe.rs` | 134,362 | `c04ea7fdc0f2f2940bffdbd0d2e4f87698a73ec1f97ed47cf4056e4e2f37b90c` | 校验通过 |
| **冻结规则源码** | `frozen-source/bin/g2_live_shadow.rs` | 138,998 | `f3cd5b0b505ae831195b7c0da7becdd46ec158881c2f964519021333e1a623f0` | 校验通过 |
| **真实输入清单** | `INPUTS.json` | 372 | `2e3128b2f3341d24255f7943fdfbdaae34f67db3326b9240e749c990b580cbf0` | 校验通过 |
| **真实日志** | `nodestate-would-send-journal.jsonl` | 597 | `707e5201992d7e64901f3f24b4375f9d93557bfc3d5d6ca577caec83e185211f` | 校验通过 |
| **真实日志** | `nodestate-events-would-send-selected.jsonl` | 12,252 | `ef6aff0fa918153f99f9db71f25813ccd61d3ff50b1244df8c185c131d024efd` | 校验通过 |

---

## 三、 逐字段来源表（Field Provenance Table）

以下表格针对两笔真实交易（N89990566 与 N89991226）逐字段追踪其来源、计算规则、还原状态及已知值：

| 字段名称 | 目标 ABI / 协议位置 | 还原规则与数学公式 | 真实事件 N89990566 取值 | 真实事件 N89991226 取值 | 来源可靠性与状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `event_id` | 桥追踪字段 | 来自 journal / selected event | `89990566:nodestate` | `89991226:nodestate` | **完全确定**（直接存留） |
| `block` | 触发区块高度 | `event.block` | `89990566` | `89991226` | **完全确定**（直接存留） |
| `owner` | 交易调用者 (from) | 合约 Owner 常量 | `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a` | `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a` | **完全确定**（代码硬编码） |
| `target` | 目标执行合约 (to) | 部署的 ArbExecutorV3 合约地址 | `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` | `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` | **完全确定**（代码硬编码） |
| `value0` | 交易以太坊金额 | 闪电贷套利无需外部转入 ETH | `0` | `0` | **完全确定**（0 ETH） |
| `quote_token` | ArbPlanN.tokenQuote | WETH 规范地址 | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | **完全确定**（首尾一致） |
| `amount_in` | ArbPlanN.amountIn | `discovery.amount_in_wei` | `6372425715466391` | `5785646257353647` | **完全确定**（直接存留） |
| `minProfit` | ArbPlanN.minProfit | `sim.gas_cost_wei + sim.safety_margin_wei` | `17605440368000 + 4106220136873 = 21711660504873` | `9377658270000 + 1705041729671 = 11082699999671` | **完全确定**（公式唯一推导） |
| `deadline` | ArbPlanN.deadline | `head_ts_s + 60` | `1792144819 + 60 = 1792144879` | `1792144886 + 60 = 1792144946` | **完全确定**（公式唯一推导） |
| `maxBlock` | ArbPlanN.maxBlockNumber | `sim.max_block_number` (或 `block + 8`) | `89990574` | `89991234` | **完全确定**（直接存留） |
| `legs.len` | ArbPlanN.legs 数量 | `len(discovery.legs)` | `4` | `2` | **完全确定**（直接存留） |
| `leg[i].venue` | Leg.venue | V2=2, V3=3, V4=4 | `[3, 3, 2, 3]` | `[2, 3]` | **完全确定**（直接存留） |
| `leg[i].pool` | Leg.pool | `discovery.legs[i].pool` | `[0xd784..., 0x153c..., 0xee8d..., 0x851d...]` | `[0xc619..., 0x18ab...]` | **完全确定**（直接存留） |
| `leg[i].token_in/out` | Leg.tokenIn/tokenOut | `discovery.legs[i].token_in/token_out` | 完整代币流动闭环 | 完整代币流动闭环 | **完全确定**（直接存留） |
| `leg[i].zero_for_one` | Leg.zeroForOne | `discovery.legs[i].zero_for_one` | `[True, True, True, False]` | `[True, False]` | **完全确定**（直接存留） |
| `leg[i].sqrt_limit` | Leg.sqrtPriceLimitX96 | V2=0; V3: zfo? MIN_SQRT : MAX_SQRT | `[4295128740, 4295128740, 0, MAX_SQRT]` | `[0, MAX_SQRT]` | **完全确定**（规则唯一映射） |
| `leg[i].pool_key` | Leg.poolKey | V2: `abi.encode(feeBps)`; V3: `0x` | `[0x, 0x, 0x..001e, 0x]` (fee=30) | `[0x..0000, 0x]` (fee=0) | **完全确定**（规则唯一映射） |
| `leg[last].min_out` | 尾腿 Leg.minOut | `amount_out_wei - amount_out_wei * 10 // 10000` | `6407074428918295` | `5796893977975707` | **完全确定**（公式唯一计算） |
| `leg[0..N-2].min_out` | 中间腿 Leg.minOut | `hc(prefix_quote(edges[..=i]))` | **未存**（需第0, 1, 2腿报价） | **未存**（需第0腿报价） | **MISSING（原件未存）** |
| `calldata_sha256` | 最终完整 calldata 哈希 | `would_send.calldata_sha256` | `a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5` | `f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269` | **基准对比哈希**（journal 已存） |
| `calldata_bytes` | 最终完整 calldata 长度 | `would_send.calldata_bytes` | `1572` | `932` | **基准对比长度**（journal 已存） |

---

## 四、 MISSING 字段清单与待采最小值

### 1. 确实缺失字段的根因分析
在影子进程运行时（见 `g2_live_shadow.rs` 行 804-810）：
```rust
let edges = edges_of(legs);
let mut outs: Vec<U256> = Vec::with_capacity(legs.len());
for i in 0..legs.len() - 1 {
    match quote_multi_leg_with_mode(&edges[..=i], *amt_in, &g, &disc.input.pool_states, &disc.input.tick_windows, disc.input.v2_fee_table.as_ref(), true).ok() {
        Some(o) => outs.push(o),
        None => { quote_ok = false; break; }
    }
}
outs.push(*amt_out);
let specs = leg_specs(disc, legs, &outs);
```
上述代码表明：
- 每个中间腿的 `min_out` 取决于该腿在当前区块池状态下的中间输出 `outs[i]`，再做 10 bps 滑点截断 (`hc(outs[i])`)。
- 当事件序列化为 `discovery` 时，日志仅序列化了全局输入的 `amount_in_wei`、最终输出的 `amount_out_wei` 以及 `legs` 的拓扑结构（pool/token/zfo/fee），**未将 `outs` 数组或中间腿的 `min_out` 写入 `discovery` 字典**。
- 日志中的 `pools_with_state: 284` 仅记录了状态计数，池的具体 reserves / ticks 亦未全量记录在 selected 事件中。

### 2. 待采最小值清单（若后续需 100% 绑定）
若一级决定未来需精确重现真实的 1572 字节与 932 字节完整 calldata 并达成 `BOUND`，所需采集的**最小数据量**为：
1. **方案 A（最优，仅需中间数值）**：
   - 针对 N89990566：记录 3 个中间腿输出 `outs[0]`, `outs[1]`, `outs[2]`（或直接记录 3 个 `min_out_wei` 数值）。
   - 针对 N89991226：记录 1 个中间腿输出 `outs[0]`（或直接记录 1 个 `min_out_wei` 数值）。
2. **方案 B（历史状态重放）**：
   - 区块 89990566 时对应的 4 个池（`0xd784...`, `0x153c...`, `0xee8d...`, `0x851d...`）在交易执行前的储备与 tick 数据。
   - 区块 89991226 时对应的 2 个池（`0xc619...`, `0x18ab...`）在交易执行前的储备与 tick 数据。

### 3. Fail-Closed 决策与合规裁定
根据一级规定：“绝不能猜中间腿out/滑点/费率/截止，也不能为碰SHA暴力试数。需要历史池状态/报价才能恢复却原件未存，则输出准确MISSING字段清单与待采最小值，不伪PASS、不联网，先交一级裁。”
本桥输出明确的 `missing_fields` 清单，标记 `bound_status: "UNKNOWN"`，**不喂下游未证数据，不报虚假通过率**。

---

## 五、 桥核心架构与安全隔离实现

### 1. `bridge.py` 核心组件
- **`encode_exec_arb_n`**：完全按照 `g2_calldata.rs` 的字节布局编码，严格校验：
  - selector: 4 字节 (`0xac832dd5`)；
  - ArbPlanN 偏移量: 32 字节；
  - ArbPlanN 头部: 6 个静态字（legs 偏移 192、tokenQuote、amountIn、minProfit、deadline、maxBlockNumber）；
  - legs 数组：长度字 + 各元素偏移字表 + 各 Leg 结构体数据；
  - Leg 结构体：8 个静态字 + poolKey 长度字 + 动态数据及 32 字节零填充。
- **`make_cd0`**：
  - 在最终 calldata 确定后，生成专供 POSTHOC 模拟的 `cd0`；
  - 仅替换 offset 132（`4 + 32 + 3 * 32`）处的 `minProfit` 字为 1；
  - 严格校验前后所有字节完全相同，并经过 `decode_plan` 反解双向验证。
- **Fail-Closed 判定器**：
  - 任何缺少字段、哈希不符、长度不符、ABI 格式错误均返回 `bound_status: "UNKNOWN"`，并附带详细 `reason`。

### 2. 离线网络拦截（`sitecustomize.py`）
为杜绝任何形式的外连，编写了安全审计钩子：
```python
def audit_hook(event, args):
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
        raise PermissionError(f"[OFFLINE GATE] Network connection attempt blocked by audit hook: {event}")
    if event.startswith("http.") or event.startswith("urllib."):
        raise PermissionError(f"[OFFLINE GATE] Outbound HTTP attempt blocked by audit hook: {event}")
```
单元测试 `test_06_security_isolation_audit_hook` 验证：尝试发起任何网络连接时立即抛出 `PermissionError`，物理阻断一切网络泄露。

---

## 六、 离线测试集与执行验证

运行 `python3 test_bridge.py -v` 的全部 6 项测试均 100% 通过（耗时 0.004 秒）：

```text
test_01_real_events_field_provenance_and_fail_closed ... ok
  -> 验证真实两行输入字段提取无幻觉，中间腿缺失准确识别，Fail-closed 输出 UNKNOWN。
test_02_synthetic_positive_2_legs_bound_and_cd0 ... ok
  -> 验证 2 腿合成正例，SHA256 与 932 字节 100% 匹配，状态 BOUND，安全生成 cd0 (minProfit=1)。
test_03_synthetic_positive_4_legs_bound ... ok
  -> 验证 4 腿合成正例，SHA256 与 1572 字节 100% 匹配，状态 BOUND。
test_04_synthetic_negative_sha_and_bytes_mismatch ... ok
  -> 验证篡改哈希或字节数被 Fail-closed 拦截，拒绝输出 BOUND。
test_05_synthetic_negative_missing_fields_fail_closed ... ok
  -> 验证缺失 route 等必要字段被 Fail-closed 拦截。
test_06_security_isolation_audit_hook ... ok
  -> 验证网络审计钩子严格生效，拒绝一切 socket.connect。
```

---

## 七、 交付物清单与校验哈希

所有生成的文件仅写入指定目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t449-calldata-bridge-agy-r2-20261016T101323Z/evidence-20261016T101323Z`，接口描述文件另按要求抄送工作区根目录供跨工件共享：

| 产物文件 | 路径 | 作用描述 |
| :--- | :--- | :--- |
| `bridge.py` | `evidence-20261016T101323Z/bridge.py` | 独立只读 ABI 编码器与桥处理库/CLI |
| `test_bridge.py` | `evidence-20261016T101323Z/test_bridge.py` | 离线完整单元测试套件（真实+合成正负例） |
| `sitecustomize.py` | `evidence-20261016T101323Z/sitecustomize.py` | 离线网络隔离审计钩子 |
| `bridge-output.json` | `evidence-20261016T101323Z/bridge-output.json` | 真实两行输入执行产物（带准确 MISSING 字段与 UNKNOWN 状态） |
| `cli-run-exit.log` | `evidence-20261016T101323Z/cli-run-exit.log` | CLI 运行日志及退出码（Exit Code: 0） |
| `test-run.log` | `evidence-20261016T101323Z/test-run.log` | 测试运行全量输出日志（6/6 Passed） |
| `BRIDGE-INTERFACE.json` | `evidence-20261016T101323Z/BRIDGE-INTERFACE.json` & `./BRIDGE-INTERFACE.json` | 供 T447 最小 sender 与 POSTHOC-lite 消费的接口规范与文件哈希 |
| `FIELD_PROVENANCE_AND_VERIFICATION_REPORT.md` | `evidence-20261016T101323Z/FIELD_PROVENANCE_AND_VERIFICATION_REPORT.md` | 本报告（逐字段来源表与核验结论） |
| `MANIFEST.json` | `evidence-20261016T101323Z/MANIFEST.json` | 全交付物 SHA256 完整性清单 |

---
*报告提交人：三级工程师（gemini-3.8-flash high）*  
*核验状态：离线测试全部通过，真实输入准确识别缺项并安全 Fail-Closed，交付一级裁定。*
