# T382 POSTHOC intake — final record

- AMD root: `/data2/liq-t382-posthoc-luna-r2-20261016T063512Z`.
- CLI: `candidate-source-v10/t382_posthoc_cli_v3.py`; real run v8 RC=0, zero RPC.
- Natural row: frozen v31 `events.jsonl:19`; companion `nodestate-events.jsonl:19`; source-file and row SHA are in `REPORT-T382.md`.
- T378 root manifest is pinned by SHA `aa0415a4c4dc84f420d19234d8c7af812e368273697e2849e6c47a0959e0a2e2` but has no v31 source-file entry. Source manifest binding and canonicality are UNKNOWN.
- Raw calldata, caller/from, state semantics, JSON-RPC request/response, receipt, quote ref and effectiveGasPrice are absent; execution and economicnet stay UNKNOWN.
- Recorded header parent link is BOUND within the frozen records; it does not establish canonicality.
- Natural CLI tamper run: baseline + 8 CLI cases; T373 historical diagnostic run: baseline + 3 CLI cases. Quote and prefix mutations remain untested where the original fields/reference are absent.
- T373 successes remain separately labeled historical diagnostics.
- Shared pacer `claim(task)` import/call evidence: `bootstrap_v2.command.json`, stdout/stderr.
- Full path/size/SHA inventory and AMD mirror are in `T382-MANIFEST-final-v1.json`; detached SHA file accompanies it.
- Socket access defaults to blocked; no RPC was sent. Production admission is `NOT_REQUESTED`.
