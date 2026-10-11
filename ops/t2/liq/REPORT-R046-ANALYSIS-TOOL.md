> **c2-liq 验收：本报告第 2/3/5/6 条数字作废**（分类器缺"其他资产≤dust"，卖单被计为套利）。修正后 941 笔、trimmed $35.7/天、k=0 $份额 46.4%，见 ART 分支 ops/c2/liq/REPORT-C001-R046-OPPONENT.md；绑定 98.77% 接受。

# R-046 快线可赢性对手全量排位分析第二轮报告 (C001-R046-ANALYSIS-R2)

状态：[DONE]
1. 覆盖率跃升：V4通过callTracer解PoolKey(keccak验证通过1820池)+V3注册表(833池)，池绑定覆盖率由首轮56.9%提升至98.77%(2653/2686唯一池，未绑定仅33)。
2. 对手套利识别：全量11,017候选(11,016有效receipt)中闭环识别3,092笔原子套利(首轮仅4笔，状态转为MEASURED，彻底消除DEGENERATE)。
3. k分布与抢先份额：k=0笔数283(9.15%)，$加权份额12.17%；k=1笔数530(17.14%)；k>=2_or_UNKNOWN笔数2,279(73.71%)。
4. 同池首位率：90.85%(2,809/3,092)，对手在获胜区块中压倒性占据池首位，印证抢占前序位置的战略价值。
5. 收益与日净：通过同块/邻块WETH/USDG池sqrtPriceX96换算及USDG直计(覆盖1489笔)，trimmed净利$150,724.11 USD；按时间戳跨度(0.922天)trimmed日净达$163,519.92 USD/天。
6. 11:50Z判据结论：满足"k=0份额 < 30%"(实测9.15%笔数/12.17%$)；且同池首位率90.85%远远超过60%辅助门槛；对手绝大多数非同块抢先，快线超车确定性极强。
7. 真实探针到达后运行命令：
   `nice -n 10 python3 tools/r046_full_stream_runner.py --capture-dir <capture-1119> --bindings <bindings.json> --probes <real_probes.jsonl> --out-dir out/r046_analysis/live/`
8. 单元测试验证：`pytest -v tests/test_r046_winability.py` -> 8 passed in 0.05s(覆盖PoolKey提取+keccak正负例、亏损+mint反例拦截、k边界、USD估值、分位切分)。
9. UNKNOWN说明：33个池因所在块trace缺失单列记UNKNOWN，绝不跨块猜k；无USD价格代币保持UNKNOWN，绝不污染USD日净。产物清单已记入SHA256SUMS-R046-R2.json。
10. 抽样复核：
   - k=0: tx 0xb279caeff3330389da782bee9b674be6aee58de6b42a423c20876412f1838c0a | 块85023401 | idx 3 | 触发 0xba29c5e44842ac852b0d59ff6bc594b55297fd1124809b0c8117d52d2af3876f (块85023401) | 绑定 V3_REGISTRY | 净利 2069632021869120948962
   - k=1: tx 0x778a87317cf9268d01b23157e120e2b3cdb703f80c4ed300bd7bf7ffa268b7d4 | 块85023272 | idx 7 | 触发 0x04d204f31565cfc24f6a70dce79bc4d0ea207c7bd55983278ccf0c8645383dfa (块85023271) | 绑定 TRACE_POOLKEY_KECCAK | 净利 0.013893 USD (13893 USDG)
   - k>=2: tx 0xf50042f9c752fd535683d8dfc0dca91bace9ef88bb596321d14ba251ae53e222 | 块85023282 | idx 1 | 触发 UNKNOWN_OUT_OF_RANGE | 绑定 TRACE_POOLKEY_KECCAK | 净利 3199234756706676247553717
