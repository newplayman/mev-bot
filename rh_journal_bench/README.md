# rh_journal_bench (rh-hotpath P0-T2)

Standalone pre-send intent journal durability benchmark for Rust hot path evaluation (`RUST_HOTPATH_SPEC_CN.md` §4 item 5 and §8 P0).

## Purpose

Measures the latency of durable append operations to a pre-allocated intent journal prior to submitting transactions. Evaluates whether synchronous `fdatasync` per order is affordable on the target disk (EBS gp3 root volume on an AWS `i4i.2xlarge` instance) without breaching the hot-path timing budget.

## Usage

```bash
cargo run --release --bin rh-journal-bench -- [OPTIONS] --path <PATH>
```

### Options

| Flag | Default | Description |
|---|---|---|
| `--path <PATH>` | *(required)* | Base target file path. Must not already exist; parent directory must exist. Created with mode `0600`. |
| `--records <N>` | `2000` | Number of sequential journal records to append. |
| `--record-bytes <B>` | `256` | Byte length of each fixed-size journal record (padded, newline-terminated). |
| `--prealloc-mb <M>` | `64` | File preallocation size in MiB. |
| `--interval-ms <I>` | `20` | Interval between writes in milliseconds (0 = back-to-back benchmark). |
| `--modes <MODES>` | `fdatasync,fsync,odsync,none` | Comma-separated list of durability modes to evaluate. |
| `--out <JSON>` | *(none)* | Optional file destination for JSON benchmark summary. |

### Durability Modes

Each mode executes on its own fresh file `<PATH>.<mode>`:
- **`fdatasync`**: Synchronous data flush (`libc::fdatasync` on Linux; fallback to `libc::fsync` on macOS).
- **`fsync`**: Full file synchronization (`libc::fsync`).
- **`odsync`**: File opened with synchronous data write flags (`libc::O_DSYNC` on Linux; fallback to `libc::O_SYNC` on macOS); no separate sync syscall needed per record.
- **`none`**: Baseline asynchronous page cache write with `pwrite` (no durability syscall).

## Durability & Safety Guarantees

1. **Preallocation**:
   - Linux: Uses `libc::fallocate` for zero-cost unwritten extent preallocation.
   - macOS / other POSIX: Writes zero blocks followed by full `fsync`.
2. **File Permissions**: Files are created strictly with mode `0600` (read/write by owner only).
3. **Collision Resistance**: Benchmark immediately refuses execution if `--path` or any target mode file already exists.
4. **No Auto-Deletion**: Benchmark files are retained upon completion; operator handles disk clean-up.
5. **Anti-Fabrication & Degradation**:
   - Zero hardcoded qualitative conclusions (no prose verdicts).
   - Samples where `n < 30` are explicitly marked with `degenerate = true`.
