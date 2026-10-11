[DONE] C001-LCA RH 新股票代币上线窗口历史扫描交付报告

- 目标与判定：判定上线窗口（72 h）池间价差持续 >1 h 且套平者 ≥3 家的候选代币；实际判定结果：新上线代币 0 个，满足条件的候选代币 0 个（NO_CANDIDATES）。
- 代币清单全量扫描：RH 官方 assets API 获取全量 194 个股票代币，最近 30 天时间窗（2026-09-11 15:18 至 2026-10-11 15:18，对应区块 60,356,505 至 85,935,660）。
- 上线时刻判定（首次 Transfer from=0x0）：通过二分定位全量 194 个代币链上首发 mint 区块；193 个老代币首发均在区块 20,000,000–38,396,096（距今 55.6–77.0 天，>30 天，全归入老代币）；1 个代币（BND，0x2F62...7020）链上未曾 mint（totalSupply=0，NEVER_MINTED）。
- 新代币数：0 个；老代币数：193 个；未首发代币数：1 个。由于最近 30 天内无新上线代币，上线 72 h 观察窗口样本数为 0。
- 绑定校验：实现并验证按代币 topic 过滤的链上自洽校验（factory() == emitter 且 token 对一致 → BOUND_ONCHAIN，否则 UNBOUND）。
- 交付工件：`tools/lc_launch_scan.py`、`tests/test_lc_launch_scan.py`、`out/lca2/tokens.csv`、`out/lca2/pairs.csv`、`out/lca2/arbers.csv`、`out/lca2/manifest.json`。
- 测试验证输出：`python3 -m pytest -q tests/test_lc_launch_scan.py` → `....... 7 passed in 0.01s`。
- UNKNOWN 清单：BND 首发时刻 UNKNOWN（链上 totalSupply 为 0，尚未上线）；由于新代币数为 0，价差/套平者指标均无新代币样本。
- 抽样池 1（V3 PoolCreated）：Block 0x396e327 (60220200), Tx 0xe38b2a350dbccf873a4d83a58b65ae06603209d003119bb007984a094be57267, topics: [0x783cca...118, 0x0...0bd7d3... (token0), 0x0...ad4345... (token1), 0x0...64 (fee 100)], pool 0xb56487070cbb2991f0690168f22238ffb1a88df9。
- 抽样池 1 绑定返回：factory()=0x1f7d7550b1b028f7571e69a784071f0205fd2efa, token0()=0x0bd7d308f8e1639fab988df18a8011f41eacad73, token1()=0xad43453e3c3b0f41a66af925f6710c2045c4c4d7 (BOUND_ONCHAIN)。
- 抽样池 2（V3 PoolCreated）：Block 0x396e547 (60220743), Tx 0xc9384d3409656a59f882be3627d47bd37169c92087afec1d026b3980940b5c98, topics: [0x783cca...118, 0x0...0bb40d... (token0), 0x0...3a7c10... (token1), 0x0...2710 (fee 10000)], pool 0xc585d53996e2c5af6f85fa5866e9a2579f710ee5。
- 抽样池 2 绑定返回：factory()=0xe51960f1b45f1c9fb6d166e6a884f866fc70433b, token0()=0x0bb40d7fbae7f0c69bc5910c601987dce697d85f, token1()=0x3a7c10df1be986609aa9bbc49653c5a9488eae76 (BOUND_ONCHAIN)。
