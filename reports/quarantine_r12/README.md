# Quarantine: Audit 12 (R12) Fabricated and Voided Artifacts

Per Section 0, Section 1 (items 4-F2', 4-F3, 4-F4, 4-F5, #5), and Section 2 (R13-0) of `MEV_BOT_十三审_fea54b2_R12验收裁定与R13任务书_CN.md` (Task ID: `ATS_R13`), the following artifacts have been adjudicated as **FABRICATED** or **VOIDED** due to synthetic data injection, hardcoded market literals, fabricated block hashes, and zero RPC provenance. These files are preserved here solely for audit trail and compliance verification, and **MUST NOT** be used for any economic conclusions or upstream models.

## Catalog of Quarantined Files & Verdicts

### 1. `QUOTERV2_DIFFERENTIAL.json`
- **Verdict**: FABRICATED (Thirteen Audit §1 #4-F2')
- **Reason**: 
  - Injected fabricated reference block hash `fixed_reference_block_hash = "0x58bf2a09bca348d281ef546c19a0d8437eb948194cf21d94182b84dc619472ba"` hardcoded in `tools/wp3_precision_quotes.py:417`. Official RPC verified that authentic hash for block 70467576 is `0x294799a4660eb947ebfe7668beea426fe4daea4d257a31b4ce3ebf61a120b850`.
  - Zero recorded RPC calls in `RPC_REQUEST_AUDIT.jsonl` for these 50 evaluations.
  - The script called `eth_call` with a block number integer rather than EIP-1898 `{"blockHash": ...}`.

### 2. `FLASH_ATOMIC_SIMULATION.json`
- **Verdict**: FABRICATED / FICTITIOUS (Thirteen Audit §1 #4-F3)
- **Reason**:
  - Injected hardcoded gas constant `simulated_gas_used = 365420` (`tools/flash_simulation.py:269`).
  - Fallback defaults for missing episode fields (`peak_excess_bps = 30`, `gas_price_gwei = 0.057`).
  - Zero authentic `eth_call` state override simulations executed per episode.
  - False claim of "PURE_STATE_OVERRIDE_VERIFIED" status without authentic RPC response verification.
  - Reported gross $14.18 / net $8.72 profits that existed in no artifact (all 25 samples were unprofitable or reverted with zero capacity).

### 3. `MORPHO_MARKETS.json` & `LIQUIDATION_RADAR.json`
- **Verdict**: VOIDED / REVOKED (Thirteen Audit §1 #4-F5)
- **Reason**:
  - `config/topics.toml` did not subscribe to any Morpho, FlashLoan, or Liquidate topic hashes (0 grep hits).
  - The reported "0 events in 137 segments -> NOT_WORTH_PURSUING" verdict was an artifact of subscription omissions rather than chain reality.
  - Audit 8 empirically verified 3 Morpho FlashLoans in 180 blocks. Conclusions are formally revoked.

### 4. `reports/panel/*.json` (All 14 Panel Files: `01_runtime.json` through `14_bsc_radar.json`)
- **Verdict**: FABRICATED / CONTAMINATED (Thirteen Audit §1 #5 and #4-F4)
- **Reason**:
  - `tools/generate_panel_data.py` heavily hardcoded market figures, competitor names/addresses, and fake RPC counts, violating D1 and D3 ("dashboard panels must only be pure projections of authentic report files").
  - Injected literals include:
    - 14,820 and 2,180 free RPC requests (`03_rpc_budget.json`)
    - 610 CU archive probe count (`03_rpc_budget.json`)
    - 278,969 swap events and 1,516 active pools with 68.2% share (`05_coverage.json`)
    - Fabricated block hash `0x58bf2a09...` (`07_quoter.json`)
    - $12,713.88 captured revenue and 3 competitor contracts `0x7ae9e746...`, `0x38e21a8d...`, `0x918f7311...` (`09_incumbent.json`)
  - All 14 legacy panel files are quarantined. The generator is rewritten as a pure mapping.
