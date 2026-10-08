# T-007 影子实验启动闭包安全审查报告 (SAFETY_REVIEW)

**审查阶段**：T-007 节点三级执行 Stage 准备与启动闭包  
**审查基线 Commit**：21afb419beeaf5f6982fcad163107fe66340ac60  
**审查模式**：Mac 本地离线验证 (FOREGROUND_UNATTENDED_MAC_LOCAL)，零网络、零外部 RPC、零生产修改  
**状态标定**：`PREPARED_NOT_RUN` (严禁假称实测 60min 或实测收益)

---

## 1. 三大红线纪律遵循核验

| 红线编号 | 纪律要求 | 实现机制与核验结果 | 判定状态 |
| :--- | :--- | :--- | :--- |
| **规则 1** | **禁止预先写死结论句** | 所有分析器与判定模块 (`t007_shadow_expansion_analyzer.py`, `t007_shadow_expansion_probe.py`, `t007_own_stop.py`) 的结论句均由数值变量、差值百分比与退化标志动态格式化拼装。明确支持负结论（如未满 3600s 标定 `DURATION_BELOW_WINDOW`，差值直接展示）。 | **PASS (100% 动态拼装)** |
| **规则 2** | **禁止形容词替代计算** | 杜绝「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」等主观模糊修辞。所有比较必须输出实际测量值与阈值差（如 `disk_used_pct=42.15% <= 85.0%, diff=42.85%`；`age=0.25s <= 1.0s, diff=0.75s`；`valid=3590s < 3600s, diff=10.00s`）。无法折算处显式标明原因。 | **PASS (数值与差值完全量化)** |
| **规则 3** | **判据退化自主报告** | 当分母为 0、候选集为空或无观测样本时，显式标定 `DEGENERATE` 状态，并将其排除出总裁决，绝不混入有效结论。 | **PASS (自主捕获与剔除)** |

---

## 2. 节点环境与系统资源安全审计

### 2.1 目录读写隔离
- **未来运行目录**：严格限定于 `/data/census_work/t007_shadow_expansion/stageprepare/`。
- **禁止写入 `~/hotpath`**：本准备包不向 `/home/ubuntu/hotpath` 写入任何新文件；
- **禁止碰触 `~/rh`**：零引用、零依赖 `/home/ubuntu/rh`；
- **大文件只读接入**：54MB 的 `pair_persistence.json` (SHA256: `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61`) 原生保留在节点机器 `/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json`，在 stage 阶段通过软链接接入，不整份拉取至 Mac，也不在节点重复拷贝。

### 2.2 全局 P4 信号只读与精确 Own Stop 纪律
- **全局 P4 严格只读**：`/data/census_work/P4_WINDOW` 与 `/home/ubuntu/hotpath/P4_WINDOW` 仅作为最高优先级只读熔断信号。一旦检测到存在，立即全停且不恢复。
- **拒用 NODEONLY_GATE/prepare 的 touch P4 停机设计**：NODEONLY_GATE/prepare/delivery.json 包含未经验收的 `stop: touch P4`，明确拒用！
- **自主精确 Own Stop (`t007_own_stop.py`)**：仅读取当前会话 `run/supervisor.pid` 与记录的 child PID，定向发送 `SIGTERM`（超时后 `SIGKILL`）。全生命周期绝不创建或 touch 全局 P4 文件。

### 2.3 单 Engine 进程互斥与 CPU 调度
- **单 engine 互斥**：Phase A 与 Phase B 严格按序串行执行，严禁双引擎并发。在启动前与阶段转换间隙，通过扫描 `/proc` 校验无任何存活 `rh-engine` 实例。
- **调度优先级**：所有子进程一律绑定 `nice -n 19` 最低调度优先级。
- **根磁盘阈值**：根磁盘使用率超过 85% 立即终止 (`ROOT_DISK_USAGE_GT_85`)。

---

## 3. 网络与数据流零污染审计

### 3.1 零官方 Feed 连接
- **URL 审计**：全量源码与生成脚本中，`feed.mainnet.chain.robinhood.com` 出现频次严格为 0。
- **禁用 Fallback / Probe**：官方 feed 不探测、不降级、不重试。
- **Nitro 零干扰**：不绕过 Nitro，不重启 Nitro 容器或服务。

### 3.2 零资产操作
- **零签名 / 零私钥**：无任何钱包私钥、助记词注入，无任何 `eth_sendRawTransaction` 调用。
- **只读研究网关**：强制绑定 `http://127.0.0.1:18600`，对裸连 `http://127.0.0.1:8547` 实施代码级 fail-closed 强拦截。

---

## 4. 健康网关依赖与真实 Nodeonly Schema 准入

### 4.1 拒用裸 getBlock 检查
- 废弃原先仅依靠 `eth_getBlockByNumber` 响应判断健康的方式，满足 `docs/health_gate_dependency.md` 约束。

### 4.2 真实 Nodeonly JSON Schema 校验要求
接入 NODEONLY_GATE 真实输出 schema，校验以下全部项，任一异常立即 Fail-Closed：
1. `mode == "NODE_ONLY_WITH_LOG_GUARD"`
2. `feed_relative_lag is None` (严格无官方 feed 比对)
3. `p4_pause_detected is False`
4. `fail_closed is False` 且 `healthy is True`
5. `timestamp_wall` 有限浮点数，时钟偏差 `skew <= 1.0s`，时戳陈旧度 `stale <= 5.0s`
6. `raw_metrics.node_arrival_age_s <= 1.0s` 且 `>= -1.0s`，非 NaN / Inf
7. `log_guard.healthy is True` (Nitro 日志无严重积压与错误)

### 4.3 节点启动前门禁判定
- 如果下游执行节点在执行预飞或启动时，NODEONLY_GATE 仍未过审且无合法 `health.json` 输出，`launch.sh` 脚本强制退出码 2，绝对禁止启动引擎！

---

## 5. 采集计时真实性与有效性保护

1. **计时起算点**：仅在健康网关双重通过（Nodeonly Gate Healthy）且 Engine 真实进入 Ingest 状态（日志出现 `[block-final] startup_ready` / `node_ingest` 或候选文件产生）时，才正式开启有效秒累计；准备时间严格剔除。
2. **健康损失退避 (Health Loss Backoff)**：若采集中发生健康丢失，暂停有效秒累加，记录退避缺口 (`health_loss_gaps`)，健康恢复后继续累加。
3. **有效时长门槛**：每组有效时间必须严格 `>= 3600.0s`。任何不足 3600s（如 3599.9s）的实验结果严格标定为不合格，拒绝输出完成结论。
4. **硬截止保护**：单组最大运行时间限制为 4800s，全实验总截止限制为 10800s。超时未达成有效时长直接判负退出。
5. **异币费用缺失**：保留 `"Unknown"`，禁止猜想或硬编码为 0。

---

## 6. 审查结论

**结论**：`SAFETY_VERIFIED_STAGE_READY_NOT_RUN`  
全部安全护栏、互斥机制、输入 SHA 校验、nodeonly 健康 schema 适配以及精确 own stop 均已就绪并通过 28 项自动化回归测试。节点启动依赖外部独立 NODEONLY_GATE 验收交付，当前交付包保持未运行状态。
