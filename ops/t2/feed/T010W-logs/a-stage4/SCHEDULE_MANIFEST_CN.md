# T010W-A4 只读前向 Node-Shadow 节点待排程清单 (REVIEWABLE)

> **当前状态**：PENDING_SCHEDULING / REVIEWABLE ONLY（待主脑排程，本批不执行）  
> **执行环境**：仅限独立节点本地环境（仅本地 Nitro 8548 单 WS，本批不 SSH、不启动）  
> **责任边界**：只读前向影子进程，无私钥，不发交易，不占核心生产资源，遇 P4 避让，根盘 >= 85% 自动熔断。

---

## 1. 待排程作业元数据

| 项目 | 配置项 / 参数值 | 约束与纪律说明 |
| :--- | :--- | :--- |
| **作业名称** | `t010w-node-shadow-w3leg` | 3-leg 环路只读前向影子采集与分母评估 |
| **排程发起方** | MEV 主脑统一排程器（Brain Scheduler） | **严禁本地开发/人工终端手工启动** |
| **目标节点接口** | `ws://127.0.0.1:8548` | **仅限本地 Nitro 单 WS**，严禁官方 feed 与外部代理 |
| **调度优先级** | `nice -n 19` | 强制最低调度优先级，避让主套利与系统关键守护进程 |
| **存储护栏** | 根盘使用率 $< 85\%$ | 启动前及运行中实时检测，超限 exit 85 拒绝启动 |
| **日志与产物路径** | `/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs` | 严禁写入 `/tmp` 或系统主盘，全部外置存储 |
| **避让策略** | P4 窗口主动挂起 | 收到主脑 P4 信号时暂停采集与计算 |

---

## 2. 最小生命周期控制脚本清单

主脑在具备排程条件且通过审核后，可通过以下标准接口调用：

### 2.1 启动脚本 (Start)
- **脚本路径**：`ops/t2/feed/T010W-logs/a-stage4/scripts/start_node_shadow.sh`
- **环境变量**：
  - `SCHEDULED_BY_BRAIN=1`（主脑排程授权标记，缺少则 exit 99）
  - `NODE_WS_URL="ws://127.0.0.1:8548"`
  - `JOB_RUN_DIR="/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs"`
- **预期行为**：检查根盘空间、检查端点合规性、创建独立会话目录、以后台 `nice -n 19` 启动采集守护进程并记录 PID。

### 2.2 停止脚本 (Stop)
- **脚本路径**：`ops/t2/feed/T010W-logs/a-stage4/scripts/stop_node_shadow.sh`
- **调用方式**：`bash ops/t2/feed/T010W-logs/a-stage4/scripts/stop_node_shadow.sh <SESSION_DIR>`
- **预期行为**：向指定 PID 发送 SIGTERM，提供最多 15 秒平滑刷新和缓冲区落盘窗口，超时则 SIGKILL 终止，清理 PID 文件。

### 2.3 结账归档脚本 (Closeout)
- **脚本路径**：`ops/t2/feed/T010W-logs/a-stage4/scripts/closeout_node_shadow.sh`
- **调用方式**：`bash ops/t2/feed/T010W-logs/a-stage4/scripts/closeout_node_shadow.sh <SESSION_DIR>`
- **预期行为**：调用 `w3leg_gate_verdict.py` 对采集产生的 `candidates.jsonl` 进行严苛分母清洗（排除未知税率、未知 gas、分叉孤块、tick 不足、跨 hash 记录），生成 `CLOSEOUT_SUMMARY.json` 与 `CLOSEOUT_REPORT_CN.md`。

---

## 3. 产物交付与归档目录结构规范

每个采集会话的目录结构严格隔离：
```
${JOB_RUN_DIR}/session_${SESSION_TAG}/
├── node_shadow.pid                 # 运行时 PID 文件（退出后清理）
├── node_shadow.log                 # 采集守护进程 stdout/stderr 运行日志
├── CLOSEOUT_SUMMARY.json           # 会话结账结构化指标与退化标记
├── CLOSEOUT_REPORT_CN.md           # 客观裁决 Markdown 报告
└── artifacts/
    ├── candidates.jsonl            # 逐笔候选因果链与 Phase Timing 记录流
    ├── pool_state_cache.json       # 会话终态池状态快照
    └── gate_rejections.jsonl       # 闸门拦截流水明细
```

---

## 4. 节点待执行清单 (Ready for Scheduling by Brain)

- [ ] **前置条件 1**：节点 Nitro 8548 运行平稳，WS 端口正常监听；
- [ ] **前置条件 2**：根盘可用容量 $\ge 15\%$（使用率 $< 85\%$）；
- [ ] **前置条件 3**：无正在进行的 P4 高负载生产窗口；
- [ ] **排程指令**：主脑下发 `SCHEDULED_BY_BRAIN=1 bash ops/t2/feed/T010W-logs/a-stage4/scripts/start_node_shadow.sh`；
- [ ] **观测窗口**：建议最小观测窗口 1800 秒（30 分钟）；
- [ ] **收尾排程**：调用 stop 与 closeout，收集归档制品至主脑汇总目录。
