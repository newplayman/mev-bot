# T106 NC migration controller

Status: **PREPARED_NOT_STARTED**. The Mac campaign remains the sole writer. No production NC PID was signaled, no final snapshot was copied, and no U26D collector was started in this worker turn.

The second-level operator starts only after reviewing the current PID evidence and the controller output. Dry-run is default:

```sh
python3 tools/onchain_research/nevm_migrate_t106_controller.py
```

At the review checkpoint, refresh the runner, launcher and sole current child PID, then run:

```sh
python3 tools/onchain_research/nevm_migrate_t106_controller.py --execute --reviewed-by-t2 --runner <fresh-runner-pid> --launcher <fresh-launcher-pid> --child <fresh-child-pid> --reviewed-other-nevm-data-bytes <second-level-read-only-byte-total-outside-t106-root>
```

The controller pins PID, PPID, macOS start time, state and full command before sending SIGSTOP to the launcher only. It waits for the pinned child to show Z (or aborts and resumes the launcher on ambiguity/timeout), then queues TERM and CONT to the paused launcher. It never signals the child. It waits for launcher and runner exit before reading the source manifest and ledger twice for stable SHA values.

After that boundary, the controller requires a new empty `snapshot_final`, preserves the existing `snapshot_pre_sync`, excludes live manifest/ledger during raw rsync, writes original manifest and ledger byte-for-byte into a new local bundle, rebases a new manifest, and verifies every copied raw file SHA plus completed/pending IDs and the unchanged `requests_used`. It compares the staged NC modules, sanitized public RPC config and mapped campaign plan SHA before launching the remote guard. It has no resume path into a partial final copy; a failed copy remains inspectable and needs second-level review.

The U26D guard checks the original `2026-10-12T06:50:21.650437Z` deadline, request ceiling 300000, 8 GiB final task-data ceiling, 10 GiB reviewed aggregate data ceiling, available memory/disk >=2 GiB, task descendant RSS <=3 GiB, total nevm-research RSS <=6 GiB, and samples resource use every 10 seconds. Because this worker is authorized to inspect only `t106_nc`, the second-level operator must provide a fresh read-only byte total for nevm data outside this task-owned root. The guard adds that fixed baseline to its own task-root usage; sibling directories are not traversed. Concurrent sibling data growth remains outside this worker's visibility and must be included in second-level review. It uses `nice -n 10`, public endpoints and the campaign's existing rates. The finite Mac watcher polls terminal status every 30 seconds, saves the final remote snapshot under a new external return directory, attempts a non-overwriting merge into the original external data directory, and sends only `[DONE]` or `[BLOCKED]` via t2-notify.

Known evidence gap: the accepted ledger has only aggregate `requests_used`; per-request URL/query/status/error/bytes/SHA/time remain UNKNOWN/absent. The controller preserves the original ledger bytes and count; it does not fabricate request rows or reset the count. Prior pre-sync remains incomplete and is not a continuation source.

Sui adapter route for later tasks: keep the Codex session on Mac for orchestration and accounting; run only the chain adapter/query script on U26D, use public GraphQL with aggregate RPS across all Sui tasks <=1, minimal schema and cache, bounded page/response/byte/deadline/request budgets, record URL/query/status/error/bytes/SHA/time, and rsync immutable raw pages back to external storage. Keep each task cache isolated. Do not share a live writer's cache or add schema fields without an observed requirement.
