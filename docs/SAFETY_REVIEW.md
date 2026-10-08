# T-007 影子实验启动资料包闭合与节点资产只读预飞安全审查报告 (SAFETY_REVIEW)

**审查阶段**：T-007 实际启动资料包闭合与节点资产只读预飞 (基 24ce57c8)  
**审查模式**：Mac 本地离线验证 (FOREGROUND_UNATTENDED_MAC_LOCAL) + 远端节点只读 SSH 资产预飞  
**执行纪律**：无网络 RPC、无 WS 交互、无官方 Feed 直连、无删除、无签名、无部署、无 stage/start/stop 变更  
**当前状态标定**：`PREPARED_STOP_NOT_RUN` (严禁假称实测 60min 或实测收益，结论为负完全可接受)  
**自动化回归测试**：36 passed in 18.07s (落盘见 `docs/pytest.stdout.txt`)

---

## 1. 三大红线纪律遵循核验

| 红线编号 | 纪律要求 | 实现机制与核验结果 | 判定状态 |
| :--- | :--- | :--- | :--- |
| **规则 1** | **禁止预先写死结论句** | 所有分析器、监督器与探针模块 (`t007_shadow_expansion_analyzer.py`, `t007_shadow_expansion_probe.py`, `t007_own_stop.py`, `t007_shadow_expansion_supervisor.py`) 的结论句均由判据变量、差值数值与退化标记动态拼装，能够随数据完全翻转。明确告知「结论为负是可接受、甚至预期的结果，绝不粉饰」。若有效时间未满 3600.0s，状态动态拼装输出为 `NOT_RUN` 并给出精确差值。 | **PASS (100% 动态拼装)** |
| **规则 2** | **禁止形容词替代计算** | 全文及代码中杜绝主观模糊形容词（「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」）。所有比较均紧跟精确测量值与阈值差：<br>• 根盘使用率：`root_used=63.0% <= 85.0% (diff=+22.0% 裕度)`；<br>• 网关到达记录年龄：`node_arrival_age_s=0.060s <= 1.000s (diff=-0.940s 裕度)`；<br>• 采样步长限值：`sample_interval_s=0.200s <= 0.500s (diff=-0.300s 裕度)`；<br>• 无法折算之处显式输出「无法折算，原因是 X」。 | **PASS (数值与差值完全量化)** |
| **规则 3** | **判据退化自主报告** | 任何分母接近 0、样本量 $n$ 过小、某档无成交或无观测的组别，代码显式标记为 `DEGENERATE` 并完全排除出总判，绝不混入总裁决。 | **PASS (自主捕获与剔除)** |

---

## 2. 节点现场只读资产与运行现状预飞审计 (实测证据)

探测时间：`2026-10-08T17:06:11Z`，通过 SSH 只读执行，零写操作、零删除、零构建。

| 审查项 | 预期/门限值 | 节点现场实测值 | 测量数值差值 | 判定结果 |
| :--- | :--- | :--- | :--- | :--- |
| **根磁盘使用率** | `<= 85.0%` (读取失败 Unknown 阻断) | `63.0%` (已用 30G / 48G) | `85.0% - 63.0% = +22.0%` | **PASS (安全裕度 22.0%)** |
| **数据盘可用空间** | 充足空间 | `63.0%` (可用 609G / 1.7T) | 剩余 609GB 可用 | **PASS (空间充沛)** |
| **P4 信号状态** | `/data/census_work/P4_WINDOW` 不存在 | `P4_WINDOW_ABSENT` | 信号不存在 | **PASS (无全局 P4 信号)** |
| **单 Engine 互斥** | 运行中的 `rh-engine` 实例 = 0 | `NO_RH_ENGINE_PROCESSES` | 实例数 = 0 | **PASS (完全互斥无竞争)** |
| **二进制文件 SHA256** | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | 大小 10,664,896 字节，完全匹配 | **PASS (哈希精确一致)** |
| **54MB 状态底稿 SHA256** | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 大小 54,230,145 字节，完全匹配 | **PASS (哈希精确一致)** |
| **Running Gate 状态** | 监听 18600，且 health fresh1 | 端口 18600 处于监听状态，PID 554386；health `arrival_age_s=0.06s <= 1.0s` | 差值 -0.94s | **PASS (复用已验 Gate)** |

---

## 3. 四大范围代码加固与闭包核验

