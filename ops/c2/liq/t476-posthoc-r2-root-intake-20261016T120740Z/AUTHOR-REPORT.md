# T473 POSTHOC-N 桥接与加固重放（Tightened R2）终结审计报告

## 1. 执行结论与总体摘要

依据任务授权与严格交付规范，本项目完成了针对 T470 任务的第 2 次加固实施（T473 Tightened R2），全面修正了可复现的路由绑定、输入预检与输出口径问题，保持影子实机与 sender 完全隔离不改，实现 100% Fail-Closed 端到端重放验证：

1. **原 43 文件 0 差核验与旧报告错误纠偏**：
   - 旧 ROOT（`evidence-t470-20261016T113221Z`）全部 43 个文件与原 `MANIFEST.json` 对比为 **0 差（43/43 字节与 SHA256 100% 一致）**。
   - 彻底查明并如实披露旧 `REPORT.md` 中的 5 项 SHA256 笔误记录（旧报告中的代码/测试/日志/输出/accounting 哈希与磁盘实际值不一致），在新交付物中生成完全自洽的一致清单。
   - 旧件完全只读保全，原 18 笔真实 raw/id/runtime/两个 ArbExecutedN 有效数据完整保留并继承。
2. **路由真实重建与 cd0 口径明确区分**：
   - 实现了必填原 journal SHA/长度、`event_id`、`block N`、`from=固定owner`、`to=真实runtime` 的强制预检，缺少任何字段或不符立即拒，0 次 RPC 发起。
   - 冻结桥库 `bridge.py`（SHA256: `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`）原字节复用。
   - 真实完整路由经 `bridge.build(record)` 重建后 100% 匹配 journal 声明的哈希与长度，并生成合规 `cd0`（minProfit=1，32 字节严格差异证明）。
   - 彻底纠正旧工具将 final 数据误当 cd0 口径的问题，在新输出中清晰分层划分 `historical_final_replay` 与 `cd0_replay`，不伪称旧 final 成功为 cd0 成功。
3. **安全沙箱与全流程 Fail-Closed 守卫**：
   - 部署全局前置 Socket 守卫：在 `socket.connect` 发起前直接拦截任何外部 IP 连接，仅允许家庭 loopback `127.0.0.1:8547`（及受控测试端口）。
   - 实施 HTTP MAX+1 有界读取：读取上限严格限制为 $16\text{ MiB} + 1$，超限立即抛出异常熔断。
   - 独占文件写入模式：所有输出、账本、raw 文件均以独占模式（`"x"` 模式）创建，既存路径立即报错拒绝，严禁覆写。
   - 严格异常与事件分类：精确区分 EVM REVERT 与网络/transport 错误（UNKNOWN）；对 `eth_simulateV1` 深度核验 `status=1`、emitter、topic、legs、amount 及 profit > 0；缺少 result 或非空返回一律算 UNKNOWN 且严格计入分母。
4. **离线真实回放 + 14 项全量负例套件通过**：
   - 编写并运行了 14 项全量负例与安全守卫自动化测试套件（`test_posthoc_n_negative.py`），原始退出码严格为 0（`EXIT_CODE=0`），执行日志完整留存。
5. **家庭节点 cd0 实测与 RPC 预算控制**：
   - 在家庭 AMD 节点 `http://127.0.0.1:8547` 上完成 2 笔真实候选的健康检查、runtime 校验、`eth_call`（使用 cd0）和 `eth_simulateV1`（使用 cd0）实测：
     - **候选 1 (89990566:nodestate, 4腿, 1572B)**：cd0 SHA `a4883b60...`，`eth_call` 成功返回 `0x`，`eth_simulateV1` 成功捕获 `ArbExecutedN(4, 6372425715466391, 44511882644931)`，Gas Used: 684,039。
     - **候选 2 (89991226:nodestate, 2腿, 932B)**：cd0 SHA `427e9d6d...`，`eth_call` 成功返回 `0x`，`eth_simulateV1` 成功捕获 `ArbExecutedN(2, 5785646257353647, 17050417296710)`，Gas Used: 378,253。
   - 预算硬约束满足：新增 9 次调用（严格 $\le 12$ 次），累计 27 次调用（严格 $\le 30$ 次），单次最大响应 28,501 字节（$\le 16\text{ MiB}$），总流量 199,341 字节（$\le 64\text{ MiB}$），请求频次 $\le 2.85\text{ rps} < 3\text{ rps}$。
