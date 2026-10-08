# Feed 影子验证与预判入口接口（批次 C）

本设计只产出影子预测与评估意图。预判事件复用 block-final 的评估入口；接口没有发送、签名、钱包、nonce 或 RPC 方法。

## 离线输入审计与已知限制

`tools/feed_shadow_validation/audit_exact80.py` 对 T-005 exact80 原始记录输出 `feed-shadow-input-audit/v1`。当前原件 80/80 的 `tx_index` 为 0；80/80 的发送者 `from` 账户出现在 `prestate.pre`，其中5条记录有 `code` 字段，因此不能将这些账户统称为EOA；65/80 的调用入口 `to` 账户缺失，其余15笔入口账户存在、2笔包含storage槽。工具逐行保留原始完整 feed envelope，并调用既有 stage0 decoder 解出每块签名交易与触发交易前缀；这是完整 feed payload 证据，不等于完整链上 parent state/read-set。`expected.actual_states` 是既有诊断/日志状态，不是本工具新跑出的预测，不能当作前向影子命中率。签名交易 chain_id 单独统计，网络 chain context 仍为 UNKNOWN。

更正历史简写：这里不是“65个EOA缺失”。`from` 发送者账户80/80在 prestate 中；缺失的是调用入口 `to` 的65/80个账户。两种账户角色不同，不能互换表述；5条sender记录含 `code` 字段，账户存在本身也不证明EOA。审计JSON保留每条原始prestate diff、完整feed envelope、historical expected/log诊断字段和可解出的signed prefix；它不会把这些历史字段升级成full parent-state或known-readset证据。

当前原件对 ArbOS 内部类型 `0x6a` 是否影响池状态没有隔离证据，因此审计写 `UNKNOWN`。缺失账户、槽、prefix 或 L1/ArbOS 上下文必须显式记录；不得填空账户、以零槽补齐或将它们放进模拟成功分母。

## JSONL 评估输入

每行是一笔 feed 交易与一个池的配对；数值可用整数或十进制/十六进制字符串。状态字段必须齐全：V2 为 `reserve0/reserve1`；V3、V4 为 `sqrtPriceX96/tick/liquidity`。V4 的池身份应使用 canonical poolId。模拟失败、未跑、状态缺失、日志缺失分别保留，不作为命中或未命中。

```json
{"tx_hash":"0x…","feed_seq":123,"tx_index":2,"pool_id":"0x…","pool_type":"V4","simulation_status":"simulated","prediction_source":"FEED_REVM_SEQUENTIAL","predicted_state":{"sqrtPriceX96":"123","tick":-4,"liquidity":"99"},"actual_state":{"sqrtPriceX96":"123","tick":-4,"liquidity":"99"},"actual_source":"forward_same_host","actual_state_source":"node_8548_logs_or_block_state","qualification":{"qualified":false,"reasons":[],"gates":{"parent_anchor":true,"prefix_complete":true,"environment_complete":true,"chain_id_matches":true,"l1_context_complete":true,"arbos_semantics_supported":true}},"feed_recv_mono_ns":1000,"decode_started_mono_ns":1010,"decode_done_mono_ns":1100,"maintenance_done_mono_ns":1120,"queue_enter_mono_ns":1130,"simulation_started_mono_ns":1150,"prediction_done_mono_ns":1200,"actual_log_mono_ns":1300,"clock_domain_id":"nitro-CLOCK_MONOTONIC-epoch-7","actual_log_clock_domain_id":"nitro-CLOCK_MONOTONIC-epoch-7","pipeline_components_complete":true}
```

在 Mac 离线跑出的耗时不能和历史节点 mono 时间相减。只有完整记录并按时序校验 feed 到达、decode开始/完成、状态维护完成、queue进入、simulation开始/完成，且 feed、预测完成、实际日志到达使用相同节点 monotonic domain 时，才计算 `actual_log_mono - prediction_done_mono` 与 `prediction_done_mono - feed_recv_mono`。否则两项都为 JSON `null`，附带缺失原因。条件成本模型须另存为独立数据，带明示假设；不能写入实测净提前字段。

