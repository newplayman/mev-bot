# T365 POSTHOC 真实执行器前缀验证器交付报告

- **任务与执行模型**: T365 (agy2 gemini-3.8-flash, PID 58061, 单模型独立执行)
- **交付目录**: ROOT=`evidence-20261016T051623Z`, AMD=`/data2/liq-t365-20261016T051623Z`
- **测试与验证状态**: 单元测试 10/10 通过 (exit code 0); 交付脚本扫描命中禁止删除调用数=0

## 1. CLI Help 与使用样例
```bash
# 离线评估回放（默认 cache-only，安全无写）
python3 scripts/liq_posthoc_prefix_simulator.py --input raw/frozen_four_would_send.json --out out/replayed.jsonl
# 流式评估 events.jsonl（Mac内存<300MB）
python3 scripts/liq_posthoc_prefix_simulator.py --input /data2/liq-g2-stagec-stopped-20261016T011709Z/raw/events.jsonl --out out/streamed.jsonl
```

## 2. Schema 字段映射 (以真实旧日志解析得字段，无臆造字段)
- `recordSHA`: sha256(event raw JSON 规范化字节)
- `block`: event["block"] 或 event["feed_seq"] (int: 89679511, 89679518, 89679519, 89679522)
- `idx`: trigger_index (post-trigger prefix 索引)
- `prefixlen`: len(prefix_calls) (前缀交易笔数: 1..14)
- `callSHA`: event["would_send"]["calldata_sha256"] (38dcc0c3..., c7e34f27..., 49a54eb9..., 0c8841d6...)
- `from`: EXPECTED_OWNER (0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a)
- `runtimeSHA`: 0xfa63... 部署代码 (adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4)
- `localgross`: event["would_send"]["gross_profit_wei"] (3285612578590, 3117953376295, 3090919842159, 4416870771054)
- `sim_status`: eth_simulateV1 返回 status ("0x0"->REVERT, "0x1"->SUCCESS)
- `revert`: call_results[-1]["error"]["message"] (如 "execution reverted", "execution reverted: MIN_OUT")
- `simulatedgross`: 成功事件 exact_profit; 回滚时为 null/UNKNOWN (不填0)
- `execgas`: call_results[-1]["gasUsed"] (300212..302532); `L1gas`: 未独立测得标 null/UNKNOWN
- `fee_source`: "ACTUAL_SIMULATED_REVERT_GAS"; `netwei`: 回滚且无成功L1费标 null/UNKNOWN
- `quoteerror`: 回滚时标 null/UNKNOWN (不填100%); `UNKNOWN原因`: 显式拼装原因字串

## 3. 旧 4 Would 负对照回放实测数据
- 回放记录总数: 8 行 (4 块 × 2 前缀: post-trigger 与 full-block)
- 模拟结果分布: REVERT=8/8 (100%), SUCCESS=0/8 (0%)
- 真实毛利与误差状态: simulatedgross 均为 UNKNOWN (0 笔成单，拒绝以 0 计入)
- 报价准确度样本资格: eligible_n=0 (阈值≥5)，判定状态: **DEGENERATE** (排除出总判)

## 4. 原始 RPC 抽核记录 (≥3 条 independent audit)
1. `id=506`: eth_simulateV1 (89679511 prefix 4), req_sha=`0485574bebd8608fa4b6649260d5b8e9fa9271c82ac4914389c833d2ed3f7bcc`, resp_sha=`db9978d7025c792aded9258094040d9819a8a665bb2401f395c5317b46331542`, status=`0x0`, gasUsed=`302531`
2. `id=510`: eth_simulateV1 (89679518 prefix 1), req_sha=`58b073ce289b044ad1999a890448fda8764a4898237a2e09f4123be6450d1264`, resp_sha=`e66a90f194b04cc3aebe06433f743f6f59da1df023bcf3be13d8ceb3a3970d4a`, status=`0x0`, gasUsed=`302507`
3. `id=518`: eth_simulateV1 (89679522 prefix 1), req_sha=`3d997052d08fb3a6306c84b55986964cd674fee8937b8882d1a169f08fb4b47b`, resp_sha=`ea9d1cf3ac7cad55bc0c73af6b538b2aba843e1d2da1368069c3c51796ee7366`, status=`0x0`, gasUsed=`300212`, revert_msg=`MIN_OUT`
- 抽核结果: 3/3 原始 req/resp 哈希、字节大小、状态码与执行 gas 逐字节匹配无差值。

## 5. 判据组装结论与资金门禁裁决
- **判据组装结论**: eligible_n=0 < MIN_ACCURACY_N(5)，触发退化判定 DEGENERATE；结论为负是预期结果。
- **资金门禁裁决**: **BLOCKED**。因合格正向样本数不足且全部历史旧 would 均回滚，严禁放行资金。