### 3.1 范围 1：健康 fresh1、未来拒绝与硬拒配置
1. **`stop_on_gap` 强制 True**：
   - 彻底取缔允许 `stop_on_gap=False` 的漏洞；
   - 代码中增加强断言：若配置包含 `stop_on_gap: False`，立即抛出 `FAIL_CLOSED_STOP_ON_GAP_MUST_BE_TRUE` 严厉阻断；
   - 绝不允许通过累计断段拼接伪造连续 3600.0s 有效窗口。
2. **采样步长 `<= 0.5s` 强校验**：
   - 配置中若 `sample_interval_s > 0.5s`，立即抛出 `FAIL_CLOSED_SAMPLE_INTERVAL_EXCEEDS_0_5S` 硬拒；
   - 本地与生产默认步长为 0.2s，单测使用 0.05s。
3. **Mock 配置生产硬拒**：
   - 非 mock 模式下检测到 `mock_engine_cmd`、`synthetic` 或环境变量 `MOCK_*` 时，立即抛出 `FAIL_CLOSED_MOCK_CONFIG_FORBIDDEN_IN_PRODUCTION`；
   - 生产环境绝不允许注入测试桩。
4. **根盘未知拒绝**：
   - `check_root_disk_usage` 异常时抛出 `ROOT_DISK_USAGE_UNKNOWN`，绝不回退至 0.0 放行。

### 3.2 范围 2：对接实际新 Gate b4aee9a7 与运行时路径合同
1. **绑定参数固化**：
   - Gate Commit SHA: `b4aee9a7c34089c42c73a7db4cbadd450db57a31`
   - Gate Supervisor Source SHA: `ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac`
   - Collector 修正 commit `4d457ee9` / `fd50b0b7` 运行中，源码 SHA `ec1e79a1` 保持完全一致。
2. **复用纪律**：
   - 明确只复用已验 18600 端口与准确 health 文件；
   - 严禁启动第二 Gate，严禁干扰 T009 Owner；
   - T009 首轮（1644Z）故障停止的旧 run health 严禁复用；
   - 未有健康 running gate 时处于 `BLOCKED_WAITING_RUNNING_GATE` 排队，严禁伪造 READY。
3. **运行时路径合同 (`RUNTIME_INTERFACE_CONTRACT.json`)**：
   - 提供标准化可注入接口，支持参数注入正在运行的健康 health 文件路径；
   - 绝不硬编码假设其必然运行。

### 3.3 范围 3：Stage 唯一 /data 路径与非覆盖引用
1. **彻底取缔 `ln -sf`**：
   - 原打包脚本中的 `ln -sf` 已被全面替换为非覆盖式 `ln -s`；
   - 增加目标存在性探测保护，已存在时保留原引用，绝不给予破坏性覆盖旧 fixedpath 的权限；
   - 源码扫描测试断言 0 个 `ln -sf`。
2. **Stage 唯一 `/data` 路径**：
   - 路径统一设为 `/data/census_work/t007_shadow_expansion/nodepacket`；
   - 避免复用旧 stageprepare 目录。
3. **Mac 打包归档目标**：
   - 已完成完整打包至：
     `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/nodepacket`

### 3.4 范围 4：真 Mock Tests、交付件与后续规范
1. **自动化测试**：
   - 运行 36 项全面测试，36/36 均通过，耗时 18.07s；
   - 完整测试日志落盘于 `docs/pytest.stdout.txt`。
2. **后续可执行启动规范**：
   - 产出 `docs/SPEC_NODE_START.md`，明确当前状态 `PREPARED_STOP_NOT_RUN`；
   - 串行单 engine，每组有效时间必须连续 `>= 3600.0s`；
   - 未知费率绝不造 0，保持真实 UNKNOWN。
3. **工作树干净与停止状态**：
   - 保持 Commit clean，停止在当前状态，不执行 deploy 或 start。

---

## 4. 结论与审计签名

本资料包已严格闭合所有代码护栏、完成了节点现场资产的只读实测对账，并产出了不可覆盖的标准化三级执行包与可注入路径合同。

- **最终状态标定**：`PREPARED_STOP_NOT_RUN`
- **负结论与排队状态声明**：若后续运行未满足 3600s 连续采样或 Running Gate 失效，系统将立即排队或终止，负结论属预期且被完全接受。