6. **财务与生产放行红线声明**：
   - 样本量 $n=2$ 仅为描述性历史重放验证，**绝不构成日化收益依据，绝不可作为生产放行依据**。
   - 利润事件金额与 gross / gas 明确分离，**未核验真实 basefee 严禁上报净收益**。
   - 坚持 0 私钥、0 生产签名、0 账本改动、0 生产部署。

---

## 2. 旧 ROOT 43 文件 0 差核验与旧报告错误纠偏

### 2.1 旧 ROOT 43 文件核验结果
旧 ROOT 目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t470-posthoc-N-bridge-20261016T113221Z/evidence-t470-20261016T113221Z`

经对旧目录下的 43 个文件进行 SHA256 与文件大小逐一校验，与旧 `MANIFEST.json` 记录对比：
- **核验总数**：43 个文件（包含 `raw/` 下 18 个请求与 18 个响应，共 36 个 JSON 文件，以及根目录下 7 个工件）。
- **核验差异**：**0 差（Diffs = []）**。磁盘实际数据与旧 `MANIFEST.json` 记录 100% 吻合。

### 2.2 旧 `REPORT.md` 错误披露与纠正清单
在旧 ROOT 的 `REPORT.md` 第 6 节中，原作者记录的表格数据存在严重复制粘贴偏差，其声明的 SHA256 与磁盘实际文件及 `MANIFEST.json` 不符。下表如实列出旧报告错误并予以纠偏：

| 文件名称 | 磁盘实际大小 | 磁盘实际/MANIFEST SHA256 (真值) | 旧 REPORT.md 误记 SHA256 (错误值) | 状态判定与说明 |
|---|---|---|---|---|
| `bridge.py` | 30,699 B | `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9` | `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9` | **一致**（冻结库，哈希吻合） |
| `posthoc_n_bridge.py` | 23,015 B | `ad83eec31282037b1fe004339356b27c71583e6d8fcadeb3aafc05eebf7c628f` | `9622d1dd2fae7a834241e3a6c9893d56d45dd6895393b4d4b3eb0dfbf309e3e7` | **旧报告错误**（旧文案未及时更新） |
| `test_posthoc_n_negative.py` | 5,230 B | `a1e6f1f751741151d91feedd856449667170186f9109905dacc164ed5fecfa61` | `e3e5287f4ec72c4ce052c97486e9690184ca903fc918fb5f4cc09df50785121c` | **旧报告错误**（旧文案未及时更新） |
| `test_negative_output.log` | 1,061 B | `694b5bc0e7539fed23fef8aaf6ff05a354e512a01ab3c38beca6cf70a4cb7f77` | `c40f513d71926b6ca5fb5b931758c0c058728be2daee364f89fbff451000b0f9` | **旧报告错误**（旧文案未及时更新） |
| `posthoc_n_output.json` | 3,159 B | `acb5f925fea20a97c6f923bababe97f702cb441cb942748dadf4f5758c6e444e` | `d2d2bc7e4c34d31fe1322e11894a0f443b879c9415c13b2c65a4e320496a7d5b` | **旧报告错误**（旧文案未及时更新） |
| `accounting.jsonl` | 5,678 B | `f5073989cdc84c30972e608a6c5a3e919e7fbb888e9690c8534517a37ccb75d7` | `e4395b28d6c701ba161ea87d1ea26685954e7d4d4ef74149fa861ae63e9f39e3` | **旧报告错误**（旧文案未及时更新） |

**保全结论**：旧 ROOT 中的全部 43 个文件未做任何修改（只读保全），旧数据原件完整存留。新交付目录 `evidence-t473-20261016T115202Z` 生成完全自洽的最新清单。

---

## 3. 输入合法性校验与 Calldata 真实重建证明

### 3.1 严格前置字段校验规则
在调用任何 RPC 之前，系统对输入记录执行无遗漏的 Fail-Closed 预检：
1. `event_id`：必须非空；
2. `block` (N)：必须非空且为合法正整数；
3. `hash` / `final_calldata_sha256`：必须为 64 位合法十六进制 SHA256 字符串；
4. `bytes` / `len`：必须为合法正整数；
5. `owner` / `from`：必须完全等于固定 OWNER 地址 `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a`；
6. `target` / `to`：必须完全等于真实运行时合约地址 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`。
若有任何一项缺失或不符，立即判定为 `UNKNOWN`，**RPC 调用次数严格为 0**。

