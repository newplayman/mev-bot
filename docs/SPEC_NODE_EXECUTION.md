# T-007 影子实验后续节点执行操作规范 (SPEC_NODE_EXECUTION)

**执行主体**：下游节点执行专员 / 三级操作员  
**实验目标**：T-007 影子实验 Phase A (基线 3023 池) 与 Phase B (扩容 3101 池) 串行采集与测算  
**当前状态**：`STAGE_PREPARED_NOT_RUN` (严禁擅自启动未过审依赖)  
**硬性门禁前置条件**：**必须等待 NODEONLY_GATE/attempt2 独立验收交付！若健康网关未交付或校验未过，严禁启动，强行启动将被预飞脚本 Fail-Closed 阻断！**

---

## 1. 节点环境与路径规范

1. **工作基准目录**：
   `/data/census_work/t007_shadow_expansion/stageprepare/`
2. **绝对禁令**：
   - 严禁在节点机执行 `git clone` / `git pull` / `git checkout`；
   - 严禁在节点机进行任何代码构建 (`cargo build` / `npm build`)；
   - 严禁在节点机运行 codeagent 或 LLM 工具；
   - 严禁向 `/home/ubuntu/hotpath` 写入新文件；
   - 严禁触碰 `/home/ubuntu/rh`；
   - **严禁创建或 touch 全局 P4 文件**（严禁 `touch /data/census_work/P4_WINDOW` 或 `/home/ubuntu/hotpath/P4_WINDOW`）；全局 P4 只读！

3. **关键资产原路径**：
   - **引擎二进制**：`/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow`  
     SHA256: `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab`
   - **54MB Pair Persistence**：`/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json`  
     SHA256: `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61`

---

## 2. 三级标准执行流程 (Standard Operating Procedure)

所有操作均以非 root 用户 `ubuntu` 执行，所有命令均封装于交付包脚本中。

### 步骤 1：部署与准备阶段 (Stage)
将已打包好的 `bundle` 解压或同步至 `/data/census_work/t007_shadow_expansion/stageprepare`。
执行环境链接脚本：
```bash
cd /data/census_work/t007_shadow_expansion/stageprepare
bash scripts/stage.sh
```
*检查点*：
- 确认 `/data/census_work/t007_shadow_expansion/stageprepare/inputs/pair_persistence.json` 软链接成功指向 `/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json`；
- 确认 54MB 文件未被重复拷贝。

### 步骤 2：只读预飞检查 (Preflight)
执行预飞脚本并指定已验收的健康网关 `health.json` 路径：
```bash
bash scripts/preflight.sh /data/census_work/health.json
```
*必须满足全部以下条件，预飞探针才会返回 0 (READY_FOR_EXPERIMENT)*：
1. **P4 信号**：`/data/census_work/P4_WINDOW` 与 `/home/ubuntu/hotpath/P4_WINDOW` 均不存在；
2. **磁盘阈值**：根磁盘使用率 <= 85.0%；
3. **单 engine 互斥**：系统无其他运行中的 `rh-engine` 实例；
4. **Nodeonly 网关**：`health.json` 必须通过严格 schema 校验：
   - `mode == "NODE_ONLY_WITH_LOG_GUARD"`
   - `healthy == true` 且 `fail_closed == false`
   - `feed_relative_lag == null`
   - `raw_metrics.node_arrival_age_s <= 1.0`
   - `log_guard.healthy == true`
   - `p4_pause_detected == false`
5. **二进制与输入哈希**：`8c5c52dc...` 与 `ccd34de3...` 完整匹配；
6. **WS 8548**：端口可达且处于监听状态。

> **警告**：若 `preflight.sh` 报错退出（退出码 2），表明前置健康网关未满足或环境不具备条件，**严禁绕过、严禁继续执行下一步**！

### 步骤 3：正式启动 (Launch)
在预飞确认无误后，启动后台监督器：
```bash
bash scripts/launch.sh /data/census_work/health.json
```
*执行效果*：
- 脚本首先再次执行只读预飞校验，通过后以 `nohup` 唤起 supervisor；
- 监督器 PID 写入 `/data/census_work/t007_shadow_expansion/stageprepare/run/supervisor.pid`；
- 屏幕输出启动成功提示与 PID。

### 步骤 4：状态巡检 (Status Check)
查看监督器运行状态与各阶段有效时间：
```bash
bash scripts/status.sh
```
或者实时查看状态 JSON：
```bash
cat /data/census_work/t007_shadow_expansion/stageprepare/run/supervisor_state.json
cat /data/census_work/t007_shadow_expansion/stageprepare/run/supervisor_events.jsonl | tail -n 20
```

### 步骤 5：精确自身停止 (Own Stop)
若因调度需要或人工干预需要提前停止本任务：
```bash
bash scripts/own_stop.sh
```
*安全保证*：
- 该脚本通过 `t007_own_stop.py` 仅针对当前 session 的 supervisor 及 engine/fillsim 子进程发送 SIGTERM/SIGKILL；
- **绝对不创建全局 P4 文件**，不影响系统其它作业。

---

## 3. 运行中护栏与异常处理规范

1. **全局 P4 信号触发**：
   若节点其它服务触发全局 P4（即检测到 `P4_WINDOW` 存在），supervisor 会在 1 秒内捕获并立即全停退出，且绝不自动恢复。
2. **健康网关异常退避**：
   若在运行过程中 Nitro 延迟突增或日志报错，健康网关 `health.json` 将置为不健康，supervisor 会自动暂停有效秒累计并记录缺口，直至健康恢复。
3. **单组必须满 3600 有效秒**：
   Phase A 与 Phase B 必须各自累积满 3600.0 有效秒。若由于健康暂停导致在 4800s 硬截止前未凑满有效时间，实验将自动判负退出。
4. **串行执行保证**：
   Phase A 完全收尾（engine 退出码 0，fillsim 完成 footer）后，supervisor 才会启动 Phase B，全程保持单 engine。
