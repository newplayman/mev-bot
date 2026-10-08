# T-007 影子实验生产闭包与节点资产预飞安全审查报告 (SAFETY_REVIEW)

**审查阶段**：T-007 生产闭包加固、独立 Gate 准备与端口/CPU 协调审定 (基 a9f3d119)  
**审查模式**：Mac 本地生产集成与护栏测试 (FOREGROUND_UNATTENDED_MAC_LOCAL) + 远端节点只读 SSH 资产预飞  
**执行纪律**：无网络 RPC、无 WS 交互、无官方 Feed 直连、无删除、无签名、无部署、无 stage/start/stop 变更  
**当前状态标定**：`PREPARED_STOP_NOT_RUN` (严禁假称实测 60min 或实测收益，结论为负完全可接受)  
**自动化回归测试**：82 passed in 25.01s (落盘见 `docs/pytest.stdout.txt`)
**父级安全阻塞闭合**：
- [RESOLVED] 父 17:26 阻塞：`t007_own_stop.py` 缺乏身份核验问题，已通过 cherry-pick/合并独立三级 commit `9caf3db5` 彻底修复（Linux `/proc/[pid]/stat` starttime ticks + boot_id + 严格命令行比对，PID 复用/未知身份严禁 signal，SIGKILL 升级前二次核验，测试覆盖 11 项边界反例）；
- [RESOLVED] 父 gate_owner 阻塞：`t007_gate_owner.py` 启动身份落盘冻结 (`gate_identity.json`)，停止时必须比对冻结命令/工作目录/启动时刻，PID 未知或复用绝对不发信号，等待超时升级 SIGKILL 前重新核验身份，测试覆盖 6 项边界反例；
- [CLOSED] 零删除、零裸 8547、零官方 Feed、生产单 engine 互斥、nice 19、root 85%、P4 监控全数闭合。

---

## 1. 三大红线纪律遵循核验

| 红线编号 | 纪律要求 | 实现机制与核验结果 | 判定状态 |
| :--- | :--- | :--- | :--- |
| **规则 1** | **禁止预先写死结论句** | 所有分析器、监督器与探针模块 (`t007_shadow_expansion_analyzer.py`, `t007_shadow_expansion_probe.py`, `t007_own_stop.py`, `t007_gate_owner.py`, `t007_shadow_expansion_supervisor.py`) 的结论句均由判据变量、差值数值与退化标记动态拼装，能够随数据完全翻转。明确告知「结论为负是可接受、甚至预期的结果，绝不粉饰」。若有效时间未满 3600.0s，状态动态拼装输出为 `NOT_RUN` 并给出精确差值。 | **PASS (100% 动态拼装)** |
| **规则 2** | **禁止形容词替代计算** | 全文及代码中杜绝主观模糊形容词（「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」）。所有比较均紧跟精确测量值与阈值差：<br>• 根盘使用率：`root_used=64.0% <= 85.0% (diff=+21.0% 裕度)`；<br>• 历史健康年龄：`stale_health_age_s > 1800.0s > 1.0s (diff=+1799.0s 超标，严格拒绝)`；<br>• 采样步长限值：`sample_interval_s=0.200s <= 0.500s (diff=-0.300s 裕度)`；<br>• 无法折算之处显式输出「无法折算，原因是 X」。 | **PASS (数值与差值完全量化)** |
| **规则 3** | **判据退化自主报告** | 任何分母接近 0、样本量 $n$ 过小、某档无成交或无观测的组别，代码显式标记为 `DEGENERATE` 并完全排除出总判，绝不混入总裁决。 | **PASS (自主捕获与剔除)** |

---

## 2. 节点现场只读资产与运行现状预飞审计 (实测证据)

探测时间：`2026-10-08T17:35:00Z`，通过 SSH 只读执行，零写操作、零删除、零构建、零 RPC/WS 请求。

