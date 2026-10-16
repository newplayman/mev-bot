# T382 POSTHOC intake

- AMD root: `/data2/liq-t382-posthoc-luna-r2-20261016T063512Z`.
- Final entry: `candidate-source-v10/t382_posthoc_cli_v3.py`.
- The entry calls the strict T378 binder for the recorded natural row and keeps T373 history in a separate diagnostic section.
- Natural source: frozen v31 `events.jsonl:19`; companion: `nodestate-events.jsonl:19`; parent-height comparison: line 18.
- External anchor supplied: T378 manifest pinned by SHA `aa0415a4c4dc84f420d19234d8c7af812e368273697e2849e6c47a0959e0a2e2`.
- T378 has no v31 source-file entry, so natural source-manifest binding and canonicality stay `UNKNOWN`.
- Run record: `run_t382_cli_amd_v7.command.json`; stdout/stderr and actual RC are adjacent.
- Natural CLI tamper cases: `run_t382_cli_tamper_amd_v8.stdout` (8 mutations plus fixture baseline).
- Historical T373 CLI checks: `run_t373_historical_cli_tampers_amd_v2.stdout` (ID, call index, calldata mutations plus baseline).
- Input field-name inventory: `inspect_source_key_names_v1.stdout`; T373 availability/status: `probe_t373_fields_v2.stdout`.
- Sockets are blocked by default; no RPC was issued because the natural row lacks raw calldata, call identity, state semantics, and quote reference.
- `posthoc-run-v8` reports execution, binding, economics, and production admission separately; admission remains `NOT_REQUESTED`.
- Complete SHA-256/size inventory is `T382-MANIFEST.json`; its detached checksum is `T382-MANIFEST.sha256`.
