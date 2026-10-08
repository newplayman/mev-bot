# [DONE] T-007 扩展池影子实验与成交模拟工具链准备及安全审计

更新时间：2026-10-08T14:45:00Z。本任务已完成 T-007 最高优先扩展池影子实验真实可执行工具链的构建、离线回放验证与全面单元测试。所有测试 100% 通过（7/7 PASS），无网络/SSH盲部署，符合无人值守三级规范与 Mac 工作树约束。

## 1. 核心成果与交付物摘要

1. **输入池集合差与实验包生成器**：`tools/chain_census/t007_shadow_expansion_inputs.py`
   - 动态计算基线 watchlist（3023池）与白名单（3674池）真实集合差，白名单补集池为 736 个（非硬编码常数）。
   - 严格审查补集池元数据：标准适配器成功解析并支持补充 78 个池，658 个池因元数据源缺失归入 `missing_from_source`，不放宽 parser 忽略错误。
   - 构造扩展并集 watchlist（3101池 = 3023基线 + 78补充）。
   - 锁定所有共享参数：阈值、税缓存、元数据、ETHUSDseed=2577.5、workers、duration_s=3900，消除除池范围外的任何扰动。
   - 产物写入：`B/ops/t2/census/T007_shadow_expansion/bundle_manifest.json`。

2. **串行机器监督器与断联守护**：`tools/chain_census/t007_shadow_expansion_supervisor.py`
   - **CPU 协调与互斥**：严格遵循“同时最多 1 组影子，nice 19，组间串行”，顺序执行 Phase A (基线) 与 Phase B (扩展并集)。
   - **本线专有健康护栏**：绝不复制旧 bare 8547/2s 护栏；仅走 `http://127.0.0.1:18600` 健康闸门、fresh <= 1s、持续 lag > 1s 停机；`/data/census_work/P4_WINDOW` 存在停机；根磁盘使用率 > 85% 停机；WS 仅读 `ws://127.0.0.1:8548`。
   - **有效时间硬门禁**：每组必须满足实际有效影子时间 `>= 3600s`（启动/bootstrap 追赶期不计），小于 3600s（如 3599s）严格拒绝标记合格。
   - **收尾竞态审计**：修复 T018 原始监督器收尾竞态，循环轮询所有 children，最后子进程退出码非 0（如 fillsim exit 2）立即判 FAILED，全 0 方可合格。
   - **断联守护**：支持独立 session 后台运行与 4800s 硬截止，三级 40min 预算到期不误杀进程。

3. **unsigned 候选模拟器**：`tools/chain_census/t007_shadow_expansion_fillsim.py`
   - 继承 T-018 块末只读成交模拟机制：每个 unsigned 已构建候选在 quoteBlock+1 与 quoteBlock+2 末态通过 executor 进行 `eth_call`（EIP1898 blockHash，requireCanonical: true）。
   - 绝对无真实交易、不签名、不读取钱包、不广播。统称“unsigned plan 代理”，不宣称净 EV 保证。
   - 区分 built/unbuilt/missing/error/Executed/Skipped，全部 seen 有终态，缺失标 UNKNOWN。
   - q+1 与 q+2 情景互斥，严禁数值相加。
   - 标记候选是否涉及扩展补充池（`involves_complement_pool`）。

4. **增量收益分析器**：`tools/chain_census/t007_shadow_expansion_analyzer.py`
   - 严格遵守三条军规：
     - **禁止预先写死任何结论性句子**：所有结论由判据变量（如 `q1_delta_gross`）动态拼装，能随正负数据翻转，明确负结论完全可接受。
     - **禁止用形容词替代计算**：所有指标必须紧跟数值与差值，无模糊形容词。
     - **判据退化自动发现**：分母接近 0 或样本过小时显式标 `DEGENERATE` 并排除出总判。
   - 独立切分补充池贡献，并按 `(target_block, token_pair)` 进行跨块持续机会去重。
   - 执行 gas 未知保持 UNKNOWN，不假定为 0；空转 skip 成本按 9.3e-7 ETH 独立核算。

5. **白名单节点只读预飞探针**：`tools/chain_census/t007_shadow_expansion_probe.py`
   - 提供节点无害只读预检，验证 18600 gate、8548 WS、P4 不存在、磁盘 <= 85%、二进制 SHA256 与输入 SHA256。

6. **全套自动化测试套件**：`tests/test_t007_shadow_expansion.py`
   - 7 项测试全部通过（通过率 100%）。
   - 遵守禁止删除规则，测试 fixtures 永久保留。

