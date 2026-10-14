[DONE] G1② Top20 API事件/收据重建部分接受；工程发送资格尚未证明。

原始交付：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-gates-next-20261014T113216Z-d9a352/g1-api-top20-pairs。一级11:14Z要求的Morpho API Top20已按统一USDC raw数量重建；该排序成立于资产/精度相同，$1=1USDC仅价值口径假设。

root实际验收：{"http_count": 7, "http_429": 0, "minimum_start_gap_s": 1.7222239971160889, "raw_hashes_pass": true, "wave_unique": 462, "top20_event_match": true, "receipt_block_tx_index_log_join": 20, "top20_repaid_usdc_sum": "1157848.134610", "actual_priority_fee_range_gwei": [0.021145881, 20.7699809], "causal_quote": 0, "eligibility": "UNKNOWN", "root_verdict": "PARTIAL", "usdc_dollar_parity_assumption": true, "winner_gross_valuation_not_realized_cash": true}

口径：只接受事件排序、去重、原始响应SHA，以及20条赢家收据的block/txIndex/logIndex与有效费减base费计算；赢家bonus属估值，不能写成实得净现金，更不能当我方利润。原表的false eligibility表示未证明，不是策略证伪。19条本地HF_{N-1}为引用研究产物，不等于本轮API提供完整历史仓位；oracle更新块/txIndex仍无本轮独立raw证据，统一UNKNOWN。arrival flashblock为模型估算，不是实际flashblock落位。

不接受原报告“oracle causal 20/20”的全证明：同表category B与oracle_delta_k N-k>=1/oracle_same_block=false并存，未有实际更新交易定位；不据此满足G1资格。因果历史报价0/20，我方可发送/净利20/20 UNKNOWN。研究表保留，后续只补能够改变闸门的历史免费证据，不烧付费CU重跑全状态。

以下表为原始交付展示，以上root口径覆盖其资格/落位/利润措辞：

# Top-20 Largest Liquidations in 10/08 Wave (Morpho API Reconstructed)

- **Window Range**: Block 52341544 (2026-10-08T15:13:55+00:00) to Block 52341843 (2026-10-08T15:23:53+00:00)
- **Total Wave Liquidations in API**: 462 (Ranked by Repaid USDC, 1 USDC = $1.00 USD)
- **Top-20 Total Repaid USD**: $1,157,848.13
- **Top-20 Winner Net Profit USD**: $90,799.83
- **Our Net Profit**: UNKNOWN (Honest fail-closed: missing causal historical quotes)

| Rank | Block | TxIndex | LogIndex | Repaid (USDC) | Collateral | Borrower | Winner | Winner Priority Fee | Winner Gas Cost | HF_{N-1} | Oracle Trigger | Placement Delta | Status Reason |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | 52341833 | 61 | 74 | $329,620.01 | WETH | `0xb62a...2881` | `0x4c0f...19f4` | 0.241496419 gwei | $0.80 | 1.0044 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 2 | 52341758 | 343 | 9 | $137,005.01 | WETH | `0xb6b4...5dd4` | `0x4c0f...19f4` | 0.110878216 gwei | $0.37 | 1.0029 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 3 | 52341575 | 45 | 109 | $110,450.66 | cbXRP | `0xad33...0f89` | `0xc921...bf04` | 0.021145881 gwei | $0.21 | 1.0043 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 4 | 52341815 | 165 | 15 | $78,166.51 | cbXRP | `0xb2d0...95b0` | `0x4c0f...19f4` | 0.086247681 gwei | $0.92 | 1.0044 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 5 | 52341758 | 343 | 11 | $58,242.06 | WETH | `0xee35...f30c` | `0x4c0f...19f4` | 0.110878216 gwei | $0.37 | 1.0025 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 6 | 52341833 | 61 | 76 | $57,834.87 | WETH | `0x9bdb...abc6` | `0x4c0f...19f4` | 0.241496419 gwei | $0.80 | 1.0015 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 7 | 52341830 | 298 | 67 | $41,301.72 | cbXRP | `0x8338...4f47` | `0x2ea8...907f` | 0.236928187 gwei | $3.62 | 1.0036 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 8 | 52341830 | 298 | 85 | $40,010.35 | cbXRP | `0xc4d4...e3ef` | `0x2ea8...907f` | 0.236928187 gwei | $3.62 | 1.0025 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 9 | 52341815 | 165 | 17 | $29,998.48 | cbXRP | `0x0bea...8365` | `0x4c0f...19f4` | 0.086247681 gwei | $0.92 | 1.0032 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 10 | 52341758 | 343 | 13 | $28,833.10 | WETH | `0xb2d0...95b0` | `0x4c0f...19f4` | 0.110878216 gwei | $0.37 | 1.0002 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 11 | 52341815 | 165 | 19 | $28,279.94 | cbXRP | `0x8f97...c19c` | `0x4c0f...19f4` | 0.086247681 gwei | $0.92 | 1.0026 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 12 | 52341833 | 61 | 78 | $27,687.54 | WETH | `0x723f...06bf` | `0x4c0f...19f4` | 0.241496419 gwei | $0.80 | 1.0015 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 13 | 52341835 | 221 | 70 | $27,039.72 | SOL | `0xee35...f30c` | `0x6109...f9f7` | 0.241496419 gwei | $1.78 | 1.0109 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 14 | 52341575 | 46 | 127 | $26,975.82 | cbXRP | `0xa02c...4cd7` | `0x97c4...8c24` | 1.0 gwei | $9.35 | 1.0005 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 15 | 52341710 | 966 | 487 | $26,372.30 | cbXRP | `0xa5db...be16` | `0xbd0d...0005` | 0.100000001 gwei | $0.52 | 1.0043 | BLOCK_N_ORACLE_UPDATE | 2 | PARTIAL_RECONSTRUCTED |
| 16 | 52341815 | 165 | 21 | $24,374.27 | cbXRP | `0x9e47...2342` | `0x4c0f...19f4` | 0.086247681 gwei | $0.92 | 1.0014 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 17 | 52341758 | 343 | 15 | $21,899.03 | WETH | `0x2493...ef9f` | `0x4c0f...19f4` | 0.110878216 gwei | $0.37 | 1.0041 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 18 | 52341815 | 165 | 23 | $21,887.13 | cbXRP | `0xda89...0789` | `0x4c0f...19f4` | 0.086247681 gwei | $0.92 | 1.0055 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 19 | 52341830 | 298 | 103 | $21,431.82 | cbXRP | `0xc6d3...8524` | `0x2ea8...907f` | 0.236928187 gwei | $3.62 | 1.0051 | BLOCK_N_ORACLE_UPDATE | -1 | PARTIAL_RECONSTRUCTED |
| 20 | 52341841 | 1561 | 1189 | $20,437.79 | cbETH | `0x2124...96d7` | `0xaa9e...7443` | 20.7699809 gwei | $19.46 | UNKNOWN | UNKNOWN | -2 | PARTIAL_RECONSTRUCTED |
