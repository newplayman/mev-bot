# T-007 Netmetrics 注入适配与启动三级集成规范 (integration.md)

本指南面向 `t007shadowprep`、`preflight` 以及后续启动三级执行器，明确如何接入净额与 gasUsed 测量适配器。

---

## 1. 核心问题定位与设计决策

1. **原 T018 工具缺陷**：
   - 原工具 `shadow_candidate_fillsim.py` 调用了 `debug_traceCall`，但仅通过 `rpc_summary` 保留了布尔值与结果类型，丢弃了 root `gasUsed`。
   - `analyze_shadow_fillsim.py:463` 无法扣除 gas 成本，净额被迫置空。
2. **本工具解决方案**：
   - 本套测量工具独立位于 `tools/chain_census/`，**绝不侵入或修改已冻结的共享 T018 源码**。
   - 提供最小可注入适配器 `t007_netmetrics_collector_adapter.py`，允许后续执行三级在执行 `samehash debug_traceCall` 时无缝拦截并抽取字段。
   - **语义约束**：反事实模拟未上链交易绝不命名为 `receiptgas` 或 `receipt_gas`，统一命名为 `trace_root_gas_used`。
   - **无常数估算**：缺失 gasPrice 或额外费用时，严格输出 `None` / `UNKNOWN`，严禁估计单笔 9.3e-7 ETH。

---

## 2. 核心模块与文件 SHA256

| 模块文件 | 角色说明 | SHA256 校验和 |
|---|---|---|
| `tools/chain_census/t007_netmetrics_collector_adapter.py` | 最小注入适配器，提取 root gasUsed、错误与费用来源 | `2598ec012d726aad5df4e3b009fbd706bc751f59da8a6023229cd2f014c6b935` |
| `tools/chain_census/t007_netmetrics_reducer.py` | 每组指标聚合器，处理 qb+1/qb+2 独立情景、去重上下界、尝试 gas 累加 | `329c061e5babefaf3266d55818e5807a38c51761dc2c67afa2921a675a458fce` |
| `tools/chain_census/t007_netmetrics_observability.py` | 差值观察性报告器，处理路由补集划分、有效时长判据、动态判据拼装 | `ebb9800dda0f4cbc5a7f33097fbd9deb1f98e8577928bccd80c8277d79df2fd4` |
| `tools/chain_census/t007_netmetrics_cli.py` | 统一诊断与分析 CLI | `da030dab2378183f1c77c462f48cff3d7c7ecd13d073c133b2622970a3e681e3` |

---

## 3. 确切 Adapter API 与接入方法

### 3.1 注入调用示例 (Collector Adapter)

在调用节点 `debug_traceCall` 返回原始 JSON 响应后，直接传入适配器：

```python
from tools.chain_census.t007_netmetrics_collector_adapter import adapt_fillsim_trace

# 节点原始 trace 响应 (通过 18600 本地研究端口)
trace_rpc_response = {
    "ok": True,
    "result": {
        "type": "CALL",
        "gasUsed": "0x1d4c0",  # 120,000 gas
        "calls": [...],
        "logs": [...]
    }
}

# 适配抽取
adapted_row = adapt_fillsim_trace(
    trace_rpc_response=trace_rpc_response,
    executor_address="0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
    candidate_row=candidate_row,  # 包含 max_fee_per_gas 等上下文
    block_header=block_header,    # 包含 baseFeePerGas
    is_synthetic=False,           # 严格区分 actual_recorded vs synthetic
)

# adapted_row 输出结构保证包含：
# - "table_partition": "actual_recorded"
# - "trace_root_gas_used": 120000 (仅 root 级，绝非子调用累加，拒绝负数)
# - "fee_context": {"base_fee_per_gas": ..., "effective_gas_price": ..., ...}
# - "outcome": "ArbExecuted" | "ArbSkipped" | ...
```

### 3.2 18600 研究端口白名单配置

节点 RPC 端口必须在配置中开放方法白名单，防止调用被拦截：
```json
{
  "http_port": 18600,
  "rpc_allowlist": [
    "debug_traceCall",
    "eth_call",
    "eth_getBlockByNumber",
    "eth_getBlockByHash"
  ]
}
```
*注：本地测试与诊断在无网络环境下运行，仅读取 local 原件与保留的 fixtures，不伪造网络探针。*

---

## 4. 离线诊断与观察性运行命令

### 4.1 运行原件 Schema 诊断
```bash
python3 tools/chain_census/t007_netmetrics_cli.py diagnose \
  --fillsim "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl"
```

### 4.2 运行观察性比对 (Baseline vs Expanded)
```bash
python3 tools/chain_census/t007_netmetrics_cli.py observe \
  --baseline-candidate <PATH_A> \
  --expanded-candidate <PATH_B> \
  --baseline-sim <SIM_A> \
  --expanded-sim <SIM_B> \
  --baseline-seconds 3600.0 \
  --expanded-seconds 3600.0 \
  --plan-config <CONFIG_PATH> \
  --eth-usd 2500.0 \
  --outdir <OUTPUT_DIR>
```
*若任意输入文件缺失，CLI 自动生成 `status.json` 并输出 `status: "NOT_RUN"`，拒绝伪造运行。*
