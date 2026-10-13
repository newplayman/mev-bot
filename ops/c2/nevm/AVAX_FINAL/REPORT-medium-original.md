# Avalanche(43114) 次级普查 PARTIAL_BUDGET_STOP 离线验收与恢复审计终判

### 1. 任务背景与执行边界
- **停机现场**: 原进程 PID 3823134 正常退出，守护 ND-F3769684 在线。`avax.log` 停于 10:37:15Z，阶段3 执行 `fetch_actor_failure_receipts` 触发 `RpcError: global request budget reached (40000)`，状态写为 `PARTIAL_BUDGET_STOP`，耗用 57,756,771 字节，无最终 `result.json`。
- **离线与安全红线**: 本次审计严格在无网络模式下执行，使用断网阻断类 `OfflineRpcPool`（对任何网络方法抛异常），无 RPC/API 请求，仅在 U26D 专用目录 `avax_offline_accept_20261013` 和工作树分析。

### 2. 覆盖度严格量化 (基于物理持久化文件)
- **阶段1 (Swap 日志)**: 6/6 分块完整，获取 29,592 条日志、20,549 笔 Swap tx、3,186 笔候选 tx（涉及 2,453 个候选块），覆盖率 **100% COMPLETE**。
- **阶段2 (候选块回执)**: 2,453 个候选块全部完成处理，缓存 5,897 笔回执（含 57 个 bulk 完整块），候选 tx 回执缺失 0 笔，覆盖率 **100% COMPLETE**。
- **阶段3 (全窗失败回执扫描)**: 目标全窗 97277059..97298680（21,622 块）。`actor_failure_blocks_complete.jsonl` 实存 17,937 行，范围为严格连续的 97277059..97294995，实际覆盖率为 **82.96% (PARTIAL)**。剩余 3,685 块未扫描。已持久化同签名者失败回执 506 笔。

### 3. 离线重算结果与数据
- **循环套利筛选**: 307 笔 cyclic tx（排除 1 笔 msg.value 原生支付，标记 29 笔 LP 复合操作），涉及 332 个池、20 种代币。
- **Gas 与费用**: 循环套利 gas 消耗 1.034976 AVAX≈$10.71；已扫出的 506 笔失败回执消耗 gas 1.388643 AVAX≈$14.37（以 10/13 记录价 $10.3511591327USD 计账，非历史成交价）。
- **毛利与净利范围**: 离线禁止外联定价，20 种代币价格严格保持 **UNKNOWN**，全窗毛利与完全扣费净利保持 **UNKNOWN**（严禁将缺失记为 $0 或无机会）。仅以 WAVAX 结算的 225 笔套利子集毛额 $9.10、gas $4.42、毛净差 $4.67。
- **机器人集中度**: 22 个 bot 合约、63 个 EOA；笔数 top1 合约占 39.41%（121 笔），top3 合约占 75.90%（233 笔）。

### 4. 完整子窗挽救分析 (Subwindow Salvage)
- **子窗结论**: **否 (无法脱离网络 RPC 证明完整子窗)**。虽然块 97277059..97294995（17,937 块）阶段1/2/3 在块维度完整，但原始缓存仅在 `manifest.json` 持久化了全窗起止块时间戳，中间块及 97294995 的时间戳未单独落盘；且代币历史价格未缓存。按事实为本原则，不归一化或伪造子窗，结论保持 UNKNOWN。

### 5. 剩余工作计划与预算申请
- **剩余工作**: 剩余 3,685 块失败扫描；按观察到的每块 2 次 RPC 调用（`eth_getBlockByNumber` + `eth_getBlockReceipts`），需约 7,370 次请求。
- **执行参数限制**: 建议全局预算调至 55,000（追加 15,000 请求），限速 <=2 RPS、并发 <=2 workers、内存 <=3GB。续跑命令:
  `nice -n 10 /usr/bin/python3 -u code_avax/tools/onchain_research/nc_launch.py --plan avax_plan.json --data-dir /home/u00/mev-research/nevm/t106_nc/avax_data --max-hours 14.0 --max-requests 55000 --max-bytes 3221225472`
- **预算状态**: **NEED-APPROVAL**（需 c2/一级审批追加额度，本次严禁私自发起重跑）。

### 6. N-R 推荐行更新与终判
- **终判状态**: **PARTIAL**。
- **N-R 推荐行**: 链日常成本 $0（U26D 共用 + 免费 RPC），代币库存/单笔借还比例 UNKNOWN，我方可达净收益 UNKNOWN（等待补扫与历史定价），策略建议**待命**（保留低频影子与配置，不因未完成普查而关停）。产物见 `ops/c2/nevm/AVAX_FINAL/{audit.py,audit.json,result_partial.json,REPORT.md}`。
