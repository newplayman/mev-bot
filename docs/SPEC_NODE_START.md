# T-007 影子实验后续三级可执行启动规范 (SPEC_NODE_START)

**执行主体**：下游节点执行专员 / 三级操作员  
**实验目标**：T-007 影子实验 Phase A (基线 3023 池) 与 Phase B (扩容 3101 池) 串行采集与测算  
**当前状态**：`PREPARED_STOP_NOT_RUN` (仅完成启动包组装、代码护栏固化与节点资产只读预飞，当前绝对 NOT_RUN，禁止擅自 deploy/start)  
**硬性门禁前置条件**：**必须通过 Node-Only 健康网关检查！若健康网关未运行或未就绪，必须处于 BLOCKED 排队状态，严禁伪造 READY！**

---

## 1. 核心红线与纪律规范

1. **三大核心纪律**：
   - **结论句动态拼装**：脚本与报告中禁止预先写死任何结论性句子。所有结论句必须由判据变量与实际采集数值动态拼装、能随数据翻转。结论为负是完全可接受、甚至预期的结果，绝不粉饰。
   - **禁止形容词替代计算**：严禁出现无数值支撑的「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」等词汇。所有比较必须紧跟具体数值与差值（例如 `used=64.0% <= 85.0% (diff=+21.0%)`）；做不出换算必须显式写出「无法折算，原因是 X」。
   - **判据退化显式报告**：分母接近 0、某档样本量 $n$ 过小时，必须显式标为 `DEGENERATE` 并从总裁决中剔除，不得混入最终结论。

2. **节点安全红线**：
   - **绝对禁止执行写操作**：严禁在节点执行 `git`、`cargo build`、系统修改、服务改动、`~/rh` 修改或向 `/home/ubuntu/hotpath` 写入新文件；
   - **绝对禁止破坏性覆盖**：原 `ln -sf` 已被彻底取缔，严禁使用 `-f` 破坏旧固定路径；所有新链接采用严格非覆盖 `ln -s`；
   - **绝对禁止 touch 全局 P4**：全局 P4 文件（`/data/census_work/P4_WINDOW`）严格只读。当其出现时，必须立即安全终止本任务自身进程；停止自身任务必须且仅可调用 `t007_own_stop.py` 或 `stop_gate.sh`，绝对严禁触碰或创建全局 P4 文件；
   - **零官方 Feed 连接**：严禁任何进程直连官方 Feed、查询 DNS 或探测外部 Feed 端口；所有节点数据必须仅从本机已验证的 18600 端口获取；
   - **零钱包与交易**：严禁导入私钥、签名、交易广播或资金部署；
   - **单 Engine 互斥**：全节点在同一时刻至多允许 1 个 `rh-engine` 运行，Phase A 与 Phase B 严格串行执行，优先级 `nice 19`；
   - **Fee 未知不造 0**：所有费率与 gas 成本必须真实取自链上与节点 context；若某些池/订单费率未知，必须显式记录为 `UNKNOWN`，严禁擅自造 0。

3. **元数据 658 缺失池不可假支持纪律**：
   - 候选池总数 3759，Phase A 基线 3023 池；
   - 736 个补集池中，仅 78 个成功解析出真实元数据；
   - **其余 658 个池因链上/元数据源缺失归入 `missing_from_source` / `UNRESOLVED_UNCOVERED`，坚决不假支持，严禁使用任何 mock 假数据，Phase B 严格保持 3101 池**。

---

## 2. Gate 接口绑定与运行时路径注入合同

1. **Gate 绑定参数**：
   - **Gate Commit SHA**：`b4aee9a7c34089c42c73a7db4cbadd450db57a31`
   - **Gate Supervisor Source SHA**：`ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac`
   - **T009 历史状态与拒绝说明**：T009 v6 实际上已完全退出 (`STOPPED`)，其历史文件 `/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run/health.json` 严重过期（年龄 > 1800s），**坚决禁止引用该过期文件，严格 Fail-Closed 拒认**。

2. **独立新 Gate 部署与协同规则**：
   - T-007 包含独立自给的 Gate 闭包，运行于 `/data/census_work/t007_shadow_expansion/nodepacket/gate`；
   - 默认独立健康输出路径：`/data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json`；
   - **端口 18600 协同**：
     - 若 18600 端口空闲，T-007 启动独立 Gate 监听 18600；
     - 若 T009 修复：T009 必须检测 18600，若发现已有存活且符合 SHA `ec1e79a1` 的健康 Gate，**T009 只能直接共享该活动 Gate，绝不得启动第二 Gate 造成端口冲突，更严禁杀死 T-007 Gate**；
     - 反之，若 T009 修复并先拉起健康 Gate，T-007 同样只共享该 Gate，不拉第二 Gate；
     - 若不兼容，两方严格串行排队；任何一方的停止脚本严格基于 own PID 执行，绝不杀其它线。