| 审查项 | 预期/门限值 | 节点现场实测值 | 测量数值差值 | 判定结果 |
| :--- | :--- | :--- | :--- | :--- |
| **根磁盘使用率** | `<= 85.0%` (读取失败 Unknown 阻断) | `64.0%` (已用 30G / 48G) | `85.0% - 64.0% = +21.0%` | **PASS (安全裕度 21.0%)** |
| **数据盘可用空间** | 充足空间 | `63.0%` (可用 609G / 1.7T) | 剩余 609GB 可用 | **PASS (空间充沛)** |
| **P4 信号状态** | `/data/census_work/P4_WINDOW` 不存在 | `P4_WINDOW_ABSENT` | 信号不存在 | **PASS (无全局 P4 信号)** |
| **单 Engine 互斥** | 运行中的 `rh-engine` 实例 = 0 | `NO_RH_ENGINE_PROCESSES` | 实例数 = 0 | **PASS (完全互斥无竞争)** |
| **二进制文件 SHA256** | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | 大小 10,664,896 字节，完全匹配 | **PASS (哈希精确一致)** |
| **54MB 状态底稿 SHA256** | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 大小 54,230,145 字节，完全匹配 | **PASS (哈希精确一致)** |
| **18600 端口状态** | 端口空闲，可部署独立 Gate | `PORT_18600_FREE` (无任何进程监听) | 监听数为 0 | **PASS (端口就绪)** |
| **T009 v6 状态** | 进程已退出，健康已失效 | `STOPPED`，进程数 = 0 | 存活数 = 0 | **PASS (确认已停止)** |
| **T009 v6 历史 Health** | 严禁引用过期健康文件 | 记录时间 17:08 UTC，年龄已超 1800s | `age > 1.0s` 超限 | **FAIL_CLOSED_REJECTED (硬性拒绝)** |

---

## 3. 生产闭包加固与核心机制审查

### 3.1 独立新 Gate + Owner 闭包与端口/CPU 协调方案
1. **代码审定标准**：
   - Gate Commit SHA: `b4aee9a7c34089c42c73a7db4cbadd450db57a31`
   - Gate Supervisor Source SHA: `ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac`
   - 引入完整 6 件套源码：`nodeonly_rpc_gate.py`, `nodeonly_supervisor.py`, `nodeonly_health_watch.py`, `nodeonly_log_summary.py`, `nodeonly_stop.py`, `t007_gate_owner.py`。
2. **端口 18600 协调**：
   - 当前 18600 端口实测完全 FREE；
   - 独立 Gate 将以 `nice 19` 监听 `127.0.0.1:18600`，输出独立健康文件至 `/data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json`；
   - 若 T009 随后修复：必须先检查 18600，若已有健康活动 Gate 则直接共享，**严禁拉起第二 Gate 造成端口冲突，更严禁杀死 T007 Gate**；
   - 任何一方的停止脚本严格基于 own PID 退出，绝不杀其它线。
3. **CPU 协调与 Engine 互斥**：
   - 全节点至多 1 个 `rh-engine` 运行，`nice 19` 优先级；
   - 启动前强行互斥扫描 `pgrep -f rh-engine`，任何并发尝试直接 Fail-Closed。

### 3.2 元数据缺失 658 池绝不假支持审计
1. **候选池统计**：
   - 候选池总计 3759 个；
   - Phase A 基线池：3023 个；
   - 补集候选池：736 个；
   - 成功解析元数据池：78 个；
   - Phase B 最终包含池数：3101 个（3023 + 78）；
   - **缺失元数据池：658 个**。
2. **零 Mock 铁律**：
   - 这 658 个池因链上工厂事件缺乏 poolId、代币地址或费率归入 `missing_from_source` / `UNRESOLVED_UNCOVERED`；
   - **绝对不假支持，严禁使用任何 mock 假数据，Phase B 严格保持 3101 池**；
   - 代码与启动合同中明确标注 `REJECTED_UNSUPPORTED_METADATA_GAP`。

### 3.3 严格采样步长与连续性纪律
1. **采样步长 `<= 0.5s`**：
   - 超过 0.5s 立即抛出 `FAIL_CLOSED_SAMPLE_INTERVAL_EXCEEDS_0_5S`；
2. **`stop_on_gap` 强制为 True**：
   - 配置为 False 立即抛出 `FAIL_CLOSED_STOP_ON_GAP_MUST_BE_TRUE`，严禁通过碎片拼接认证 3600.0s；
3. **有效时间要求**：
   - Phase A 与 Phase B 各自连续有效秒数必须 `>= 3600.0s`，未达标整体状态报告为 `NOT_RUN`。
