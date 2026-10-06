#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CRATE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${CRATE_DIR}"

echo "Building rh_submit in release mode (no features)..."
cargo build --release
BUILD_EXIT=$?
if [ "${BUILD_EXIT}" -ne 0 ]; then
    echo "BUILD_STATUS=FAIL, exit_code=${BUILD_EXIT}"
    exit 1
fi

TARGET_DIR="${CARGO_TARGET_DIR:-target}"

TARGET_FILES=()
if [ -f "${TARGET_DIR}/release/rh-ctl-harness" ]; then
    TARGET_FILES+=("${TARGET_DIR}/release/rh-ctl-harness")
fi
if [ -f "${TARGET_DIR}/release/librh_submit.rlib" ]; then
    TARGET_FILES+=("${TARGET_DIR}/release/librh_submit.rlib")
fi
for rlib in "${TARGET_DIR}"/release/deps/librh_submit-*.rlib; do
    if [ -f "${rlib}" ]; then
        TARGET_FILES+=("${rlib}")
    fi
done

if [ "${#TARGET_FILES[@]}" -eq 0 ]; then
    echo "DEGENERATE: target files count is 0, no release binaries found"
    exit 1
fi

PATTERNS=(
    "new_test_mock"
    "MockTlsServer"
    "rcgen"
    "MockReadRpcServer"
    "set_forbidden_prefixes_for_test"
    "forbidden_prefix_override"
)

TOTAL_VIOLATIONS=0

echo "Scanning release artifacts for forbidden test backdoor patterns:"
for pat in "${PATTERNS[@]}"; do
    pat_total=0
    for target in "${TARGET_FILES[@]}"; do
        cnt=0
        if command -v nm >/dev/null 2>&1; then
            cnt=$(nm -C "${target}" 2>/dev/null | (grep -F "${pat}" || true) | wc -l | tr -d ' ')
        else
            cnt=$(strings "${target}" 2>/dev/null | (grep -F "${pat}" || true) | wc -l | tr -d ' ')
        fi
        pat_total=$((pat_total + cnt))
    done
    echo "[PATTERN] pattern=${pat} count=${pat_total}"
    TOTAL_VIOLATIONS=$((TOTAL_VIOLATIONS + pat_total))
done

echo "TOTAL_SCANNED_FILES=${#TARGET_FILES[@]}"
echo "TOTAL_PATTERNS=${#PATTERNS[@]}"
echo "TOTAL_VIOLATIONS=${TOTAL_VIOLATIONS}"

if [ "${TOTAL_VIOLATIONS}" -eq 0 ]; then
    echo "VERDICT=PASS: all pattern counts are 0, total_violations=${TOTAL_VIOLATIONS}"
    exit 0
else
    echo "VERDICT=FAIL: detected test backdoor patterns, total_violations=${TOTAL_VIOLATIONS}"
    exit 1
fi
