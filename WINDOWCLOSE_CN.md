# T010 节点研究窗收尾与交付报告 (WINDOWCLOSE_CN.md)

## 1. 任务背景与执行概览
- 任务名称: `T010_windowclose` (三级节点研究窗收尾与交付)
- 分支: `r20/census-t010-windowclose`
- 目标节点: `18.191.158.48` (AWS EC2)
- 远端研究窗路径: `R=/data/census_work/t009_uniswapx_nodepaired_20261008T1250Z`
- 主产物目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census`
- 执行模型: `Gemini 3.8 Flash (Medium)` (通过 agy CLI 调用)
- 交付状态: `COMPLETED`
- 结论约束申明: **严禁声称赚钱；观察到的 Fill 仅代表链上撮合事件，不等于我方具备可执行套利空间。结论为负是预期且完全可接受的结果。**

---

## 2. 闸门与环境前置核验 (定量数据)

在执行任何 RPC 与抓取前，通过只读 SSH 引用严格核查节点运行环境：

| 检查项 | 判定条件 | 测量数值 | 差值 / 裕量 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **P4 暂停文件** | 文件不可存在 | `ls -ld /data/census_work/P4_WINDOW` 返回 `No such file or directory` | 差值: 0 个暂停标记存在 | **PASS** |
| **Root 根分区使用率** | 使用率 <= 85.0% | 使用量 31,257,844 KB / 总量 49,691,512 KB = 62.90% (即 63%) | 85.0% - 62.90% = +22.10% (剩余可用 18,417,284 KB) | **PASS** |
| **健康闸门健康度** | healthy == true | `true` | 无偏差 | **PASS** |
| **健康闸门闭合状态** | fail_closed == false | `false` | 无偏差 | **PASS** |
| **健康状态新鲜度** | 当前时刻 - 记录时刻 <= 1.0s | 记录时刻: 1791469666.0021s, 检查时刻: 1791469666.0243s | 延迟: 0.0222s <= 1.0s (裕量 +0.9778s) | **PASS** |
| **RPC 闸门端口** | 127.0.0.1:18600 存活 | 成功响应 eth_chainId (0x1237) | 无偏差 | **PASS** |

---

## 3. Postdecay 只读抓取脚本执行记录 (SCOPE 3)

### 3.1 脚本源与一致性验证
- 远端目标: `/data/census_work/t009_uniswapx_nodepaired_20261008T1250Z/node_45_postdecay_nonce_readonly_primary.py`
- 本地源件: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_45_postdecay_nonce_capture.py`
- 远端 SHA256: `43850f04eb1468fcfb891a346052a5bea73d153ad84546441865c8736f36999f`
- 本地 SHA256: `43850f04eb1468fcfb891a346052a5bea73d153ad84546441865c8736f36999f`
- 差异: `0` (内容绝对一致)

### 3.2 实际执行命令与退出码
- 执行命令: `python3 /data/census_work/t009_uniswapx_nodepaired_20261008T1250Z/node_45_postdecay_nonce_readonly_primary.py`
- 退出码 (exit code): `0`
- 执行输出: `{"capture": "/data/census_work/t009_uniswapx_nodepaired_20261008T1250Z/node_45_postdecay_nonce_actual.json", "calls": 48, "elapsed_s": 0.08910751342773438, "error": null}`
- 资源与预算消耗:
  - RPC 预算上限: 48, 实际消耗: 48, 剩余: 0 (未超支)
  - 墙钟耗时上限: 25.0s, 实际耗时: 0.0891s, 裕量: +24.9109s
  - 错误信息: `null`

### 3.3 产物拉回与交付
- 本地保存路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_45_postdecay_nonce_actual.json`
- 本地 SHA256: `5e7866753922901c4f550dfd6435aef0a1f2e8a5233656d787186fbc2dccfa16`
- 远端 SHA256: `5e7866753922901c4f550dfd6435aef0a1f2e8a5233656d787186fbc2dccfa16`
- 差异: `0`
- 说明: 文件名含 `primary` 仅代表首要数据抓取规格，不意味着二级任务执行；该产物已就绪，可供后续 `T010_postdecayeligibility` 读取。

---

## 4. 进程生命周期与自然收尾核实 (SCOPE 4)

对本研究窗四个专有 PID 进行了精确存在性与命令归属核实：

| PID | 所属组件 | 启动时间戳 (epoch) | 计划时长 / 截止时间 | 实际退出原因 / 状态码 | 自然退出核实 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **430703** | Collector (`paired_observer`) | 1791465951.9326 (13:25:51Z) | 目标 3600.0s / 截止 14:25:51.932Z | `WINDOW_END` (运行 3600.0001s), exit: 0 | 是 (自然到期退出) |
| **429749** | Log Guard (`node_log_health_summary.py`) | 1791465851.9560 (13:24:11Z) | 目标 3900.0s / 截止 14:29:11.956Z | 目标时长到达退出, exit: 0 | 是 (自然到期退出) |
| **429750** | Observer (`research_health_watch.py`) | 1791465851.9560 (13:24:11Z) | 受 Supervisor 统一生命周期管理 | `RuntimeError:OWN_CHILD_EXIT` 触发终止, exit: -15 (SIGTERM) | 是 (Supervisor自然收尾) |
| **429763** | Gate (`rpc_gate.py`) | 1791465851.9560 (13:24:11Z) | 受 Supervisor 统一生命周期管理 | `RuntimeError:OWN_CHILD_EXIT` 触发终止, exit: -15 (SIGTERM) | 是 (Supervisor自然收尾) |

**Supervisor 判定**:
- `gate_final.json` 记录 `reason`: `RuntimeError:OWN_CHILD_EXIT`。
- 触发机理: `log_guard` 达到预设的 3900 秒安全上限退出 (exit: 0)，supervisor 检测到子进程结束，按照既有保护逻辑向 observer 和 gate 发送终止信号，完成窗口安全关闭。
- 生产或控制文件修改量: `0`
- 手动杀除进程数: `0`

---

## 5. 小报告与过滤抓取产物下载记录 (SCOPE 4)

所有小报告按顺序非原子下载至 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_final_windowclose/`。
未批量拉取原始节点大日志，未覆盖前缀 13 或 45 快照。

