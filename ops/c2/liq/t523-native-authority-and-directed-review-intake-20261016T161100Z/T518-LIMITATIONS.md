# LIMITATIONS

- Production remains `NOT_READY`. This task made no production readonly run, RPC/feed/SSH/network access, production lock acquisition, ledger write, signing, or send.
- All six absolute production artifact paths referenced by true seq5/seq8 `not_submitted` records were `ENOENT` in this Mac environment. The six copied T510 artifacts are mapped only inside the T518 test process; this mapping is not deployed in production. Missing or hash-mismatched artifacts fail closed through the pinned loader.
- The true ledger's frozen result has proof day 2026-10-15 and coverage through nonce 318 while next nonce is 320. Current-day proof for nonce 320 is absent; the readiness guard rejects it. T515 proof work and `daily_proof` remain untouched.
- A production attempt-history file/path and exact production source SHA were not supplied for this offline task. The existing `verify_attempt_history()` source/hash/count gate remains unchanged; the T518 count-source test uses a clearly synthetic attempt history.
- No complete current-day A review, 6-hour observation, POSTHOC ≥70% evidence, production readonly pass, updated proof320, or new user batch authorization was performed. T512/T514 review material refers to the prior T506 source and is stale for this candidate.
- Historical bridge samples are integrity fixtures, not current send authority. Legacy N+8 source bytes are preserved and only the existing unsigned transform may tighten maxBlock; this task did not authorize sending.
- macOS rejected attempts to impose an RLIMIT ceiling before test discovery. The final `nice 10` run recorded peak RSS 63,537,152 bytes, below 4 GiB.