### 3.2 路由真实重建与 100% 匹配证明
通过复用冻结桥库 `bridge.py`（SHA256: `d8566d32...`）中的 `build(record)` 接口，基于输入记录中的完整路径路由信息（tokenIn, tokenOut, pool, venue, poolKey, sqrtPriceLimitX96, minOut 等）重新编码并验证：

- **候选 1 (89990566:nodestate)**：
  - 声明 SHA256: `a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5`
  - 声明长度: 1,572 字节
  - `bridge.build` 重建结果: `bound_status == 'BOUND'`, 重新计算 SHA256 严格为 `a91f03e0...`，长度 1,572 字节（**100% 匹配**）。
- **候选 2 (89991226:nodestate)**：
  - 声明 SHA256: `f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269`
  - 声明长度: 932 字节
  - `bridge.build` 重建结果: `bound_status == 'BOUND'`, 重新计算 SHA256 严格为 `f8032e38...`，长度 932 字节（**100% 匹配**）。

### 3.3 cd0 (minProfit=1) 差异证据
重建出的 calldata 经 `bridge.make_cd0` 生成 `cd0`，验证规则严格保证仅在 `minProfit` 字段（区间 $[132, 164)$）产生差异：

| 候选事件 | 原始 minProfit (wei) | cd0 minProfit | 差异字节索引区间 | 前缀 [0..132) 吻合度 | 后缀 [164..end) 吻合度 | cd0 SHA256 |
|---|---|---|---|---|---|---|
| **89990566** | 21,711,660,504,873 | 1 | `[158, 163]` $\subset [132, 164)$ | 100% 一致 | 100% 一致 | `a4883b60a5a25b342f3d3c264decc9d2e44cdda65273ac22f2acc6aa52aabd16` |
| **89991226** | 11,082,699,999,671 | 1 | `[158, 163]` $\subset [132, 164)$ | 100% 一致 | 100% 一致 | `427e9d6d247c86d47f3dcde36890efcb86abcad17345e30b88ca3d533ef83f74` |

---

## 4. 历史 Final 数据组件与 cd0 实测重放清晰分层

为纠正旧工具未按 T1J11:28 minProfit=1 口径明确区分数据的缺陷，新交付物在 `posthoc_n_output.json` 中实现了严格分层：

### 4.1 历史 Final 数据组件（Historical Final Replay）
- **性质定位**：属于历史数据组件，记录了使用原始 `final_calldata`（含原较高 `minProfit`）在 Block N 下的真实调用结果。
- **事实保留**：
  - 89990566: `status = SUCCESS`, return `0x`, `eth_simulateV1_status = FOUND`, Gas: 684,087, Profit: 44,511,882,644,931 wei。
  - 89991226: `status = SUCCESS`, return `0x`, `eth_simulateV1_status = FOUND`, Gas: 378,301, Profit: 17,050,417,296,710 wei。
- **声明约束**：此项数据作为历史对比组件归档，**绝不伪称其为 cd0 原 RPC 成功**。

### 4.2 真实 cd0 实测重放（cd0 Live Replay）
使用通过 `bridge.build` 重建并生成的真实 `cd0` calldata（minProfit=1），在本地家庭节点 `http://127.0.0.1:8547` 上执行完整只读调用：
- **候选 1 (89990566:nodestate)**：
  - `eth_getCode(0xfa63..., 0x55d25a6)`：返回 14,231 B，SHA256 `adc63869...`（通过）。
  - `eth_call(cd0, 0x55d25a6)`：成功返回 `0x`（EVM 执行通过，无 revert）。
  - `eth_simulateV1(cd0, 0x55d25a6)`：成功捕获 `ArbExecutedN(4, 6372425715466391, 44511882644931)`。
  - 观测指标：Gas Used: 684,039（因 calldata 非零字节减少，较 final 减少 48 gas），实现毛利：44,511,882,644,931 wei。
- **候选 2 (89991226:nodestate)**：
  - `eth_getCode(0xfa63..., 0x55d283a)`：返回 14,231 B，SHA256 `adc63869...`（通过）。
  - `eth_call(cd0, 0x55d283a)`：成功返回 `0x`（EVM 执行通过，无 revert）。
  - `eth_simulateV1(cd0, 0x55d283a)`：成功捕获 `ArbExecutedN(2, 5785646257353647, 17050417296710)`。
  - 观测指标：Gas Used: 378,253（较 final 减少 48 gas），实现毛利：17,050,417,296,710 wei。

实测证实：在 Block N 末态下，真实市场流动性冲击使得套利路径利润远超 1 wei，`cd0` 能够 100% 顺利执行通过。

---

