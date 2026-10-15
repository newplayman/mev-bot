# T219 公共核验限频伪差异（方案草案，不能apply/运行）

现阶段只交接口和安全语义；下面helper尚未实现，不能混进冻结包。

```diff
- for block, expected_hash in hashes.items():
-     header = gate.rpc_call("eth_getBlockByNumber", [hex(block), False], ...)
-     require_equal(header.hash, expected_hash)
+ # existing research observations remain separate and never imply canonical proof
+ proof = public_verifier.try_fresh_anchor(
+     rolling_total_cap=200, canonical_cap=180, other_cap=20,
+     min_gap_s=20, shared_host_gate=unchanged, shared_pause=unchanged)
+ # exhausted / failed / stale / malformed => UNKNOWN, never sleep mainloop for next quota
+ canonical_evidence = verify_only_explicit_parent_window(proof, logs_by_block)
+ publish_observed_cursor_and_explicit_canonical_evidence_separately()
```

发送侧额外必要的伪差异（当前未授权实现/未兼容核验，不能漏）：

```diff
+ require(canonical_evidence.status == VERIFIED)
+ require(signal.block in canonical_evidence.verified_window)
+ require(signal.block_hash == canonical_evidence.hash_for(signal.block))
  # then ALL existing 3/6/30, current-state ancestry, identity/fee/STOP gates unchanged
```

不得将未核块写为真，不得用抽核点替换连续游标，不得把单个parentHash当所有历史的证明；新增付费重读必须计价。推荐scope只在一级选定后定稿，不以本伪差异声称修复或预飞通过。