`evaluate.py` 接受块/tx结果及嵌套 `pool_rows`，按继承上下文展开为逐池行。它要求 `prediction_source=FEED_REVM_SEQUENTIAL`、B的 `qualification` 对象及六个bool gates：`parent_anchor/prefix_complete/environment_complete/chain_id_matches/l1_context_complete/arbos_semantics_supported`；`actual_source` 可在行顶层或 qualification 对象中。它不采信输入里的 `qualified:true`；按字段重新计算。只有 `forward_same_host`、`replay_causal` 且六门全通过的记录进入因果eligible尝试；`diagnostic_fixture/NONE`、其它模拟器或缺门只可计为诊断匹配。事件键使用 `(block_hash?, tx_hash, pool_id, pool_event_ordinal?)`；没有tx hash或pool id的行不可资格。完全相同重复观测只计一次；同键字段冲突会使该键预测与实际状态变为UNKNOWN并排除，不能择优。最终 operational denominator 是所有去重后该池型的触发/候选记录（包括 gate=false/cache miss、失败、缺状态和冲突）；只把合格并完成完整状态比较的样本放进 `conditional_compared_denominator`。输出两者、operational hit 数、conditional accuracy、trigger coverage 和诊断匹配数，避免 gate=false 被提前剔除后造成幸存偏差。最少30个真正 qualified/compared 样本才评 accuracy；样本不足标 `DEGENERATE`，不输出0%假准确率。若无任何可比较样本，operational accuracy 为 `null`；仍可报告 operational hit count=0 与 trigger coverage=0。门槛按 operational hit / operational denominator ≥99%。实测net lead仅允许 `actual_source=forward_same_host`，且同一时钟域的stage timestamps完整有序；`replay_causal`只可参与状态精度而不计算实测提前量。若B当前返回 `actual_source=NONE` 与 `actual_state=null`，所有相等预测仅作为诊断，不是实际状态命中。

```sh
python3 tools/feed_shadow_validation/audit_exact80.py \
  --exact80 ../mev-bot-artifacts/ops/t2/feed/T005-supplement/exact80.json \
  --output tools/feed_shadow_validation/evidence/exact80-audit.json
python3 tools/feed_shadow_validation/evaluate.py \
  --predictions /path/to/shadow-pairs.jsonl \
  --output /path/to/evaluation.json
python3 -m unittest discover -s tools/feed_shadow_validation -p 'test_*.py' -v
```

## 预判触发通道

输入 adapter 在 feed 解码后绑定 `epoch`、feed sequence/L2 block number、已核验的 parent hash、payload digest、transaction hash 和块内 index。feed 时的 child block hash允许为null；已核验parent+epoch+sequence+digest组成 provisional 身份并立即进入 `block_final_shared_evaluator`，无需等 child hash，不允许走发送路径。block-final 到达后再核验 sequence、parent与payload digest，并将 canonical child hash 回填到 provisional 记录；payload/parent冲突时撤销该序列的预测缓存并记录冲突。只有已知child hash时使用 `(epoch, blockHash, txHash)`兼容键；child未知时使用 `(epoch, parentHash, feedSequence, payloadDigest, txHash)`。

门控规则：

1. 只接受当前 canonical parent 和当前 epoch 的候选；parentHash 未核验时保留数据但不触发评估。child hash未知不阻止影子评估，但必须有feed sequence与完整payload digest。
2. child hash已知时幂等键为 `(epoch, blockHash, txHash)`；未知时为 `(epoch, parentHash, feedSequence, payloadDigest, txHash)`。重复feed与重连重放不重复评估。
3. epoch变化或parent/payload/hash冲突时，撤销对应provisional候选与预测缓存；旧epoch结果只作审计，不传播到新epoch。
4. block-final核验必须匹配已提交候选的feed sequence。已知child hash需匹配；未知child hash由canonical block hash后验校正，并校验parent与payload digest。冲突撤销该序列预测；正常final只关闭当前sequence、更新canonical parent，不关闭后续feed序列。
5. 输入资格 gate 要求完整解码、账户/状态 read-set 命中、prefix 顺序可验证及所需 ArbOS/L1 上下文齐备。失败时仍发出审计记录（原因+缺项），不将它计作模拟覆盖或准确率。
6. 此通道只能调用共享评估入口并返回评估结果，不包含调用发送路径的接口；接口层没有“已放行”或交易动作状态。

参考模型 `tools/feed_shadow_validation/trigger.py` 只维护内存 epoch、parentHash、seen key、provisional/final校正与orphan状态，供离线测试child hash未知早触发、错误parent、重复、重组、canonical冲突和后续sequence继续触发。它不连接现有engine，不调用发送路径，也不做部署或RPC。

## 反造假约束

评估器只输出从逐行记录计算出的命中、coverage、计时统计和判据状态；空分母与小分母显式退化。所有状态比较是字段精确相等，不以日志事件数量替代状态一致。利润不在本接口范围内。每条计时必须可追溯到同一 monotonic domain；不能折算的值写 `null` 与原因。
