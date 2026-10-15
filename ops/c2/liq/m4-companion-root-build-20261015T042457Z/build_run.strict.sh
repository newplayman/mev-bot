#!/usr/bin/env bash
set -euo pipefail
umask 077

# ==============================================================================
# M4-RECEIPT-COMPANION-BUILD-BUNDLE-R1
# Root-executable build and primary replay runner for AMD /data2 environment
# Target directory MUST be under /data2 and unique. Exists -> Reject.
# ==============================================================================

STAMP="20261015T040303Z"
STAGE="/data2/liq-m4-build-${STAMP}"
ROOT_DATA2="/data2"
HOME_RESEARCH="/home/d3/mev-research"

# Check target path does not exist
if [[ -e "$STAGE" ]]; then
    echo "ERROR: Target STAGE exists: $STAGE (Refusing overwrite)" >&2
    exit 1
fi

# Pre-execution environment sanity checks
mkdir "$STAGE"
cd "$STAGE"

# Assert stage path validity
[[ "$(readlink -f "$STAGE")" == "$STAGE" && "$STAGE" == "$ROOT_DATA2/"* ]]

# Assert filesystem disk usage < 85%
DISK_PCT=$(df -P "$STAGE" | awk 'NR==2 {print $5}' | tr -d '%')
if [[ "$DISK_PCT" -ge 85 ]]; then
    echo "ERROR: Disk usage on $STAGE is ${DISK_PCT}% >= 85%" >&2
    exit 2
fi

# Assert available RAM >= 4GiB (4194304 KiB)
if [[ -f /proc/meminfo ]]; then
    MEM_AVAIL=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
    if [[ "$MEM_AVAIL" -lt 4194304 ]]; then
        echo "ERROR: MemAvailable ${MEM_AVAIL} kB < 4194304 kB" >&2
        exit 3
    fi
fi

# Acquire research flock on /data2
exec 9>>"$ROOT_DATA2/m4-build.flock"
if ! flock -n 9; then
    echo "ERROR: Failed to acquire flock on $ROOT_DATA2/m4-build.flock" >&2
    exit 4
fi

# Environment variables strictly directed to /data2
export PATH="$HOME/.cargo/bin:$PATH"
export TMPDIR="$STAGE/tmp"
export CARGO_TARGET_DIR="$STAGE/target"
export CARGO_HOME="$STAGE/cargo_home"
export CARGO_BUILD_JOBS=1
export CARGO_NET_OFFLINE=true
export ROOT_BUILD_PID=$$

mkdir -p "$STAGE/tmp" "$STAGE/target" "$STAGE/cargo_home" "$STAGE/out"

# Read-only copy of existing Cargo cache from /home/d3/.cargo (no network install)
if [[ -d "$HOME/.cargo" ]]; then
    echo "Copying Cargo cache read-only from $HOME/.cargo to $CARGO_HOME..."
    mkdir -p "$CARGO_HOME"
    if [[ -d "$HOME/.cargo/registry" ]]; then
        cp -r "$HOME/.cargo/registry" "$CARGO_HOME/" 2>/dev/null
    fi
    if [[ -f "$HOME/.cargo/config.toml" ]]; then
        cp "$HOME/.cargo/config.toml" "$CARGO_HOME/" 2>/dev/null
    fi
    if [[ -f "$HOME/.cargo/config" ]]; then
        cp "$HOME/.cargo/config" "$CARGO_HOME/" 2>/dev/null
    fi
fi

# Enforce resource limits: virtual memory <= 4GiB, oom_score_adj = 1000
ulimit -v 4194304
test -w "/proc/$$/oom_score_adj"
printf 1000 > "/proc/$$/oom_score_adj"
test "$(cat /proc/$$/oom_score_adj)" = 1000

# Verify input archive and source SHA
BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ARCHIVE="$BUNDLE_DIR/m4-source-companion.tar.gz"

if [[ ! -f "$SOURCE_ARCHIVE" ]]; then
    echo "ERROR: Source archive missing: $SOURCE_ARCHIVE" >&2
    exit 5
fi

# ROOT: bind source archive before any extraction, source list must verify without bypass.
printf '%s  %s\n' '056702c040e8dd92303be2558e4c2aa07f140068a3255ce73ad74b3db2429537' "$SOURCE_ARCHIVE" | sha256sum -c -
# Unpack source into STAGE
tar --keep-old-files -xzf "$SOURCE_ARCHIVE" -C "$STAGE"

# Check source checksums
if [[ -f "$BUNDLE_DIR/SOURCE-SHA256SUMS" ]]; then
    sha256sum -c "$BUNDLE_DIR/SOURCE-SHA256SUMS" > "$STAGE/out/source-check.stdout" 2>&1
fi

# Record build start metadata
python3 - "$STAGE" "$SOURCE_ARCHIVE" <<'STARTMETA'
import pathlib, json, os, socket, datetime, sys, hashlib
s = pathlib.Path(sys.argv[1])
arc = pathlib.Path(sys.argv[2])
pid = int(os.environ.get('ROOT_BUILD_PID', os.getpid()))
stat_file = pathlib.Path(f'/proc/{pid}/stat')
startticks = stat_file.read_text().rsplit(')', 1)[1].split()[19] if stat_file.is_file() else "0"