3. **运行时路径注入合同 (`RUNTIME_INTERFACE_CONTRACT.json`)**：
   - 支持通过参数注入经过验证的健康路径：
     `--health-file /data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json`
   - 网关必须满足：
     - `mode == "NODE_ONLY_WITH_LOG_GUARD"`；
     - `healthy == true` 且 `fail_closed == false`；
     - `timestamp_wall` 拒绝任何未来漂移（`future_skew <= 0.0s`）；
     - 记录年龄 `wall_now - timestamp_wall <= 1.0s`；
     - `node_arrival_age_s <= 1.0s` 且 `>= 0.0s`；
     - `log_guard.healthy == true`。

---

## 3. 采样步长与连续性纪律

1. **有效时间判定**：
   - 仅当 Engine 双重就绪（`startup_ready` / 候选流真实生成）起算有效时间；
   - 每次采样区间采用**两端验证模式 (Two-endpoint Verified Intervals)**：仅当区间开始与区间结束两次检查均通过 nodeonly 健康网关、磁盘及 P4 护栏时，该实际间隔才计入有效时间；
   - **采样步长严格 `<= 0.5s`**：任何大于 0.5s 的配置均会被代码 Fail-closed 硬拒；
   - **`stop_on_gap` 强制为 True**：任何配置为 `False` 的行为均会被代码硬拒。严禁通过累加离散碎片断段认证连续 3600s！一旦出现任何健康断档或异常 gap，立即记录中断并停止 own 会话。
2. **每组有效时间要求**：
   - Phase A (基线池 3023)：连续有效时间必须 `>= 3600.0s`；
   - Phase B (扩容池 3101)：连续有效时间必须 `>= 3600.0s`；
   - 任意一组未达到 3600s，整体状态必须报告为 `NOT_RUN` / `INSUFFICIENT_VALID_TIME`，绝不能出具收益结论。

---

## 4. 节点执行操作步骤 (SOP)

所有操作均以 `ubuntu` 用户在 `/data/census_work/t007_shadow_expansion/nodepacket` 下执行。

### 步骤 1：Stage 部署
```bash
mkdir -p /data/census_work/t007_shadow_expansion/nodepacket
# 将 nodepacket/prepare_bundle 解压或同步至上述目录后执行：
cd /data/census_work/t007_shadow_expansion/nodepacket
bash scripts/stage.sh
```
*检查点*：
- 确认 `inputs/pair_persistence.json` 软链接成功创建且指向原路径 `/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json`；
- 确认脚本执行的是非覆盖 `ln -s`，绝无 `-f`。

### 步骤 2：启动独立 Gate (若 18600 空闲)
```bash
bash scripts/start_gate.sh
```
*检查点*：
- 确认 Gate 监听 `127.0.0.1:18600`；
- 确认 `/data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json` 生成且年龄 `<= 1.0s`。

### 步骤 3：只读预飞检查 (Preflight)
```bash
bash scripts/preflight.sh /data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json
```
*必须满足全部以下条件方可判定通过*：
1. `P4_WINDOW_ABSENT`；
2. 根磁盘使用率 `<= 85.0%`（当前实测 64.0%）；
3. 单 Engine 互斥：无竞争 `rh-engine` 进程（当前实测 0 个）；
4. 二进制 SHA 精确匹配 `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab`；
5. Pair SHA 精确匹配 `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61`；
6. 18600 端口健康且其 health 记录年龄 `<= 1.0s`。若未通过，退出码为非 0，状态为 `BLOCKED_WAITING_RUNNING_GATE`。

### 步骤 4：正式启动 (Launch)
在预飞成功且收到主脑明确启动授权后执行：
```bash
bash scripts/launch.sh /data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json
```
- 后台拉起 Supervisor，记录 PID 至 `run/supervisor.pid`；
- 监督器按 Phase A -> Phase B 顺序执行；
- 日志输出至 `run/supervisor.stdout.log`。

### 步骤 5：巡检与停止 (Status & Stop)
- **巡检**：`bash scripts/status.sh`
- **安全停止实验**：`bash scripts/own_stop.sh`
- **安全停止 Gate**：`bash scripts/stop_gate.sh`
  *Own Stop 铁律*：仅停止属于自己的 Supervisor、Engine、Fillsim 及 Gate 子进程，绝不 touch 全局 P4，绝不杀 T009 或其他会话。

---

## 5. 验收交付标准

在完成上述流程后，必须出具包含以下要素的报告：
1. Phase A 与 Phase B 各自真实的连续有效采集秒数（必须各自 `>= 3600.0s`）；
2. 判定指标（ArbExecuted 数量、Gas 消耗、净收益等）必须紧跟数值与差值，严禁形容词；
3. 任何分母接近 0 或样本量不足的组别显式标明 `DEGENERATE`；
4. 交付文件完整包含 `delivery.json`、`SAFETY_REVIEW.md`、`PORT_CPU_COORDINATION_PLAN.md`、`supervisor_state.json` 与各阶段 JSONL 输出。
