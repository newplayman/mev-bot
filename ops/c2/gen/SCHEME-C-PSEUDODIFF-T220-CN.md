# 方案C伪差异（非执行草案）

```diff
# observer: keep format/range/order/conflict checks and cache filling
 for block, expected_hash in hashes.items():
-    header = gate.rpc_call("eth_getBlockByNumber", [hex(block), False], ...)
-    require(header.hash == expected_hash)
+    poll_head(min_interval_s=4.0)
+    write_heartbeat()
+    if stop_requested: raise PAID_LOG_PREFETCH_STOP_REQUESTED
# cached evidence still has raw blockHash and actual paid source; canonical=UNVERIFIED
# no early return, no fake canonical flag
```

```diff
# sender common dry/send path, source slots to verify during implementation
+ candidate = require_complete_bound_candidate(opportunity)  # mandatory; no skip if missing
  health_header = existing_health_header_read()
+ candidate_header = reuse_only_if_B_equals_H_and_independent_and_fresh(health_header)
+ if candidate_header is None:
+     candidate_header = one_pinned_independent_public_header(candidate.B)
+ require_header_number_hash_parent_source(candidate_header, candidate)
# final existing MC3@latest, pinned runtime codehash unchanged
  specs = original_5_specs
+ if B != H: specs += [getBlockHash(B)]
+ specs += [getBlockHash(B-1)]
- require_decoded_count(5)
+ require_decoded_count(6 if B == H else 7) # canonical ABI/success/word width unchanged
+ require(headerB.hash == observer_hashB == same_MC3_blockhashB)
+ require(headerB.parentHash == same_MC3_blockhashB_minus_1)
+ require(0 < N-B <= 3)
  keep_all_original_H_C_age_mono_fee_identity_STOP_deadline_gates()
```

helper/schema/layout尚未实现；该草案不可apply或视作测试通过。证据缺失不走旧路径，零本金/合约不变量/原签前STOP/日月帽不放宽。未经t2本人原话不派发送码、不实施。