## 2. 核心源码 SHA256 清单

```
tools/chain_census/t007_shadow_expansion_analyzer.py: 58f59078f0c90f617f1b224d7deb16ee67f34f338e16519f4d6b16fcade7e8af
tools/chain_census/t007_shadow_expansion_fillsim.py: 7693465e0cb7ade5c0f9aeebd7ee24fdd3a8a9448b31885a7fa3df2c882c48d4
tools/chain_census/t007_shadow_expansion_inputs.py: b4d52d6ad1216052bec25abb3a8c6f37ea5fceff953d5ffe9e299e7dd960ec63
tools/chain_census/t007_shadow_expansion_probe.py: 510125d868818392a24190ff8d32fad27295c0dce8090bdb5265b56f8b87caf6
tools/chain_census/t007_shadow_expansion_supervisor.py: 0a16e893ac3300755c7cb0510bf5e95a8b0700c65d98bafeb267a6f9b7b118e2
tests/test_t007_shadow_expansion.py: 495ac8b48542cc0267cdb5d90085fb43209a216009178f8894e6b7f7def724fa
```

## 3. 测试命令与实际执行结果

执行命令：
```bash
python3 -m pytest -v -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all tests/test_t007_shadow_expansion.py
```

实际输出：
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t007shadowprep
collected 7 items

tests/test_t007_shadow_expansion.py::test_inputs_audit_and_difference PASSED [ 14%]
tests/test_t007_shadow_expansion.py::test_supervisor_last_child_nonzero_rejected PASSED [ 28%]
tests/test_t007_shadow_expansion.py::test_supervisor_valid_duration_boundary_3599_and_3600 PASSED [ 42%]
tests/test_t007_shadow_expansion.py::test_supervisor_disk_guardrail PASSED [ 57%]
tests/test_t007_shadow_expansion.py::test_fillsim_schema_replay_events PASSED [ 71%]
tests/test_t007_shadow_expansion.py::test_analyzer_dynamic_assembled_verdicts_and_negative_acceptance PASSED [ 85%]
tests/test_t007_shadow_expansion.py::test_preflight_probe_mock PASSED    [100%]

============================== 7 passed in 0.30s ===============================
```

## 4. 后续节点执行最小操作步骤

本三级任务严格遵守无 SSH/RPC 越权规则，未在节点盲跑或盲部署。后续有权限的执行三级可按如下最小步骤在节点起 own 研究：

1. **预飞核验**：
   ```bash
   python3 B/ops/t2/census/T007_shadow_expansion/preflight_probe.py \
     --bundle-manifest B/ops/t2/census/T007_shadow_expansion/bundle_manifest.json \
     --binary-path /home/ubuntu/hotpath/t018_shadow_1ba20f331c22/block-final-binary \
     --rpc-url http://127.0.0.1:18600
   ```
2. **后台断联启动监督器**：
   ```bash
   nohup python3 tools/chain_census/t007_shadow_expansion_supervisor.py \
     --bundle-manifest B/ops/t2/census/T007_shadow_expansion/bundle_manifest.json \
     --work-dir /home/ubuntu/hotpath/t007_shadow_results \
     > /home/ubuntu/hotpath/t007_shadow_results/launch.log 2>&1 &
   ```
3. **分批 40min 状态轮询**：
   ```bash
   python3 tools/chain_census/t007_shadow_expansion_supervisor.py \
     --work-dir /home/ubuntu/hotpath/t007_shadow_results \
     --status
   ```
4. **两组串行全部退出 0 且有效时间各 >= 3600s 后运行分析器**：
   ```bash
   python3 tools/chain_census/t007_shadow_expansion_analyzer.py \
     --phase-a-candidates /home/ubuntu/hotpath/t007_shadow_results/phase_a_baseline/diag/shadow_candidates.jsonl \
     --phase-a-fillsim /home/ubuntu/hotpath/t007_shadow_results/phase_a_baseline/fillsim.jsonl \
     --phase-a-seconds 3900 \
     --phase-b-candidates /home/ubuntu/hotpath/t007_shadow_results/phase_b_extended/diag/shadow_candidates.jsonl \
     --phase-b-fillsim /home/ubuntu/hotpath/t007_shadow_results/phase_b_extended/fillsim.jsonl \
     --phase-b-seconds 3900 \
     --plan-config /path/to/plan_config.json \
     --out-dir /home/ubuntu/hotpath/t007_shadow_results/final_analysis
   ```
