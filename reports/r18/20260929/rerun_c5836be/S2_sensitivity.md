# Sensitivity report: /home/u00/r14_artifacts/r18/rerun_c5836be_20260929/clean/S2

- Orders loaded: 21
- Closing-verdict records loaded: 21
- Orders with no matching closing-verdict record (UNMATCHED): 0

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 1 | 2 | 2 | 0 | 1 | 2 | 2 | 5 |
| 30.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 | 5 |
| 60.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 | 5 |
| 100.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 | 5 |
| 250.0 | 1 | 4 | 0 | 0 | 1 | 4 | 0 | 5 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 9 | 9 | 2 | 1 | 8 | 9 | 2 | 20 |
| 30.0 | 9 | 10 | 1 | 1 | 8 | 10 | 1 | 20 |
| 60.0 | 9 | 10 | 1 | 1 | 8 | 10 | 1 | 20 |
| 100.0 | 8 | 10 | 2 | 1 | 7 | 10 | 2 | 20 |
| 250.0 | 8 | 11 | 1 | 1 | 7 | 11 | 1 | 20 |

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
| 12.0 | 9 | 9 | 2 | 1 |
| 30.0 | 9 | 10 | 1 | 1 |
| 60.0 | 9 | 10 | 1 | 1 |
| 100.0 | 8 | 10 | 2 | 1 |
| 250.0 | 8 | 11 | 1 | 1 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 2 | 3 | 1 | 1 |
| 1-2 | 7 | 6 | 1 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 1 | 2 | 2 | 0 |
| UNKNOWN | 8 | 7 | 0 | 1 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 9 | 9 | 2 | 1 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 6 | 3 | 0 | 0 |
| v3-v4 | 3 | 5 | 2 | 0 |
| v4-v4 | 0 | 1 | 0 | 1 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 9 | 9 | 2 | 1 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 2 | 3 | 1 | 1 |
| 1-2 | 7 | 7 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 1 | 3 | 1 | 0 |
| UNKNOWN | 8 | 7 | 0 | 1 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 9 | 10 | 1 | 1 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 6 | 3 | 0 | 0 |
| v3-v4 | 3 | 6 | 1 | 0 |
| v4-v4 | 0 | 1 | 0 | 1 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 9 | 10 | 1 | 1 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 2 | 3 | 1 | 1 |
| 1-2 | 7 | 7 | 0 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 1 | 3 | 1 | 0 |
| UNKNOWN | 8 | 7 | 0 | 1 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 9 | 10 | 1 | 1 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 6 | 3 | 0 | 0 |
| v3-v4 | 3 | 6 | 1 | 0 |
| v4-v4 | 0 | 1 | 0 | 1 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 9 | 10 | 1 | 1 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 2 | 3 | 1 | 1 |
| 1-2 | 6 | 7 | 1 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 1 | 3 | 1 | 0 |
| UNKNOWN | 7 | 7 | 1 | 1 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 8 | 10 | 2 | 1 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 5 | 3 | 1 | 0 |
| v3-v4 | 3 | 6 | 1 | 0 |
| v4-v4 | 0 | 1 | 0 | 1 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 8 | 10 | 2 | 1 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 2 | 4 | 0 | 1 |
| 1-2 | 6 | 7 | 1 | 0 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 1 | 4 | 0 | 0 |
| UNKNOWN | 7 | 7 | 1 | 1 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 8 | 11 | 1 | 1 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 5 | 3 | 1 | 0 |
| v3-v4 | 3 | 7 | 0 | 0 |
| v4-v4 | 0 | 1 | 0 | 1 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 8 | 11 | 1 | 1 |
