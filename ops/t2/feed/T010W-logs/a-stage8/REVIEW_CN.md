# T010W-A8 状态模块集成与真实影子接线验收评审报告 (纯Mac/Mock)

## 1. 任务背景与执行纪律核验
- **任务代号**: T010W-A8
- **阶段目标**: 状态模块集成与真实影子接线（纯 Mac / 离线 Fake Transport，不启动节点）
- **基线提交**: `361568964b4c73041935cbb53c48fbeee90351b8` (A7 clean)
- **E1 合入提交**: `cbd0b457c35d81a742db35988e22aeb6374b1e91` (cherry-pick 提交为 `5b9358844ba0a9f5c49ddfe272db152c1e860955`)
- **工作区路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int`
- **分支**: `r20/feed-w3leg-int`
- **安全红线遵从核验**:
  1. 纯 Mac 离线开发与 Fake 传输层，真实网络连接数 = 0；
  2. 节点 SSH 与直接 RPC 执行数 = 0，远程磁盘写入量 = 0 Bytes；
  3. 签名器、私钥与钱包模块改动数 = 0；
  4. 所有候选 `sendable` 强制为 `False`，三腿策略 `default_off` 强制为 `True`；
  5. 严禁重跑无关 68 路由或 5256 跨阶大实验；
  6. D2 源提交 `59fb72d5` 经父评审裁定为 FAIL，未予合入；D3 luna 尚在 runtime-fix 独立分支修复中，本阶段明确声明 `DEPENDS_D3`，坚决不作假集成。

---

## 2. E1 模块核验与解决冲突合入
- **E1 实际提交核查**:
  - SHA: `cbd0b457c35d81a742db35988e22aeb6374b1e91`；
  - 包含模块: `tools/shadow/w3leg_state_reader.py` 及 `tests/test_w3leg_state_reader.py`；
  - E1 自包含测试 10/10 全部通过，耗时 0.12s；
  - `SOURCE_READY.json` 补充冻结 `actual_commit_sha` 与 `final_commit_sha` 为 `cbd0b457...`；
  - Cherry-pick 至主集成树 `r20/feed-w3leg-int`，冲突数为 0。

---

## 3. 前向 Shadow 真实调用链架构与数据契约

前向影子调用链严格按以下 6 步真实代码逻辑驱动，杜绝仅停留在静态 API 接口定义：

```mermaid
flowchart TD
    subgraph S1["1. 传输与复用"]
        WS["SingleWsMultiplexer<br/>单 WebSocket"]
        SUB1["eth_subscribe('newHeads')"]
        SUB2["eth_subscribe('logs', Whitelist)"]
        WS --> SUB1
        WS --> SUB2
    end

    subgraph S2["2. 并行调度与解耦"]
        RCV["_receiver_loop<br/>后台单接收协程"]
        REQ["call_readonly Awaiter<br/>分配唯一 Request ID"]
        FUT["pending_futures 映射<br/>原生支持乱序返回"]
        RCV --> FUT
        REQ --> FUT
    end

    subgraph S3["3. 异步同 Hash 状态读取"]
        RDR["W3LegStateReader<br/>EIP-1898 eth_call getReserves"]
        GATE1["同 Hash 门禁: 三池 block_hash == canonical_h"]
        GATE2["手续费/税门禁: 白名单+TaxCache=0, 未知FAIL CLOSED"]
        GATE3["架构门禁: V3/V4 显式标记 UNSUPPORTED"]
        RDR --> GATE1 --> GATE2 --> GATE3
    end

    subgraph S4["4. 真实 Rust 二进制报价"]
        BIN["rh-w3leg-shadow (SHA256: 4740646f...)"]
        OUT["真实 exact quote & gross profit<br/>Python 零臆造"]
        BIN --> OUT
    end

    subgraph S5["5. qb+1 因果复测"]
        QUAL["StateQualifierQB1<br/>parent_hash == qb.block_hash<br/>block_gap == 1"]
        REORG["Reorg / 链断裂立即拦截并拒绝复测"]
        QUAL --> REORG
    end

    subgraph S6["6. 契约交付"]
        REC["ForwardCandidateShadowRecord<br/>sendable=False, default_off=True<br/>fill_rate='NOT_RUN', DEPENDS_D3"]
    end

    S1 --> S2 --> S3 --> S4 --> S5 --> S6