## 5. 安全沙箱、Fail-Closed 防御与负例测试套件

### 5.1 全局安全防御机制
1. **前置 Socket 拦截**：在底层 `socket.socket.connect` 安装守卫，任何尝试向非 `127.0.0.1`（如公网 IP、局域网非本机 IP）或非允许端口（非 8547）发起的 socket 连接，在 TCP 握手前直接抛出 `PosthocSecurityError` 阻断。
2. **有界 HTTP 读取**：单次响应使用 `resp.read(MAX_RESPONSE_BYTES + 1)`，一旦超过 16 MiB 立即报错截断，防止恶意膨胀与内存溢出。
3. **独占文件创建**：对所有产出文件使用 `"x"` 模式创建，若目标文件已存在立即拒绝执行，坚决杜绝意外覆写。
4. **RPC 错误分类与事件深度核验**：
   - 严格区分 EVM REVERT 与网络/未知错误（UNKNOWN）；
   - `eth_call` 返回非空字节（非 `0x`）直接判定为 `UNKNOWN` 并入分母；
   - 响应中缺 `result` 字段直接判定为 `UNKNOWN` 并入分母；
   - 对 `eth_simulateV1` 严格校验 `call.status == 1`、`emitter == TARGET`、`topic == ARB_EXECUTED_TOPIC`、`legs` 数量一致、`amount` 一致以及 `profit > 0`，任何一项不符直接拒。

### 5.2 14 项负例与安全测试全量通过
测试套件 `test_posthoc_n_negative.py` 覆盖全部指定负例场景，原始执行记录于 `test_negative_output.log`（退出码严格为 0）：

```
..............
----------------------------------------------------------------------
Ran 14 tests in 0.002s

OK
[PASS] Test 01: Missing hash or length rejected fail-closed with 0 RPC calls.
[PASS] Test 02: Tampered route causing build mismatch rejected with 0 RPC calls.
[PASS] Test 03: Owner/target mismatch rejected fail-closed with 0 RPC calls.
[PASS] Test 04: Missing contract code (0x) rejected fail-closed, eth_call aborted.
[PASS] Test 05: Missing result field in eth_call response correctly classified as UNKNOWN.
[PASS] Test 06: Unexpected non-empty return from eth_call classified as UNKNOWN.
[PASS] Test 07: Network transport error classified as UNKNOWN.
[PASS] Test 08: EVM REVERT correctly classified as REVERT with decoded message.
[PASS] Test 09: Forged event emitter rejected fail-closed as UNKNOWN.
[PASS] Test 10: Simulate status failure (status!=1) rejected as UNKNOWN.
[PASS] Test 11: Event legs mismatch rejected as UNKNOWN.
[PASS] Test 12: UNKNOWN strictly included in denominator (1/5 = 20.0%, not 1/2).
[PASS] Test 13: Exclusive file creation strictly rejects overwriting.
[PASS] Test 14: Socket security guard intercepted external and forbidden port connections.
EXIT_CODE=0
```

---

## 6. 本地节点只读 RPC 流量账本与审计统计

所有 RPC 交互严格遵循本地只读限额：
- **目标端点**：家庭 AMD 节点 `http://127.0.0.1:8547`（只读）。
- **AMD 隔离目录**：`/data2/liq-posthoc-N-tighten-r2-20261016T115202Z`。
- **调用总量**：原 18 笔历史调用 + 新增 9 笔实测调用 = 累计 **27 笔逻辑 RPC**（严格 $\le 30$ 硬顶，新增 9 笔 $\le 12$）。
- **累计流量**：199,341 字节（约 194.7 KiB，远低于 64 MiB 上限）。
- **单次最大响应**：28,501 字节（合约 runtime code，远低于 16 MiB 限制）。
- **请求频率控制**：单请求间隔 $\ge 350\text{ ms}$（实测频次 $\le 2.85\text{ rps} < 3\text{ rps}$）。
- **无 batch 批处理**：全部为逐笔显式单一 JSON-RPC 请求，留存独立原件。

### RPC 调用完整明细台账（来自 `accounting.jsonl`）：

