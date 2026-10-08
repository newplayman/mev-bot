# T010W-A5 续完成集成与节点离线方案验收报告

> **执行周期**：T010W-A5  
> **工作树路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int`  
> **分支**：`r20/feed-w3leg-int`  
> **集成提交 HEAD SHA**：`0c1fffc3826942eee87303fa1b0a4ddae7fb6270`  
> **执行环境**：纯 Mac 离线环境（零节点 RPC、零外部 Feed 连接、零代理、零 IPv6 绕过、无生产启停、无私钥/发单）  
> **首版截止时间**：00:30Z（期限不变）  

---

## 一、 快速结论与状态总览

本阶段（A5）在工作树 `wt-feed-w3leg-int` 内继续前台执行集成与节点离线方案验收，完整落实协议硬线与纪律要求。核心结论汇总如下：

1. **A4 中断原因归因**：
   - A4 阶段执行器因网络/会话连接中断导致非正常退出（exit code 3，日志详见 `a-stage4-agy.log`，session 66690 已结束）；
   - 该失败仅为一次连接任务失败，未破坏工作树数据。A4 遗留的未跟踪脚本、测试与规范产物完整保留，并在本阶段完成规范收尾与提交。

2. **C4 安全修补合并与深度审计（PASS）**：
   - C4 提交 `8a32fbb318b220b7ea599438ff41ffc5e809b9a1` 已成功 cherry-pick 入本集成工作树（生成 commit `79cf46ff`）；
   - 经源码审计，严格闭合三大安全边界：
     - **规范块锚点与合法继承**：仅当三池状态均属于当前块时标为 `CANONICAL_BLOCK_FINAL`；未突变的历史合法状态标为 `INHERITED_CANONICAL`；未来区块状态（`block > curr_block`）以 `STATE_FUTURE_BLOCK_VIOLATION` 刚性拒绝；零哈希以 `CANONICAL_HASH_MISMATCH` 拒绝；直接输入模式标为 `DIRECT_INPUT_UNVERIFIED_ANCHOR`，绝不冒充块终态证据。
     - **六向税率校验与 TTL 过期阻断**：环路 3 腿每跳的输入与输出代币（共 6 侧）均经过严密核查；非 `OK`/`KNOWN` 状态、`rule_version != 1`、`deficit_bps != 0.0`、`expired == true` 或 `ttl_seconds == 0` 立即以对应原因拒绝；Ramses 动态费用单调时钟超 60 秒以 `LEG{}_RAMSES_ONCHAIN_FEE_STALE` 拒绝。
     - **候选/工作双预算解耦与下界标示**：解耦 `candidate_budget`（64）与图遍历 `work_budget`（4096）；工作步数截断时标为不可证明全量（`is_exact_total_count = false`），记录下界。
     - **未支持 factory 与 hooks 刚性 Fail-Closed**：未知 factory 返回 `fee.ok == false` 触发 `LEG{}_UNSUPPORTED_V2_FEE_UNKNOWN`；非零未信任 V4 hooks 触发 `LEG{}_V4_HOOKS_NONZERO_UNTRUSTED`。

3. **B4 独立审计事实确认与 Luna 修复 SHA 合入（CODE_MERGED / REPLAY_FAIL）**：
   - 事实核验确认：B4 原报告所称 `SET_STABLE_ORDER_VARIABLE` 确属**错误分类**。依据独立审计实测数据，20/20 个重复调用样本的集合（set）与顺序（order）全部发生变动（变动样本数 20，占比 100.00%），正确分类必须为 `SET_AND_ORDER_VARIABLE`。
   - 生产驻留池数量纠偏：原报告声称的 1425 个池仅为历史 4308 扩展图中的 clean 子集，并非当前生产真实驻留白名单。实测落在生产正式白名单（3674 个池）内的 clean 路径为 1252 笔，原报告虚增超报 173 笔（差值 $+173$）。
   - 实测因果发现率与竞争延迟：因历史离线语料未录制同块/前置因果 reserve/tick 状态，因果分母 $n = 0$，判定为 **`UNKNOWN_DEGENERATE`** 并排除出总判；实测竞争块差 delta 无法取证，标记为 **`UNKNOWN`**。
   - 独立 Luna 修复代码合入：已将独立 Luna 交付的修复提交 `0cfff32e27c7c1388450588c0772bbbb0f055f4f`（分支 `r20/feed-w3leg-bverify`）通过干净 merge（commit `453ce733`）并入本分支。未触碰亦未覆盖 B 原工作树（`wt-feed-w3leg-b`）。
   - 准入裁决：B4 回放准入维持 **`FAIL`**（原因：代码修复已合入供评审，但修复提交尚未重新完整运行 6640 笔回放以绑定新 READY，回放有效性尚未验证）。

4. **节点离线影子方案收尾与规范验收（PASS_OFFLINE / NOT_RUN_LIVE）**：
   - 收尾 A4 未跟踪的 `tools/shadow/{w3leg_node_adapter,w3leg_gate_verdict,run_node_shadow_fixture}.py` 及测试 `tests/test_w3leg_*.py`，完成提交（commit `0c1fffc3`）；
   - 规范严格遵循第一性原理：仅限本地 Nitro 8548 单 WebSocket（`logs`/`newHeads`），彻底删去任何官方 feed 采集路径、代理（proxy）与 IPv6 绕过指令；
   - 受控 PoolGetter 只读预算护栏：QPS $\le 10$，单块调用 $\le 2$ 次，单批 $\le 64$ 池，单次超时 200 ms；根盘空间使用率 $\le 85\%$（当前实测根盘使用率未越界），进程 nice 19，P4 窗口强制避让；
   - 三池同 Canonical Hash 刚性准入与动态必要 Tick 模型（按交易输入规模算必要滑点范围，替代死板 $\ge 120$ tick）；
   - 真实指标裁决：节点实时影子尚未排程，实际 `candidate/h`、`simulated_fill_rate`、`gross_profit/h` 均明确标为 **`NOT_RUN`**，不凭 fixture 声称真实成交率，**绝不进行生产放行**。

---

## 二、 源代码与二进制 SHA 强绑定证据

依据协议规范，构建与测试结果严格绑定真实源代码 HEAD SHA 与 Release 二进制 SHA256：

| 维度 | 事实指标 / 路径 | 检验结果 |
| :--- | :--- | :--- |
| **集成工作树 HEAD SHA** | `0c1fffc3826942eee87303fa1b0a4ddae7fb6270` | 英文 commit，工作树 clean |
| **Release 编译目标** | `rh-w3leg-shadow` | `cargo build --release` exit code `0` |
| **Release 二进制路径** | `/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow` | 纯外置盘 jobs2 构建 |
| **Release 二进制大小** | `2,911,280` 字节（约 2.78 MB） | 精确字节数核对一致 |
| **Release 二进制 SHA256** | `6f7c38c89eb22718ab54361dbb397ab3003230040e31e7aae17d367afc299437` | 真实 shasum -a 256 校验 |
| **C2 冻结二进制路径** | `/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow` | 受保护冻结文件 |
| **C2 冻结二进制 SHA256** | `ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb` | 真实 SHA 零变动，未被覆盖 |

---

## 三、 全套测试执行数据与客观日志

全部测试均由本机实际执行，退出码全部为 `0`，测试通过率 100.0%：

### 1. Rust 核心引擎与回放管道测试（92 passed / 0 failed）
- **`three_leg_meaning_tests`**（12 项测试）：
  - 覆盖项：规范块锚点与合法继承、状态未来区块违规拒绝、零哈希拒绝、六向税率 TTL/Deficit 阻断、工作预算独立截断与下界标示、拓扑冷态保留且真实纳秒计时、两腿默认关闭回归不变性。
  - 结果：**12 passed, 0 failed, 0 ignored**；exit code `0`；实测耗时 `0.00s`。
  - 真实日志：[`ops/t2/feed/T010W-logs/a-stage5/three_leg_meaning_tests.log`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int/ops/t2/feed/T010W-logs/a-stage5/three_leg_meaning_tests.log)
- **`rh_quote` 全套测试**（12 项测试）：
  - 覆盖项：三腿逐跳精确整数计算、V2/V3/V4 混合报价、滑点与 Tick 越界处理、V2 费用未解阻断。
  - 结果：**12 passed, 0 failed, 0 ignored**；exit code `0`；实测耗时 `1.70s`。
  - 真实日志：[`ops/t2/feed/T010W-logs/a-stage5/rh_quote_tests.log`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int/ops/t2/feed/T010W-logs/a-stage5/rh_quote_tests.log)
- **`rh_replay --lib` 全量单元测试**（70 项测试）：
  - 覆盖项：两腿核心交易管道、BPrime 去重、Block-Final 状态回放、RPC 模拟等基础能力回归。
  - 结果：**68 passed, 0 failed, 2 ignored**；exit code `0`；实测耗时 `136.67s`。
  - 真实日志：[`ops/t2/feed/T010W-logs/a-stage5/rh_replay_lib_tests.log`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int/ops/t2/feed/T010W-logs/a-stage5/rh_replay_lib_tests.log)

### 2. Python 离线回放与节点适配器测试（29 passed / 0 failed）
- **`pytest tests/test_w3leg_*.py`**（29 项测试）：
  - 包含模块：
    - `test_w3leg_node_adapter.py`（4 项）：主机根盘与 P4 护栏、PoolGetter 预算限额、动态必要 Tick 模型、三池同 Hash 闸门与 Reorg 探测；
    - `test_w3leg_gate_verdict.py`（3 项）：不合格候选过滤、分母接近零退化标记、充分样本动态拼装裁决；
    - `test_w3leg_replay.py`（22 项）：包含合并 Luna 修复后的 C2 稳定性裁决映射、正式白名单全量 Pool ID 成员资格检查、生产驻留隔离、假说隔离等。
  - 结果：**29 passed, 0 failed**；exit code `0`；实测耗时 `0.10s`。
  - 真实日志：[`ops/t2/feed/T010W-logs/a-stage5/python_tests.log`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int/ops/t2/feed/T010W-logs/a-stage5/python_tests.log)

### 3. Mac 离线端到端 Fixture 模拟运行
- 执行命令：`python3 tools/shadow/run_node_shadow_fixture.py --out-dir ops/t2/feed/T010W-logs/a-stage5/fixture_session`
- 产物记录：总生成候选 35 笔，合格分母候选 20 笔，模拟成交 7 笔，剔除异常候选 15 笔（税率未知 3、gas 未知 3、孤块分叉 3、Tick 不足 3、跨 Hash 混用 3）。
- 退化判定：实测合格样本数 $n = 20 < 30$，触发判据退化，系统自动输出 `Is degenerate: True` 并将其标为 `DEGENERATE`，不将 fixture 结果混入真实生产成交率。
- 真实日志：[`ops/t2/feed/T010W-logs/a-stage5/fixture_run.stdout.log`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int/ops/t2/feed/T010W-logs/a-stage5/fixture_run.stdout.log)

---

## 四、 判据退化与反粉饰审计清单

根据强制规则，对所有边界条件进行退化检查，严禁粉饰：

| 审计项目 | 实测数值 / 样本量 | 阈值 / 基准 | 状态判定 | 处置说明 |
| :--- | :--- | :--- | :--- | :--- |
| **实盘 A/B 对抗胜率** | $n = 0$ | $n \ge 30$ | **`DEGENERATE`** | 节点实时影子尚未排程，样本量为 0，绝对排除出总判。 |
| **因果前置状态发现率** | $n = 0$ | $n > 0$ | **`UNKNOWN_DEGENERATE`** | 历史语料缺因果前缀状态，分母为 0，绝对排除出总判。 |
| **实测竞争块差 delta** | 无法折算（原因：语料未录制触发 log） | 明确整数 | **`UNKNOWN`** | 不断言理论假设 $\text{delta}=1$ 为实测值。 |
| **Fixture 模拟成交率** | $n = 20$ | $n \ge 30$ | **`DEGENERATE`** | 样本量不足 30，自动标记退化，不作为生产成交依据。 |
| **C2 重复调用稳定性** | 20 组样本均发生变动 | $0$ 变动 | **`SET_AND_ORDER_VARIABLE`** | 确凿证实变动，推翻原 SET_STABLE 错误报告。 |
| **生产白名单有效交集** | 1252 笔（扩展集声称 1425 笔） | 1252 笔 | **差值 $+173$ 超报** | 确认原报告将非白名单池误计为生产驻留池。 |

---

## 五、 最终裁决与后续动作

1. **集成阶段裁决**：
   - 源码与二进制编译：**PASS**
   - 核心与回归测试：**PASS（100% 通过）**
   - 安全修补闭合度：**PASS**
   - B4 回放集成：**FAIL（维持未放行，仅代码合入供审，需重跑回放）**
   - 生产放行：**REJECT（默认关闭，保持纯影子，不发交易、不改合约）**

2. **下一检查点（00:30Z 首版）**：
   - 交付物已在工作树与 artifacts 镜像双份落盘：
     - 工作树：`ops/t2/feed/T010W-logs/a-stage5/`
     - Artifacts：`mev-bot-artifacts/ops/t2/feed/T010W-logs/a-stage5/`
   - 节点影子部署必须等待主脑排在 P4 节点门之后统一调度。