```

---

## 4. 受影响测试全量覆盖矩阵 (29 项测试)

所有 29 项受影响测试全部通过，无跳过、无报错：

| 模块 / 测试文件 | 测试名称 | 验证核心事实与边界 | 状态 |
|---|---|---|---|
| `test_w3leg_state_reader.py` | `test_v2_reserves_abi_decode_and_range` | V2 reserves 96 字节 ABI 解码与 uint112 边界 | PASS |
| | `test_eip1898_block_param_validation` | EIP-1898 对象参数与 requireCanonical=True 刚性约束 | PASS |
| | `test_rpc_method_security_discipline` | 只读白名单与写方法拦截 | PASS |
| | `test_awaiter_timeout` | 请求超时熔断 | PASS |
| | `test_three_pool_same_hash_bundle_success` | 三池同 Hash 成功绑束 | PASS |
| | `test_fail_closed_on_unknown_tax_and_fee` | 未知 fee/tax 严格剔除 (FAIL CLOSED) | PASS |
| | `test_v3_unsupported_tick_state` | V3/V4 tick 状态 UNSUPPORTED 拒绝 | PASS |
| | `test_qb_to_qb1_state_qualifier` | q_b 到 q_{b+1} 状态资格鉴定器 | PASS |
| | `test_rust_shadow_binary_exact_quotes` | 真实 Rust 二进制调用与正负毛利 | PASS |
| | `test_degenerate_verdict_reporting` | 样本退化显式报告 DEGENERATE | PASS |
| `test_w3leg_forward_shadow.py` | `test_single_ws_dual_subscription_and_event_demux` | 单 WS 双 subscribe 正常分发 newHeads 与 logs | PASS |
| | `test_out_of_order_reply_and_receiver_no_deadlock` | 异步请求乱序应答匹配，彻底杜绝串行死锁 | PASS |
| | `test_eip1898_same_hash_three_pool_bundle` | 三池同 canonical hash 一致性与分叉池剔除 | PASS |
| | `test_unknown_fee_and_tax_fail_closed` | 未知 factory/fee/tax 严格拒绝 | PASS |
| | `test_unsupported_v3_v4_pools_rejected` | V3/V4 架构显式拒绝 | PASS |
| | `test_real_rust_quote_gross_positive` | 真实 Rust 二进制产出正毛利 (CONDITIONAL_GROSS_POSITIVE) | PASS |
| | `test_real_rust_quote_gross_negative` | 真实 Rust 二进制产出负毛利 (UNPROFITABLE) | PASS |
| | `test_real_rust_quote_rejected_missing_state` | 真实 Rust 二进制因缺税拒绝 (REJECTED) | PASS |
| | `test_qb1_continuity_and_reorg_detection` | qb+1 父子 Hash 连续性核验与 Reorg 拦截 | PASS |
| | `test_qb1_block_gap_break_detection` | qb+1 块号跳跃断裂拦截 | PASS |
| | `test_production_safety_defaultoff_and_sendable_false` | sendable=False 与 default_off=True 刚性断言 | PASS |
| | `test_degenerate_criterion_reporting` | 判据退化报告 DEGENERATE | PASS |
| `test_w3leg_gate_verdict.py` | `test_gate_verdict_filters_ineligible_records` | 分母资格清洗 | PASS |
| | `test_zero_denominator_degeneracy` | 零分母退化隔离 | PASS |
| | `test_sufficient_sample_verdict` | 充分样本判据装配 | PASS |
| `test_w3leg_node_adapter.py` | `test_host_guardrail_disk_and_p4` | 磁盘空间与 P4 窗口护栏 | PASS |
| | `test_poolgetter_budget_limits` | 只读请求预算与 QPS 限制 | PASS |
| | `test_dynamic_tick_range_model` | 动态必要 tick 范围模型 | PASS |
| | `test_three_pool_consistency_gate_and_reorg` | 三池一致性与 Reorg 检测 | PASS |

---

## 5. 事实与数值计算对比 (严守三大反粉饰铁律)

下述比较杜绝形容词，全部给出数值与差值：

| 校验指标 | 实际值 (Actual) | 目标/基线值 (Expected) | 差值 (Delta) | 判定结果 |
|---|---|---|---|---|
| 受影响测试总数 | 29 | 29 | 0.000000 | PASS |
| 测试失败数 | 0 | 0 | 0.000000 | PASS |
| 测试通过率 | 100.0% | 100.0% | 0.000000 | PASS |
| 测试总耗时 | 4.29s | < 30.0s | -25.710000s | PASS |
| Rust 冻结二进制 SHA256 差值 | `4740646f...` | `4740646f...` | 0 (完全一致) | PASS |
| 正毛利输出样本毛利 | 972257600601765696 wei | > 0 wei | +972257600601765696 wei | PASS (正毛利) |
| 负毛利输出样本毛利 | -11919518539933081 wei | < 0 wei | -11919518539933081 wei | PASS (符合预期负毛利) |
| sendable 为 True 的样本数 | 0 | 0 | 0.000000 | PASS |
| default_off 为 True 的样本数 | 5 | 5 | 0.000000 | PASS |
| 真实节点 RPC/SSH 连接数 | 0 | 0 | 0.000000 | PASS |
| 节点落盘字节数 | 0 Bytes | 0 Bytes | 0.000000 | PASS |

---

## 6. 判据退化显式报告 (DEGENERATE)

- **样本规模事实**: 本阶段离线前向影子生成的 `stream_sample.jsonl` 记录数为 $n = 5$ 条。
- **判据门槛规定**: 市场成交率统计及分布裁决要求样本量 $n \ge 30$。
- **退化标记**: 
  - `sample_stream_sample_degeneracy`: **`DEGENERATE_SAMPLE_BELOW_N30`** (实际 $n=5 < 30$, $\Delta = -25$)。
  - **隔离处理**: 该 5 条记录仅作为契约接口核验的 Fixture 证据，**刚性排除出总裁决统计分母**，绝不粉饰为真实市场成交样本。

---

## 7. 生产准入裁决与未就绪路径声明

- **CODE_INTEGRATION_STAGE_GATE**: `PASS` (同 Hash 状态读取与前向影子离线调用链已在纯 Mac/Mock 环境中完整联通)
- **NODE_LIVE_READINESS**: `FALSE`
- **LIVE_FILL_RATE_STATUS**: `NOT_RUN`
- **依据与事实**:
  1. 真实成交率 (fill rate)、真实候选生成率与真实毛利收益率必须依赖生产节点真实 live 数据，当前为离线 mock，主脑尚未排程真实节点执行，严禁编造成交样本；
  2. D2 因父验收 FAIL 被拒绝合入，D3 luna 在独立 runtime-fix 分支进行最终修复中，前向调度的运行护栏（包括真实节点 P4 窗口探针、真实 nice/PID 身份核验、白名单）明确依赖并声明为 **`DEPENDS_D3`**；
  3. 所有候选强制保持 `sendable = False` 与 `default_off = True`，未生成且不交出任何 live 执行命令。