| 文件名称 | 相对路径 | 远端 SHA256 | 本地 SHA256 | 状态 | 失败/重试 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `gate_final.json` | `gate_final.json` | `dc8c1bbe0fa9a04fc4127c9e011bda66abb60c5295730a201214ab05a7b3fb9f` | `dc8c1bbe0fa9a04fc4127c9e011bda66abb60c5295730a201214ab05a7b3fb9f` | SUCCESS | 无 |
| `gate_pids.json` | `gate_pids.json` | `0852659332659670a5bffc77f82e257672963a1039ce67ad6ac42948a27b4244` | `0852659332659670a5bffc77f82e257672963a1039ce67ad6ac42948a27b4244` | SUCCESS | 无 |
| `gate_stats.jsonl` | `gate_stats.jsonl` | `1fa8d37f34f2392a632595156850913625a703230ad57043ece57f227f6d283d` | `1fa8d37f34f2392a632595156850913625a703230ad57043ece57f227f6d283d` | SUCCESS | 无 |
| `health.json` | `health.json` | `bb7cafa5b3a929f6de64473dcf629ffe7519a38b312770c4aeca125b71510f2f` | `bb7cafa5b3a929f6de64473dcf629ffe7519a38b312770c4aeca125b71510f2f` | SUCCESS | 无 |
| `node_log_flags.log`| `node_log_flags.log` | `fd803772bdfdceab8e3db5a74518a1dc26e89c5e61104fd51e0d5c01d305369a` | `fd803772bdfdceab8e3db5a74518a1dc26e89c5e61104fd51e0d5c01d305369a` | SUCCESS | 无 |
| `gate.log` | `gate.log` | `0bb10ad7aa7df399901cfee40570fb5314101adbe15526594d2c9302e6953521` | `0bb10ad7aa7df399901cfee40570fb5314101adbe15526594d2c9302e6953521` | SUCCESS | 无 |
| `observer.log` | `observer.log` | `6999ba835d01211301c46aef8a8de650cbe0b72385c93887549892efaf01c354` | `6999ba835d01211301c46aef8a8de650cbe0b72385c93887549892efaf01c354` | SUCCESS | 无 |
| `source_manifest.json`| `source_manifest.json` | `9b3bb80bad466e9e8115688787c06052217e183858445f84b4cc5d5e51e4b5e4` | `9b3bb80bad466e9e8115688787c06052217e183858445f84b4cc5d5e51e4b5e4` | SUCCESS | 无 |
| `collector_source_manifest.json` | `collector_source_manifest.json` | `3d30b1a8d24ad9e774a0be0ce91db51dff51166699be2ac83c57a9fbb014c286` | `3d30b1a8d24ad9e774a0be0ce91db51dff51166699be2ac83c57a9fbb014c286` | SUCCESS | 无 |
| `final.json` | `paired_observer/final.json` | `6c78a51b80620154d6879d04a17d6652888a9f75786a64f2b8a2acbf41bf092b` | `6c78a51b80620154d6879d04a17d6652888a9f75786a64f2b8a2acbf41bf092b` | SUCCESS | 无 |
| `progress.json` | `paired_observer/progress.json` | `ea46e4325ffab29f13d8aa5c4bb8cbecc46f65ba2d2262b0ba096dd16c39f16a` | `ea46e4325ffab29f13d8aa5c4bb8cbecc46f65ba2d2262b0ba096dd16c39f16a` | SUCCESS | 无 |
| `state.json` | `paired_observer/state.json` | `c3befa22232c9bf8aeaa835133e5d9ae61f99869978abfb60697e8f9755b691e` | `c3befa22232c9bf8aeaa835133e5d9ae61f99869978abfb60697e8f9755b691e` | SUCCESS | 无 |

---

## 6. 指标统计与退化分析

1. **Collector 运行数据**:
   - 总轮询次数 (polls): `3600`
   - 捕获唯一定单 (unique_orders): `73`
   - RPC 调用次数: `1128`
   - 错误数 (errors): `0`
   - 输运错误数 (transport_errors): `0`
   - 耗时: `3600.0000772476196` 秒 (与计划 3600.0 秒偏差 +0.000077s)
2. **退化判据评估**:
   - `polls = 3600` (非小样本，无退化)
   - `errors / polls = 0 / 3600 = 0.00%`
   - 若某档定单数 n < 5 则在该档标记 `DEGENERATE`；由于本报告仅汇总窗口状态，无小档位混合判据，总判退化标记为 `NOT_DEGENERATE`。
3. **未决与缺失项 (UNKNOWN)**:
   - 节点上不存在任何未处理异常；未决事项数量: `0`。
   - 无任何缺失值需要占位，未填 0 掩盖。
