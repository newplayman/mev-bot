# rh_submit

Order submission engine and test harness for the Rust P3 pipeline.

## Latency Benchmark

To measure the in-process latency of the order submission critical path against the loopback mock sequencer, run:

```bash
cargo test --profile perf --features test-mock --test test_latency_bench -- --nocapture
```

### Profile Requirements (`perf` profile)

> **Important**: Latency numbers obtained from the default `dev` profile are **unoptimized** and heavily dominated by debug-mode `secp256k1` ECDSA signing (~5 ms). Numbers from `dev` are **NOT** authoritative latency numbers.

The custom `[profile.perf]` profile inherits from `dev` while enabling full optimizations:
- `inherits = "dev"`
- `opt-level = 3`
- `debug = false`
- `debug-assertions = false`
- `overflow-checks = false`
- `incremental = false`
- `codegen-units = 16`

Because `perf` inherits from `dev`, Cargo sets `PROFILE=debug` for build scripts. This ensures that the M4 security guard in `build.rs` (`test-mock` cannot be enabled in release builds) remains fully intact and active, while allowing benchmark tests requiring `MockTlsServer` to run with production-representative performance.

### Measured Stages

The benchmark reports p50 and p99 latencies for each stage in the measured region:
1. `check_and_reserve`: Pre-flight risk checks and nonce reservation in the Gate.
2. `sign`: EIP-1559 transaction signing (`sign_execute_arb_guarded`).
3. `commit_sent(fdatasync)`: Presend journal commit with durable `fdatasync`.
4. `send_raw`: Network dispatch over warm HTTP/2 TLS connection to the sequencer.
