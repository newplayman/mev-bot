# R-046 快线可赢性分析工具报告 (REPORT-R046-ANALYSIS-TOOL)

状态：[DONE]
1. 字段盘点：样本35笔tx中block/index/receipt/trace/gasUsed均为35/35(100%)；L1Fee=0/35(0%)；USD价格=0/35(0%，覆盖率0%，保留原生wei/ETH计价)。
2. 对手真实数字：识别出4笔原子套利(n=4，DEGENERATE n<5)；k=0份额：笔数25.0%(1/4)，原生$加权44.19%；同池首位率：75.0%(3/4)；trimmed净利：0.2034 ETH(因无USD价格与真实跨度，trimmed日净记UNKNOWN)。
3. 抽样3笔复核：
   - 0xf9055b8030a9c403a0133432b13144544200497410f919b1582241d4daf97ea5 | 块85023395 | idx 4 | 触发: UNKNOWN_OUT_OF_RANGE | k: >=2_or_UNKNOWN
   - 0x8052896d7240c26a6b283abad3e2a550b4556574b9488d3cc939c016c1ec91ca | 块85023577 | idx 4 | 触发: 0xf9055b8030a9c403a0133432b13144544200497410f919b1582241d4daf97ea5 | k: 182
   - 0xb2ae0bc1a728d8211fbd7603c57e47debe4399a737e6377428310d7acc501bd5 | 块85023577 | idx 5 | 触发: 0x8052896d7240c26a6b283abad3e2a550b4556574b9488d3cc939c016c1ec91ca | k: 0
4. 真实探针到达后运行命令：
   `nice -n 10 python3 tools/r046_winability.py --opponents results/r046-1415-e2e-union-verified2 --probes <path_to_real_probes.jsonl> --out out/r046_analysis/live/`
5. 验证结果：`python3 -m pytest -q tests/test_r046_winability.py` -> `..... 5 passed in 0.02s`。
6. UNKNOWN说明：USD价格覆盖率为0%，trimmed日净与可达日净在无价格输入时保持严格UNKNOWN，杜绝虚构收益；真实探针到达即可由上列命令直接产生实测胜率。
