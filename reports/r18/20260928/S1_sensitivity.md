# Sensitivity report: /home/u00/r14_artifacts/r18/shadow_runs/20260928_S1

- Orders loaded: 890
- Closing-verdict records loaded: 867
- Orders with no matching closing-verdict record (UNMATCHED): 23

## Headline (ru_degrade_level_at_detection == 0 only -- see 'Degraded' below for the rest)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 358 | 71 | 24 | 414 | 344 | 69 | 23 | 823 |
| 30.0 | 354 | 75 | 24 | 414 | 340 | 73 | 23 | 823 |
| 60.0 | 354 | 76 | 23 | 414 | 340 | 74 | 22 | 823 |
| 100.0 | 347 | 85 | 21 | 414 | 333 | 82 | 21 | 823 |
| 250.0 | 330 | 111 | 12 | 414 | 317 | 108 | 11 | 823 |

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
| 12.0 | 358 | 71 | 24 | 414 |
| 30.0 | 354 | 75 | 24 | 414 |
| 60.0 | 354 | 76 | 23 | 414 |
| 100.0 | 347 | 85 | 21 | 414 |
| 250.0 | 330 | 111 | 12 | 414 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 17 | 8 | 1 | 28 |
| 1-2 | 108 | 14 | 7 | 119 |
| >2 | 233 | 49 | 16 | 267 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNKNOWN | 358 | 71 | 24 | 414 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 358 | 71 | 24 | 414 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 2 | 0 | 0 | 46 |
| v2-v4 | 0 | 0 | 0 | 12 |
| v3-v3 | 215 | 52 | 16 | 11 |
| v3-v4 | 134 | 17 | 7 | 331 |
| v4-v4 | 7 | 2 | 1 | 14 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 358 | 71 | 24 | 414 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 17 | 9 | 0 | 28 |
| 1-2 | 108 | 14 | 7 | 119 |
| >2 | 229 | 52 | 17 | 267 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNKNOWN | 354 | 75 | 24 | 414 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 354 | 75 | 24 | 414 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 2 | 0 | 0 | 46 |
| v2-v4 | 0 | 0 | 0 | 12 |
| v3-v3 | 212 | 54 | 17 | 11 |
| v3-v4 | 133 | 18 | 7 | 331 |
| v4-v4 | 7 | 3 | 0 | 14 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 354 | 75 | 24 | 414 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 17 | 9 | 0 | 28 |
| 1-2 | 108 | 14 | 7 | 119 |
| >2 | 229 | 53 | 16 | 267 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNKNOWN | 354 | 76 | 23 | 414 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 354 | 76 | 23 | 414 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 2 | 0 | 0 | 46 |
| v2-v4 | 0 | 0 | 0 | 12 |
| v3-v3 | 212 | 54 | 17 | 11 |
| v3-v4 | 133 | 19 | 6 | 331 |
| v4-v4 | 7 | 3 | 0 | 14 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 354 | 76 | 23 | 414 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 17 | 9 | 0 | 28 |
| 1-2 | 108 | 18 | 3 | 119 |
| >2 | 222 | 58 | 18 | 267 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNKNOWN | 347 | 85 | 21 | 414 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 347 | 85 | 21 | 414 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 2 | 0 | 0 | 46 |
| v2-v4 | 0 | 0 | 0 | 12 |
| v3-v3 | 209 | 61 | 13 | 11 |
| v3-v4 | 129 | 21 | 8 | 331 |
| v4-v4 | 7 | 3 | 0 | 14 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 347 | 85 | 21 | 414 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 16 | 9 | 1 | 28 |
| 1-2 | 105 | 21 | 3 | 119 |
| >2 | 209 | 81 | 8 | 267 |
| UNKNOWN | 0 | 0 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNKNOWN | 330 | 111 | 12 | 414 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| UNVERIFIED | 0 | 0 | 0 | 0 |
| VERIFIED | 330 | 111 | 12 | 414 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| unknown-unknown | 0 | 0 | 0 | 0 |
| v2-v3 | 2 | 0 | 0 | 46 |
| v2-v4 | 0 | 0 | 0 | 12 |
| v3-v3 | 199 | 77 | 7 | 11 |
| v3-v4 | 122 | 31 | 5 | 331 |
| v4-v4 | 7 | 3 | 0 | 14 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 330 | 111 | 12 | 414 |
