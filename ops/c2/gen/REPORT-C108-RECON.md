# C108 影子覆盖率对账（体检整改令①；c2-gen 2026-10-12；执行器 agy flash-medium 一轮，c2 独立复核）
1. 全量扫描：块 85976701（10/11 16:35:00Z）→ 链头，69 段无缺口；wsNET 市场（Morpho 0x9d53d5e3…，market 0xaa586d26…）Liquidate 事件 = **0**。
2. c2 独立复核：同一查询对已知清算块 85816199 附近返回 1 条（查询有效）；85976701→86670771 按 20k 块分段重扫 = 0。
3. 影子计数 actual_liquidations_count = 0，一致。影子判"实际清算"用完整区间 getLogs（shadow_monitor.py:604 sync_range，:608–618 过滤 LIQUIDATE_TOPIC），**不会漏清算**。
4. 覆盖率：影子逐块处理 91,708 / 688,745 块 = 13.3%；跳过 597,037 块（守护暂停后跳块 + 单次迭代约 0.78 s 跟不上 RH 约 10 块/s）。漏的是**逐块 HF 预测**，不是清算事件。
5. 暂停来源：负载守护 1766788 的新鲜度闸门（家庭节点 syncing 556 次）+ nice-mismatch 39 次（详见 REPORT-AMD-PID-CENSUS.md）。
6. 补扫：c108_gap_backfill.py --once 扫 89,456 个跳过区间，清算 0；区间末块候选借款人最低 HF 1.0100–1.0389（未 <1）。4,195 次本机 RPC。
7. 修复：补扫器 --loop（每 300 s，增量自 86667263）已在 AMD 常驻 **PID 3901062**（nice 10，cwd gen/c108_recon，只读本机节点），日志 loop.log、结果 backfill.jsonl；影子 1863021 未动。
8. 结论：**"0 清算"可信；"0 预测"可信度有界**——跳过块上靠补扫器区间末块 HF 兜底（最低 1.01），区间内短暂 <1 又回升的跨越仍可能漏看（已知限制，同 10/12 06:30Z 记录）。
证据：DATA/gen/c2/c108-recon/out/（RECON_CN.md、scan_ranges.json、gaps.json、backfill.jsonl、c108_gap_backfill.py）
