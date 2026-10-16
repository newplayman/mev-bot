[ESCALATE] T415：T408零税判据拒收，禁止将136零税币接v31d

2026-10-16T08:33:05.696035+00:00。作者ag y2 high PID24742已退，15/15交付SHA根同。但tax_evaluator.py:280直接sample_transfer_rate(test_amt,test_amt)，eth_call transfer返回true即硬认实收=请求量；原请求没有同一次状态模拟的post-balance，136 ZERO_TAX_OBSERVED全部不收，out_bps0也无EXEC_TO_POOL证。真实已知税币同样可返回true，反例不依赖新RPC。

284池/138币库存与825请求原件保留，库存另核；T408 1条TAX只是T406历史沿用，不是本anchor89932677新测；WETH UNKNOWN保持，production均false。代码code_hash实为SHA256须改明确算法；_save_deliverables四处w重复覆盖已登记LIQ-T408-RESULT-OVERWRITE-20261016，不删旧件。

第二次agy2 high将补同一eth_simulateV1串行前后余额、两方向/两档金额、原code与proxy证、ending canonical，header/UNKNOWN不假0。旧825/1072200B携账不清零。根证据ops/c2/liq/t415-tax-false-zero-root-20261016T083305Z；0新RPC/0实盘操作。
