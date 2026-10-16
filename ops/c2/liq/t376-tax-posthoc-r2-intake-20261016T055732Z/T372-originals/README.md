# T372 POSTHOC 前缀仿真器与严格绑定套件 (R2)

## 1. 架构与阻断修复对照

本套件严格修复 T365 第一轮中的所有已定位阻断：
1. **严格离线 Binder 全面接通**：集成并校验 `liq_posthoc_binding_v3.py`，全量绑定 source/calldata/amount/route/from/runtime/block/header/prefix/receipt/response，决不弱化为仅读 block。
2. **同块前缀完整构建与系统交易阻断**：严格构建同块所有交易前缀；检测到 ArbOS 0x6a/0x64 等特权系统交易时，显式标记 `SYS_CONTEXT_UNPROVEN`，拒绝自判可成交。
3. **真实事件严格解码**：status=0x1 成功时，由 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` 唯一 emitter 解码 `ArbExecutedN`，精确提取 `exact_profit` 与还本校验；未知链上有效代币价格与 L1 费率时，`total_net` 严格为 UNKNOWN；回滚时 `simulated_gross = None` (UNKNOWN)，决不填 0 或 100% 误差。
4. **RPC 显式激活生效**：`--rpc` 选项连接家庭节点只读 RPC (`http://127.0.0.1:8547`)，受 `/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py claim("T372")` 共享 ≤5 次/秒限速与方法硬白名单约束，完整记录请求与响应的原字节 SHA256。
5. **Schema 统一映射与判据退化自检**：流式解析兼容 `events.jsonl`、`nodestate-events.jsonl` 及 `frozen_four_would_send.json`，原始行 SHA 与规范化 JSON SHA 分别独立计算；合格样本数 n < 5 时，状态如实标为 `DEGENERATE`，不冒充 PASS。

## 2. Schema 映射表

| 目标字段 | 原始输入来源 (events.jsonl / frozen json) | 验证条件与缺失处置 |
| :--- | :--- | :--- |
| `record_sha` | 原始输入文本行 / 原始字节 SHA256 | 不得覆盖，保持原样 |
| `norm_record_sha` | `json.dumps(obj, sort_keys=True, separators=(',',':'))` SHA256 | 规范化 SHA，与原始 SHA 严格区分 |
| `block` | `block` / `feed_seq` / `blockNumber` (hex) | 缺项则 UNKNOWN |
| `idx` | `trigger_index` (int) | 触发交易在块内的序号 |
| `prefixlen` | 前缀交易总数 (int) | 与块头交易序列比对 |
| `call_sha` | `calldata` 字节 SHA256 / `calldata_sha256` | 严格由 calldata 字节导出 |
| `from` | 部署拥有者 `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a` | 状态比对 |
| `runtime_sha` | `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4` | 严格比对 14231 字节 |
| `local_gross` | `gross_profit_wei` (Wei) | 预期毛利，<=1000 Wei 标 DEGENERATE |
| `sim_status` | `0x0` -> REVERT, `0x1` -> SUCCESS | 真实 RPC / 模拟状态 |
| `simulated_gross` | `exact_profit` (成功时) / `None` (回滚时) | 回滚时严格为 None/UNKNOWN |
| `exec_gas` | `execution_gas` (gas) | 执行 Gas |
| `l1_gas` | `l1_gas` (gas) | L1 专用 Gas，与 exec_gas 独立，不重复加 |
| `quote_error` | `abs(sim_gross - local_gross) / abs(local_gross)` | 仅在合格样本计算 |
| `unknown_reasons` | 错误原因与未知项清单 | 包含 REVERT、SYS_CONTEXT_UNPROVEN 等 |

## 3. CLI 运行说明

### 离线回放 (默认 0 网络访问)
```bash
python3 scripts/liq_posthoc_prefix_simulator.py \
  --input raw/frozen_four_would_send.json \
  --out out/replayed_four_would.jsonl \
  --cache raw
```

### 在线模式 (--rpc 显式生效并记录审计)
```bash
python3 scripts/liq_posthoc_prefix_simulator.py \
  --input raw/frozen_four_would_send.json \
  --out out/replayed_four_would.jsonl \
  --cache raw \
  --rpc \
  --endpoint http://127.0.0.1:8547 \
  --audit-out out/rpc_live_audit_trail.json
```

## 4. 测试与验证执行
单元测试套件包含 13 个独立测试用例（覆盖破坏性调用审计、回滚未知语义、正确与错误 Emitter、多重事件排他、路由连续性、ArbOS 0x6a 标记、退化自检、Gas 分离与网络拦截等）：
```bash
python3 -m unittest discover -s tests -v
```
退出码：`0`（13/13 OK）。
