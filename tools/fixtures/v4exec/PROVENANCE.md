# Uniswap V4 Execution Verification Test Fixture Provenance (R14-V4EXEC)

This directory contains hermetic offline test fixtures extracted verbatim from production artifacts to ensure deterministic test execution in clean worktrees and CI environments without relying on uncommitted production logs or the live pool registry.

## Source Artifacts and SHA256 Checksums

| File Path | SHA256 Checksum | Description |
| :--- | :--- | :--- |
| `reports/audit8/EXEC_VERIFY_V4_89.json` | `2c813db51d1d5a598dddc055244570bb805122b914e9dad5ffbafd1a2e4a38f7` | Full production execution verification report (89 candidates screened) |
| `reports/audit8/RADAR_FULL_COVERAGE_V4.json` | `a99f77d3336ec3078f2e9a76e80f810c7efa4a6ca34b17f8ac80c1e6643a12ad` | Full radar scanning coverage report (800 sampled episodes) |
| `data/pool_registry.json` | `1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747` | Full DEX pool registry (18,797 pools observed) |

## Extracted Subsets

### 1. Candidates (`EXEC_VERIFY_V4_89.json`)
Contains all 15 candidates flagged with `applicability == "UNSUPPORTED_EXEC_VENUE_V4"` extracted verbatim (all fields and values unchanged):
1. `ep-cp-70886471-167004` (WETH/USDG)
2. `ep-cp-70351642-13837` (WETH/USDG)
3. `ep-cp-70846589-160439` (USDG/0xded8...79cc)
4. `ep-cp-70846404-160393` (USDG/0xded8...79cc)
5. `ep-cp-70816744-157011` (WETH/USDG)
6. `ep-cp-70846797-160486` (USDG/0xded8...79cc)
7. `ep-cp-70846844-160491` (USDG/0xded8...79cc)
8. `ep-cp-70611852-97221` (WETH/USDG)
9. `ep-cp-70846411-160396` (USDG/0xded8...79cc)
10. `ep-cp-70934846-171350` (WETH/USDG)
11. `ep-cp-70934846-171351` (WETH/USDG)
12. `ep-cp-70790007-152406` (WETH/USDG)
13. `ep-cp-70846411-160397` (USDG/0xded8...79cc)
14. `ep-cp-70846453-160405` (USDG/0xded8...79cc)
15. `ep-cp-70846607-160452` (USDG/0xded8...79cc)

### 2. Sampled Episodes (`RADAR_FULL_COVERAGE_V4.json`)
Contains the 15 corresponding episode entries matching the candidate IDs above, extracted verbatim from `sampled_episodes`.

### 3. Pool Registry Entries (`pool_registry.json`)
Contains the 7 pool entries involved across the 15 candidates, extracted verbatim from `data/pool_registry.json`:
- `0x16679e2ac1a798865ecf1c1639e67693ddb1c220` (V3 / fork pool, fee=83)
- `0xb67259525e4e5f1526b3a008848a6fe3c9744321` (V3 / fork pool, fee=10000)
- `0xbe76d5c8c10315cada33332109d15738d6192ed8` (V3 / fork pool, fee=6900)
- `0xc5a01c57b2851202dcf8507a0f2bd08a8025e2c8` (V3 / fork pool, fee=3000)
- `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` (Uniswap V4 Plain pool, fee=100, tickSpacing=1, hooks=0x0; 5 candidates)
- `0x54f7883914619af9105355bf83ed678bcf9f63560218ac61c9963b9503d0ba32` (Uniswap V4 Plain pool, fee=460, tickSpacing=9, hooks=0x0; 2 candidates)
- `0x05c53aa8db4ac905381ba999d92a40a13fc0bc93b5d0a287ca16dc107bd8d11b` (Uniswap V4 Hooks pool, fee=0, tickSpacing=200, hooks=0xe5e702641ea86f4ae6cc3cdaed2b886f976be044; 8 candidates)

### Hook Breakdown
- Pools with Hooks: 8 candidates (using `0x05c5...`)
- Pools Plain (No Hooks): 7 candidates (5 using `0x2410...`, 2 using `0x54f7...`)
- Total Candidates: 15
