# BSC Block-Level Arbitrage Census Report

- Generated At (UTC): 2026-10-03T06:39:48.733570+00:00
- RPC Endpoint: `https://bsc-rpc.publicnode.com`
- Total Requests: 4011
- Failed Requests: 4
- Truncated Quota: False
- Total Blocks Analyzed: 1996
- Total Transactions: 176902
- Total Qualified Arbitrage Detected: 408 (PRICED: 251, UNPRICED: 157)

## 1. Arbitrage Filtering & Candidate Exclusion Breakdown

| Category | Tx Count | Share of Evaluated (%) | Description |
| :--- | :--- | :--- | :--- |
| **Qualified ARB** | 408 | 2.54% | All conditions met (closed-loop gain, no user outflow, value=0) |
| ├─ PRICED_ARB | 251 | 1.56% | Gross profit > 0 and 0 unpriced profit tokens |
| └─ UNPRICED_ARB | 157 | 0.98% | Profit tokens contain unpriced tokens (excluded from profit stats) |
| **EXCLUDED_VALUE_BEARING** | 4728 | 29.46% | Native BNB transferred (`tx.value > 0`) |
| **EXCLUDED_USER_OUTFLOW** | 6560 | 40.88% | `tx.from` experienced net token outflow (user trade) |
| **EXCLUDED_NOT_CLOSED_LOOP** | 4351 | 27.11% | Candidate entity lacks closed-loop token (both in & out with gain) |
| **Total Evaluated** | 16047 | 100.0% | Status=1 and Swap logs ≥ 2 across ≥ 2 distinct pools |

## 2. PRICED_ARB Distributions (USD)

| Metric | p10 | p50 | p90 | max | sum | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Gross Profit | 0.002981 | 0.012148 | 0.077485 | 32.145833 | 51.697315 | OK (n=251) |
| Gas Cost | 0.0 | 0.010065 | 0.019112 | 0.040957 | 2.591414 | OK (n=251) |
| Net Profit | 0.000253 | 0.003236 | 0.062242 | 32.130704 | 49.105901 | OK (n=251) |
| Bribe Ratio | 0.0 | 0.491347 | 0.977945 | 1.06300675709492e+16 | 1.0630067570949338e+16 | OK (n=251) |

- **Negative Net Profit Percentage (PRICED_ARB)**: 4.38%
- **Distinct Tx.From Count**: 230
- **Contract (tx.to) HHI Concentration**: 608.78

## 3. UNPRICED_ARB Overview & Top 20 Profit Tokens

- Count: 157
- Gas Cost USD: p10=0.00927, p50=0.025435, p90=0.224275, max=0.529303, sum=$12.317739

| Unpriced Token Address | Frequency in UNPRICED_ARBs | Share of UNPRICED (%) |
| :--- | :--- | :--- |
| `0xb1939843fb9220719d13076dceefb0aeaef06666` | 46 | 29.3% |
| `0xce24439f2d9c6a2289f741120fe202248b666666` | 24 | 15.29% |
| `0x000ae314e2a2172a039b26378814c252734f556a` | 22 | 14.01% |
| `0xfe60d057e1284255aaf875410d0e6acec0cf5555` | 13 | 8.28% |
| `0x1d80392d12caaaf9e333bb0bb7f021eacf297fe6` | 11 | 7.01% |
| `0x205812cdbed920aff76c6580abd681a46d11efc7` | 6 | 3.82% |
| `0x90269edbf32583a47fa283835b5d35d5d83d7777` | 6 | 3.82% |
| `0xa74d45ec5d25c36f9664a9df69f60a32ed207777` | 5 | 3.18% |
| `0xca750ef65f295bbecd685abf54e82caf297bdb61` | 5 | 3.18% |
| `0xf2ec508422174ee564de98187db9359d318afb6b` | 3 | 1.91% |
| `0x1831257d6fef2b83354a75b19b8aaf8f6514d3da` | 2 | 1.27% |
| `0x4902c5ebc598265ed2212b559b042de8a5eeec3f` | 2 | 1.27% |
| `0x8b194370825e37b33373e74a41009161808c1488` | 2 | 1.27% |
| `0xe18102869d32181aea317a40c5c4ce90ca591913` | 2 | 1.27% |
| `0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82` | 2 | 1.27% |
| `0x9b8e987e6fec8cf1380c4dca7071e2c7853aeea1` | 2 | 1.27% |
| `0x6b3131b25b5230213cd084b0dae07ac0f44b7777` | 1 | 0.64% |
| `0x41df31ff0a7c35eb9b12752f2a5c87c3a9c109f8` | 1 | 0.64% |
| `0xc703da39ae3b9db67c207c7bad8100e1afdc0f9c` | 1 | 0.64% |
| `0x3548da95a9effe481e8604664d75e95821e557f5` | 1 | 0.64% |