meta = {
    'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'host': socket.gethostname(),
    'wrapper_pid': pid,
    'startticks': startticks,
    'source_archive': str(arc),
    'source_archive_sha256': hashlib.sha256(arc.read_bytes()).hexdigest() if arc.is_file() else None,
    'jobs': 1,
    'virtual_kib': 4194304,
    'offline': True,
    'locked': True,
    'profile': 'release'
}
with (s / 'out/start.json').open('x') as f:
    json.dump(meta, f, indent=2)
    f.write('\n')
STARTMETA

# ==============================================================================
# 1. CARGO BUILD STAGE (timeout 720s, nice 10)
# ==============================================================================
echo "Starting cargo build --offline --locked --release -j 1..."
set +e
nice -n 10 timeout -k 10s 720s cargo build \
    --offline \
    --locked \
    --release \
    -j 1 \
    --bin m4-g1-trigger-prefix \
    --manifest-path "$STAGE/source/rh_preexec/Cargo.toml" \
    > "$STAGE/out/build.stdout" 2> "$STAGE/out/build.stderr"
BUILD_RC=$?
set -e

printf '%s\n' "$BUILD_RC" > "$STAGE/out/build.exit"

BINARY="$STAGE/target/release/m4-g1-trigger-prefix"

# Record build result metadata
python3 - "$STAGE" "$BUILD_RC" "$BINARY" <<'BUILDMETA'
import pathlib, json, sys, hashlib, datetime
s = pathlib.Path(sys.argv[1])
rc = int(sys.argv[2])
b = pathlib.Path(sys.argv[3])
binary_exists = b.is_file()
binary_sha = hashlib.sha256(b.read_bytes()).hexdigest() if rc == 0 and binary_exists else None

res = {
    'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'exit': rc,
    'binary_exists': binary_exists,
    'binary_path': str(b),
    'binary_sha256': binary_sha,
    'compile_only': True,
    'replayed': False
}
with (s / 'out/build_result.json').open('x') as f:
    json.dump(res, f, indent=2)
    f.write('\n')
BUILDMETA

if [[ "$BUILD_RC" -ne 0 || ! -f "$BINARY" ]]; then
    echo "ERROR: Cargo build failed with exit code $BUILD_RC. See $STAGE/out/build.stderr" >&2
    exit "$BUILD_RC"
fi

echo "Cargo build succeeded. Binary generated: $BINARY"

# ==============================================================================
# 2. PRIMARY SINGLE CASE REPLAY (bounded 60s, timeout 60s, max 2 attempts)
# ==============================================================================
echo "Preparing single primary case replay..."

# Copy inputs and fixture manifest
cp -r "$BUNDLE_DIR/inputs" "$STAGE/inputs"
cp "$BUNDLE_DIR/fixture-manifest.json" "$STAGE/fixture-manifest.json"
cp "$BUNDLE_DIR/driver.py" "$STAGE/driver.py"

# Update fixture-manifest.json with new real binary SHA and paths
python3 - "$STAGE" "$BINARY" <<'PROVFIX'
import pathlib, json, hashlib, sys
stage = pathlib.Path(sys.argv[1])
binary = pathlib.Path(sys.argv[2])
manifest_path = stage / "fixture-manifest.json"
manifest = json.loads(manifest_path.read_text())

cli_path = stage / "source/rh_preexec/src/bin/m4_g1_trigger_prefix.rs"
bp_path = stage / "source/rh_preexec/src/blockpack.rs"
runner_path = stage / "driver.py"

bin_sha = hashlib.sha256(binary.read_bytes()).hexdigest()
cli_sha = hashlib.sha256(cli_path.read_bytes()).hexdigest()
bp_sha = hashlib.sha256(bp_path.read_bytes()).hexdigest()
runner_sha = hashlib.sha256(runner_path.read_bytes()).hexdigest()

manifest["build_provenance"]["binary_sha256"] = bin_sha
manifest["build_provenance"]["cli_source_sha256"] = cli_sha
manifest["build_provenance"]["blockpack_source_sha256"] = bp_sha
manifest["build_provenance"]["runner_source_sha256"] = runner_sha
manifest["build_provenance"]["build_attempted"] = True

manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
print(f"Updated fixture manifest with new binary SHA: {bin_sha}")
PROVFIX

OUT_DRIVER="$STAGE/out/driver_run"
mkdir -p "$STAGE/out"

echo "Executing driver replay bounded 60s..."
set +e
nice -n 10 timeout -k 10s 60s python3 "$STAGE/driver.py" \
    --manifest "$STAGE/fixture-manifest.json" \
    --binary "$BINARY" \
    --output-dir "$OUT_DRIVER" \
    > "$STAGE/out/driver.stdout" 2> "$STAGE/out/driver.stderr"
DRIVER_RC=$?
set -e

printf '%s\n' "$DRIVER_RC" > "$STAGE/out/driver.exit"

# Final result summary
python3 - "$STAGE" "$DRIVER_RC" <<'FINALMETA'
import pathlib, json, sys, datetime
stage = pathlib.Path(sys.argv[1])
rc = int(sys.argv[2])
summary_file = stage / "out/driver_run/summary.json"
has_summary = summary_file.is_file()

final_report = {
    'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'driver_exit': rc,
    'summary_exists': has_summary,
    'summary': json.loads(summary_file.read_text()) if has_summary else None
}
with (stage / "out/final_result.json").open('x') as f:
    json.dump(final_report, f, indent=2)
    f.write('\n')
print(f"Final execution completed with driver_rc={rc}, summary_exists={has_summary}")
FINALMETA

exit "$DRIVER_RC"
