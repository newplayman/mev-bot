# Sensitivity report: /home/u00/r14_artifacts/r18/shadow_runs/20260929_S2b

- Orders loaded: 764
- Closing-verdict records loaded: 749
- Orders with no matching closing-verdict record (UNMATCHED): 15

## Headline (ru_degrade_level_at_detection == 0 only -- see 'Degraded' below for the rest)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 364 | 283 | 96 | 6 | 256 | 110 | 60 | 432 |
| 30.0 | 362 | 296 | 85 | 6 | 255 | 116 | 55 | 432 |
| 60.0 | 357 | 306 | 80 | 6 | 251 | 125 | 50 | 432 |
| 100.0 | 346 | 326 | 71 | 6 | 243 | 142 | 41 | 432 |
| 250.0 | 335 | 358 | 50 | 6 | 235 | 162 | 29 | 432 |

**12ms->60ms WIN-direction stable (headline, level 0 only):** True

## Degraded (ru_degrade_level_at_detection > 0 -- kept separate, NEVER pooled into the headline above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## All (headline + degraded pooled -- total visibility only, NOT a GO/NO-GO input)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN |
|---|---|---|---|---|
| 12.0 | 364 | 283 | 96 | 6 |
| 30.0 | 362 | 296 | 85 | 6 |
| 60.0 | 357 | 306 | 80 | 6 |
| 100.0 | 346 | 326 | 71 | 6 |
| 250.0 | 335 | 358 | 50 | 6 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 124 | 126 | 42 | 1 |
| 1-2 | 225 | 146 | 51 | 5 |
| >2 | 15 | 11 | 3 | 0 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 152 | 153 | 55 | 0 |
| UNKNOWN | 212 | 130 | 41 | 6 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 364 | 283 | 96 | 6 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 5 | 4 | 3 | 2 |
| v3-v3 | 359 | 279 | 93 | 4 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 364 | 283 | 96 | 6 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 124 | 132 | 36 | 1 |
| 1-2 | 223 | 153 | 46 | 5 |
| >2 | 15 | 11 | 3 | 0 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 151 | 161 | 48 | 0 |
| UNKNOWN | 211 | 135 | 37 | 6 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 362 | 296 | 85 | 6 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 5 | 4 | 3 | 2 |
| v3-v3 | 357 | 292 | 82 | 4 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 362 | 296 | 85 | 6 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 120 | 134 | 38 | 1 |
| 1-2 | 222 | 160 | 40 | 5 |
| >2 | 15 | 12 | 2 | 0 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 148 | 167 | 45 | 0 |
| UNKNOWN | 209 | 139 | 35 | 6 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 357 | 306 | 80 | 6 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 5 | 4 | 3 | 2 |
| v3-v3 | 352 | 302 | 77 | 4 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 357 | 306 | 80 | 6 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 118 | 142 | 32 | 1 |
| 1-2 | 213 | 172 | 37 | 5 |
| >2 | 15 | 12 | 2 | 0 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 140 | 177 | 43 | 0 |
| UNKNOWN | 206 | 149 | 28 | 6 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 346 | 326 | 71 | 6 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 5 | 7 | 0 | 2 |
| v3-v3 | 341 | 319 | 71 | 4 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 346 | 326 | 71 | 6 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 115 | 151 | 26 | 1 |
| 1-2 | 205 | 195 | 22 | 5 |
| >2 | 15 | 12 | 2 | 0 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 135 | 191 | 34 | 0 |
| UNKNOWN | 200 | 167 | 16 | 6 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 335 | 358 | 50 | 6 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 5 | 7 | 0 | 2 |
| v3-v3 | 330 | 351 | 50 | 4 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 335 | 358 | 50 | 6 |