## 4. Trigger Relationships & Cross-Block Lookback

| Trigger Category | Tx Count | Share (%) | PRICED_ARB Net Profit Sum (USD) |
| :--- | :--- | :--- | :--- |
| Same-Block Adjacent | 39 | 9.56% | $0.47 |
| Same-Block Non-Adjacent | 92 | 22.55% | $1.21 |
| Cross-Block (Gap = 1) | 138 | 33.82% | $46.46 |
| Cross-Block (Gap = 2–5) | 15 | 3.68% | $0.79 |
| Cross-Block (Gap = 6–20) | 20 | 4.9% | $0.04 |
| Cross-Block (Gap = 21–40) | 12 | 2.94% | $0.03 |
| Cross-Block Not Found (> 40 blocks) | 90 | 22.06% | $0.10 |
| Lookback Truncated (Near Window Edge) | 2 | 0.49% | $0.00 |

## 5. Builder Candidate Grouping (Last Non-System Tx from)

| Builder Candidate (tx.from) | Blocks | Block Share (%) | PRICED Arbs | PRICED Net Profit (USD) | Arb GasPrice / Med (p50) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x1266c6be60392a8ff346e8d5eccd3e69dd9c5f20` | 832 | 41.68% | 126 | $4.06 | 0.70 |
| `0x4848489f0b2bedd788c696e2d79b6b69d7484848` | 831 | 41.63% | 81 | $12.10 | 0.82 |
| `0xe89c42bc188c993273ab34231e12ae60c73042e4` | 15 | 0.75% | 1 | $0.01 | 0.91 |
| `0xcb7d43706074dc1645d1b64e69fb09a9e1c2ae4b` | 2 | 0.1% | 1 | $0.00 | 0.83 |
| `0x19e5c30d7ad4a02a294780f9d01c093a0bedafe8` | 2 | 0.1% | 1 | $-0.00 | 0.86 |
| `0xb5b631ecfe0417e2f035eb34b6a0d2ab65242a1c` | 2 | 0.1% | 1 | $-0.00 | 0.77 |
| `0xd274ab80d371c1ca7e997bb909ec0772c8d2b61b` | 2 | 0.1% | 1 | $0.01 | 0.85 |
| `0x515b72ed8a97f42c568d6a143232775018f133c8` | 2 | 0.1% | 1 | $0.00 | 0.70 |
| `0xf5d263bc7e324a4ee2f4d578eb10901af07158f2` | 2 | 0.1% | 0 | $0.00 | N/A |
| `0xa180fe01b906a1be37be6c534a3300785b20d947` | 2 | 0.1% | 0 | $0.00 | N/A |
| `0x86880a3a61a9caf7b3d39196f4231d7a92888888` | 2 | 0.1% | 0 | $0.00 | 1.00 |
| `0xfe55c427beb742083f1941e77eaf058293f1b438` | 2 | 0.1% | 0 | $0.00 | 0.90 |
| `0xca7ded7e4f4ba8ab3b10009236ae6d1b95094589` | 2 | 0.1% | 0 | $0.00 | N/A |
| `0xa20bd47f06e7237572f5a440f44a4e15b5c99081` | 2 | 0.1% | 0 | $0.00 | 0.51 |
| `0x2e508ea495b8df6990a773f87bc945dd9b4b8b5e` | 2 | 0.1% | 0 | $0.00 | 0.81 |

## 6. Verified Stablecoin Metadata

| Address | Symbol | Decimals | Valid USD | Status / Error |
| :--- | :--- | :--- | :--- | :--- |
| `0x55d398326f99059ff775485246999027b3197955` | USDT | 18 | True | OK |
| `0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d` | USDC | 18 | True | OK |
| `0xe9e7cea3dedca5984780bafc599bd69add087d56` | BUSD | 18 | True | OK |
| `0xc5f0f7b66764f6ec8c8dff7ba683102295e16409` | FDUSD | 18 | True | OK |
| `0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d` | USD1 | 18 | True | OK |

## 7. Per-Window Breakdown

| Window Spec | Block Range | Blocks | Total Arbs | PRICED | UNPRICED | BNB Price ($) | Price Source |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `latest:2000` | 125435981 - 125437980 | 1996 | 408 | 251 | 157 | 767.94 | `pancake_v2_sync_median` |