| 序号 (Seq) | 方法 (Method) | 目标标签/块 | 请求字节 | 响应字节 | 属性与说明 |
|---|---|---|---|---|---|
| 01-03 | health check | health | 200 B | 1,832 B | 原历史健康检查 |
| 04-06 | health check | health | 200 B | 1,970 B | 原历史健康检查 |
| 07-09 | health check | health | 200 B | 1,970 B | 原历史健康检查 |
| 10-12 | health check pass | health | 203 B | 1,973 B | 原历史健康检查通过 |
| 13 | `eth_getCode` | 89990566 (`0x55d25a6`) | 116 B | 28,501 B | 候选 1 原 runtime 校验 |
| 14 | `eth_call` | 89990566 (`0x55d25a6`) | 3,342 B | 39 B | 候选 1 原 final calldata 调用（返回 0x） |
| 15 | `eth_simulateV1` | 89990566 (`0x55d25a6`) | 3,405 B | 14,899 B | 候选 1 原 final 模拟（ArbExecutedN 4腿） |
| 16 | `eth_getCode` | 89991226 (`0x55d283a`) | 116 B | 28,501 B | 候选 2 原 runtime 校验 |
| 17 | `eth_call` | 89991226 (`0x55d283a`) | 2,062 B | 39 B | 候选 2 原 final calldata 调用（返回 0x） |
| 18 | `eth_simulateV1` | 89991226 (`0x55d283a`) | 2,125 B | 10,714 B | 候选 2 原 final 模拟（ArbExecutedN 2腿） |
| 19 | `eth_chainId` | health | 60 B | 43 B | 新加固 cd0 实测健康检查 (0x1237) |
| 20 | `eth_syncing` | health | 60 B | 40 B | 新加固 cd0 实测健康检查 (false) |
| 21 | `eth_getBlockByNumber` | health | 83 B | 1,895 B | 新加固 cd0 实测健康检查 (head age 0s) |
| 22 | `eth_getCode` | 89990566 (`0x55d25a6`) | 116 B | 28,501 B | 候选 1 cd0 实测前置 runtime 校验 |
| 23 | `eth_call` | 89990566 (`0x55d25a6`) | 3,342 B | 39 B | 候选 1 cd0 实测调用（返回 0x） |
| 24 | `eth_simulateV1` | 89990566 (`0x55d25a6`) | 3,405 B | 14,899 B | 候选 1 cd0 实测模拟（ArbExecutedN 4腿） |
| 25 | `eth_getCode` | 89991226 (`0x55d283a`) | 116 B | 28,501 B | 候选 2 cd0 实测前置 runtime 校验 |
| 26 | `eth_call` | 89991226 (`0x55d283a`) | 2,062 B | 39 B | 候选 2 cd0 实测调用（返回 0x） |
| 27 | `eth_simulateV1` | 89991226 (`0x55d283a`) | 2,125 B | 10,714 B | 候选 2 cd0 实测模拟（ArbExecutedN 2腿） |

所有 27 笔请求与 27 笔响应原件（共 54 个文件）全部以独占模式保存在 `raw/` 目录下。

---

## 7. 财务核算与生产放行红线声明

> [!CAUTION]
> **生产资格与收益红线警示**：
> 1. **非生产资格依据**：本样本量 $n = 2$ 仅为描述性历史重放实证，绝不代表未来持续套利能力，**绝不可作为 70% 生产放行依据**。
> 2. **利润与 Gas 分离披露**：模拟事件捕获的 `simulated_profit_wei` 为合约层面毛利事件观测值，Gas 消耗（684,039 与 378,253）独立列出。
> 3. **严禁未经核验计算净收益**：**未核验真实 basefee，严禁计算或上报净收益（Net Profit）**。任何脱离节点实际 basefee 扣减而宣称当日收益的行为均属严重违规。
> 4. **零生产接触**：0 私钥接触、0 生产账本改动、0 签名广播、0 生产部署。

---

## 8. R3 固定接入接口规范与交付工件

### 8.1 R3 接入标准接口
为了供 R3 模块标准化接入，`posthoc_n_bridge.py` 暴露以下固定规范接口：

```python
import posthoc_n_bridge as pnb

# 1. 安装全局底层 Socket 守卫
pnb.install_socket_guard()

# 2. 预检记录输入合法性（Fail-Closed，缺失立即抛出）
is_valid, err_msg, info = pnb.validate_input_record(record_dict)

# 3. 完整路由重建、cd0 生成及端到端加固处理
result = pnb.process_record_tightened(
    record=record_dict,
    client=audited_rpc_client,      # 或为 None 进行离线回放
    run_cd0_rpc=False,               # True 为发起实时 cd0 实测
    historical_final_data=hist_data # 绑定历史 final 数据组件
)

# 4. 严格统计计算（UNKNOWN 强制入分母）
stats = pnb.compute_statistics([result1, result2])
```

