#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CRATE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENGINE_DIR="$(cd "${CRATE_DIR}/../rh_engine" && pwd)"

EXPLICIT_FILES=()
while [ $# -gt 0 ]; do
    case "$1" in
        --file)
            shift
            while [ $# -gt 0 ] && [[ "$1" != --* ]]; do
                EXPLICIT_FILES+=("$1")
                shift
            done
            ;;
        *)
            echo "unknown argument: $1"
            exit 2
            ;;
    esac
done

TARGET_FILES=()

if [ "${#EXPLICIT_FILES[@]}" -gt 0 ]; then
    TARGET_FILES=("${EXPLICIT_FILES[@]}")
else
    echo "Building rh_submit in release mode (no features)..."
    (cd "${CRATE_DIR}" && cargo build --release)

    echo "Building rh_engine in release mode (no features)..."
    (cd "${ENGINE_DIR}" && cargo build --release)

    SUBMIT_TARGET="${CARGO_TARGET_DIR:-${CRATE_DIR}/target}"
    ENGINE_TARGET="${CARGO_TARGET_DIR:-${ENGINE_DIR}/target}"

    if [ -f "${SUBMIT_TARGET}/release/rh-ctl-harness" ]; then
        TARGET_FILES+=("${SUBMIT_TARGET}/release/rh-ctl-harness")
    fi
    if [ -f "${SUBMIT_TARGET}/release/librh_submit.rlib" ]; then
        TARGET_FILES+=("${SUBMIT_TARGET}/release/librh_submit.rlib")
    fi
    for rlib in "${SUBMIT_TARGET}"/release/deps/librh_submit-*.rlib; do
        if [ -f "${rlib}" ]; then
            TARGET_FILES+=("${rlib}")
        fi
    done

    if [ -f "${ENGINE_TARGET}/release/rh-engine" ]; then
        TARGET_FILES+=("${ENGINE_TARGET}/release/rh-engine")
    fi
    if [ -f "${ENGINE_TARGET}/release/librh_engine.rlib" ]; then
        TARGET_FILES+=("${ENGINE_TARGET}/release/librh_engine.rlib")
    fi
    for rlib in "${ENGINE_TARGET}"/release/deps/librh_engine-*.rlib; do
        if [ -f "${rlib}" ]; then
            TARGET_FILES+=("${rlib}")
        fi
    done
fi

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
    "create_test_golden_signer"
    "golden_signer"
    "TEST_SEED"
    "p2_golden_deterministic_test_seed"
    "derive_test_key_bytes"
)

TOTAL_VIOLATIONS=0

echo "Scanning release artifacts for forbidden test backdoor patterns:"
for pat in "${PATTERNS[@]}"; do
    pat_total=0
    for target in "${TARGET_FILES[@]}"; do
        c1=0
        c2=0
        if command -v nm >/dev/null 2>&1; then
            c1=$(nm -C "${target}" 2>/dev/null | (grep -F "${pat}" || true) | wc -l | tr -d ' ')
        fi
        case "${target}" in
            *.rlib) c2=0 ;;
            *) c2=$(strings "${target}" 2>/dev/null | (grep -F "${pat}" || true) | wc -l | tr -d ' ') ;;
        esac
        pat_total=$((pat_total + c1 + c2))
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
