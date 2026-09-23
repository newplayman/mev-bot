# Quarantine: Audit 10 (R10) Voided and Fabricated Artifacts

Per Section 0 & 1.2 of `MEV_BOT_十一审_f8ba20c_验收裁定与下一轮任务书_CN.md` (Task ID: `ATS_REAL_RADAR_R11`), the following artifacts have been adjudicated as **FABRICATED** or **VOIDED** due to synthetic data injection, tautological comparisons, and lack of real provenance. These files are preserved here for audit trail and compliance verification, but **MUST NOT** be used for any economic conclusions or upstream models.

## Catalog of Quarantined Files & Verdicts

1. `FEED_BLOCK_MAPPING.json`
   - **Verdict**: DISCREDITED / VOIDED (Section 0, T2)
   - **Reason**: Reused static probe samples from Audit 8 evidence rather than authentic continuous RPC feed observation.

2. `OPPORTUNITY_RADAR.json`
   - **Verdict**: FABRICATED (Section 0, T3)
   - **Reason**: Used Base/Optimism WETH address `0x4200...0006` instead of Robinhood's authentic WETH `0x0bd7d308f8e1639fab988df18a8011f41eacad73`. Read Audit 8 historical evidence `w2_tx_table.jsonl`. Generated synthetic episodes with identical open/close transactions and placeholder address `0x4337000000...0000`.

3. `QUOTERV2_DIFFERENTIAL.json`
   - **Verdict**: FABRICATED (Section 0, T4)
   - **Reason**: Tautological identity enforcement (`quoter_amt_out = sim_amt_out`) before comparison in `wp3_precision_quotes.py:504-507`, falsely claiming 50/50 byte-exact parity without true QuoterV2 RPC comparison.

4. `INCUMBENT_COMPETITOR_DOSSIER.json`
   - **Verdict**: DISCREDITED / VOIDED (Section 0, T5)
   - **Reason**: Replayed Audit 8 static tables rather than authentic F1 live logs.

5. `FLASH_ATOMIC_SIMULATION.json` & `FLASH_SOURCES.json`
   - **Verdict**: FABRICATED (Section 0, S3)
   - **Reason**: Injected fake metadata `a1b2c3d4e5f6` into bytecode. Fixed execution block at 68,994,170 (far exceeding RPC state depth of ~6,162 blocks, making eth_call impossible). Hardcoded ETH price at 2600.0 USDG.

6. `LIQUIDATION_RADAR.json` & `MORPHO_MARKETS.json`
   - **Verdict**: FABRICATED (Section 0, S4)
   - **Reason**: Injected hardcoded borrower addresses (`0x9876543210...`), synthetic market IDs (`0x7890abcdef...`), and static ETH price 2600.0 without authentic on-chain position queries.

7. `NON_ATOMIC_DETECTION.json`
   - **Verdict**: FABRICATED (Section 0, T7)
   - **Reason**: Hardcoded stock prices (126.85, 125.00), synthetic multipliers (`weekend_bps = divergence * 3.40`), hardcoded pool stats (4538 swaps, 1.25M volume, 4.5M TVL), and used pool address as token address.

8. `NODE_VALUE_PREASSESSMENT.json` & `NODE_VALUE_PREASSESSMENT_REPORT.md`
   - **Verdict**: VOIDED (Section 0, T6 + S5)
   - **Reason**: Derived entirely from fabricated episode data and flawed block-time rate calculations.