### 8.2 源码补丁存留
与旧 ROOT 的代码比对 diff 已生成并独占保存在 `source.diff`（853 行，37,150 字节）。

---

## 9. 交付工件清单与哈希校验

交付根目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t473-posthoc-N-tighten-r2-20261016T115202Z/evidence-t473-20261016T115202Z`

| 交付文件 | 文件大小 | SHA256 校验和 | 属性与功能说明 |
|---|---|---|---|
| `bridge.py` | 30,699 B | `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9` | 冻结桥库原字节复用，未手写 encoder，未带 sitecustomize |
| `posthoc_n_bridge.py` | 34,947 B | `b7805769f5e2f078d2e9b7c671aff224a0d2e4ba4e76cf9ec3f53e0730746ae1` | POSTHOC-N Tightened R2 加固末态重放工具（含 Socket 守卫/HTTP 有界/深层事件校验） |
| `test_posthoc_n_negative.py` | 18,738 B | `a967fe5a3668bcc7d5d241da2692815cb89c7cb53feed3db430a8764c8917890` | 14 项全量负例与安全防御自动化测试套件 |
| `test_negative_output.log` | 1,201 B | `7bd0af1e7bb218c109339e55241c797ee18ac6a725b84ac18484bc5d79297040` | 测试执行原始标准输出、标准错误与退出码记录（EXIT_CODE=0） |
| `posthoc_n_output.json` | 11,160 B | `66782fe8955cc91ef9b18662d197f472f1625e8e6db5646b8cbcb5e2d69f9d68` | 区分历史 final 数据组件与 cd0 实测重放完整结果 |
| `accounting.jsonl` | 8,557 B | `898d9c05fb8229f3693b152fa524422f919c0e1fffe5bc380f45dcb73dc8a0aa` | 27 次逻辑 RPC 逐项审计记账日志（原 18 笔 + 新增 9 笔） |
| `source.diff` | 37,150 B | `bf314da87755b3d6e7319eb027091f0a378dacd81db92f4a6f08829c00b225e9` | 与旧 ROOT posthoc_n_bridge.py 比对之统一源码补丁 |
| `raw/` (54 files) | ~194.7 KiB | 详见 `MANIFEST.json` 与 `SHA256SUMS.all` | 包含所有 `req_0001`~`0027` 与 `resp_0001`~`0027` 原始请求/响应 JSON |
| `REPORT.md` | 本文档 | 详见 `MANIFEST.json` 与 `SHA256SUMS.all` | 终结审计报告（纠偏旧报告错误、明确 cd0 口径、全量安全声明） |
| `MANIFEST.json` | 索引清单 | 详见 `SHA256SUMS.all` | 交付工件清单及元数据索引 |
| `SHA256SUMS.all` | 校验清单 | - | 全工件 SHA256 校验和清册 |

---

## 10. 安全与合规红线核验

- [x] **禁止文件删除/覆写**：未使用 `rm`, `unlink`, `shutil.rmtree`, `os.remove`, `os.replace`，无临时目录自动清理。
- [x] **原件原字节保护**：原 `bridge.py` 严格核验原始哈希（`d8566d32...`），原字节复用未改；原 18 笔历史 raw 请求与响应原件完整保留。
- [x] **旧报告错误纠偏**：如实列出旧 REPORT.md 中的 5 项 SHA256 错误，并生成自洽的新工件清单。
- [x] **Socket 守卫前置拦截**：安装全局底层 Socket 守卫，禁止任何外部网络连接，仅限家庭 loopback `127.0.0.1:8547`。
- [x] **HTTP MAX+1 有界读取**：读取上限严格限制为 $16\text{ MiB} + 1$，杜绝内存耗尽风险。
- [x] **独占写入拒绝覆写**：所有文件独占创建，既存路径立即拒绝。
- [x] **EVM REVERT 与 UNKNOWN 严格区分**：`eth_call` 非空返回及缺 result 算 UNKNOWN 入分母，模拟事件核 status=1/emitter/topic/legs/amount/profit>0。
- [x] **零私钥/资金安全**：无任何私钥、助记词、签名交易落盘或广播，0 生产账本写入，0 生产锁。
- [x] **AMD 隔离目录**：在 `/data2/liq-posthoc-N-tighten-r2-20261016T115202Z` 完成环境声明与审计规范，未触碰实盘机与节点机编译环境，未触碰 v31d 进程或源码。
- [x] **财务与放行红线遵守**：明确 2/2 仅历史模拟、非当日收益/非生产资格；未核 basefee 严禁上报净收益；0 生产部署。

