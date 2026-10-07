#!/usr/bin/env bash
# Scans rh_submit and rh_engine artifacts for test-backdoor symbols / hook strings.
#
#   check_no_test_symbols.sh                  build `--release` (no features) and scan target/release (default)
#   check_no_test_symbols.sh --profile perf   scan EXISTING target/perf artifacts (no build). Use after a
#                                             perf build; a perf+test-mock build is expected to be FLAGGED.
#   check_no_test_symbols.sh --profile debug  same for target/debug
#   check_no_test_symbols.sh --file PATH...   scan exactly these files (no build)
#   check_no_test_symbols.sh --positive-control
#                                             build rh_submit + rh_engine WITH `--features test-mock` (dev profile),
#                                             scan the resulting rh-engine / rh-ctl-harness binaries and require that
#                                             the scan FLAGS them (exit 0 only if violations > 0). Proves the scan can
#                                             actually see the test symbols; a scan that cannot flag them is DEGENERATE.
#
# Exit 0 = no violation, 1 = violation (or no files / build failure = DEGENERATE).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CRATE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENGINE_DIR="$(cd "${CRATE_DIR}/../rh_engine" && pwd)"
PLAN_DIR="$(cd "${CRATE_DIR}/../rh_plan" && pwd)"
PATTERN_FILE="${SCRIPT_DIR}/test_symbol_patterns.txt"
cd "${CRATE_DIR}"

PROFILE_DIR="release"
EXPLICIT_FILES=()
POSITIVE_CONTROL=0
FEATURES_FLAG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --positive-control) POSITIVE_CONTROL=1; PROFILE_DIR="debug"; shift ;;
        --live) FEATURES_FLAG="--features live"; shift ;;
        --profile) PROFILE_DIR="$2"; shift 2 ;;
        --file) shift; while [ $# -gt 0 ] && [[ "$1" != --* ]]; do EXPLICIT_FILES+=("$1"); shift; done ;;
        *) echo "unknown argument: $1"; exit 2 ;;
    esac
done

TARGET_FILES=()

if [ "${POSITIVE_CONTROL}" -eq 1 ]; then
    echo "Positive control: building rh_submit + rh_engine with --features test-mock (dev profile)..."
    (cd "${CRATE_DIR}" && cargo build --features test-mock)
    (cd "${ENGINE_DIR}" && cargo build --features test-mock)
fi

if [ "${#EXPLICIT_FILES[@]}" -gt 0 ]; then
    TARGET_FILES=("${EXPLICIT_FILES[@]}")
else
    if [ "${PROFILE_DIR}" = "release" ]; then
        echo "Building rh_submit in release mode (${FEATURES_FLAG:-no features})..."
        (cd "${CRATE_DIR}" && cargo build --release ${FEATURES_FLAG})
        echo "Building rh_engine in release mode (${FEATURES_FLAG:-no features})..."
        (cd "${ENGINE_DIR}" && cargo build --release ${FEATURES_FLAG})
        echo "Building rh_plan in release mode (no features)..."
        (cd "${PLAN_DIR}" && cargo build --release)
    fi

    SUBMIT_TARGET="${CARGO_TARGET_DIR:-${CRATE_DIR}/target}"
    ENGINE_TARGET="${CARGO_TARGET_DIR:-${ENGINE_DIR}/target}"
    PLAN_TARGET="${CARGO_TARGET_DIR:-${PLAN_DIR}/target}"

    if [ -f "${SUBMIT_TARGET}/${PROFILE_DIR}/rh-ctl-harness" ]; then
        TARGET_FILES+=("${SUBMIT_TARGET}/${PROFILE_DIR}/rh-ctl-harness")
    fi
    if [ -f "${SUBMIT_TARGET}/${PROFILE_DIR}/librh_submit.rlib" ]; then
        TARGET_FILES+=("${SUBMIT_TARGET}/${PROFILE_DIR}/librh_submit.rlib")
    fi
    for rlib in "${SUBMIT_TARGET}/${PROFILE_DIR}"/deps/librh_submit-*.rlib; do
        if [ -f "${rlib}" ]; then
            TARGET_FILES+=("${rlib}")
        fi
    done

    if [ -f "${ENGINE_TARGET}/${PROFILE_DIR}/rh-engine" ]; then
        TARGET_FILES+=("${ENGINE_TARGET}/${PROFILE_DIR}/rh-engine")
    fi
    if [ -f "${ENGINE_TARGET}/${PROFILE_DIR}/librh_engine.rlib" ]; then
        TARGET_FILES+=("${ENGINE_TARGET}/${PROFILE_DIR}/librh_engine.rlib")
    fi
    for rlib in "${ENGINE_TARGET}/${PROFILE_DIR}"/deps/librh_engine-*.rlib; do
        if [ -f "${rlib}" ]; then
            TARGET_FILES+=("${rlib}")
        fi
    done
    if [ -f "${PLAN_TARGET}/${PROFILE_DIR}/librh_plan.rlib" ]; then
        TARGET_FILES+=("${PLAN_TARGET}/${PROFILE_DIR}/librh_plan.rlib")
    fi
    for rlib in "${PLAN_TARGET}/${PROFILE_DIR}"/deps/librh_plan-*.rlib; do
        if [ -f "${rlib}" ]; then
            TARGET_FILES+=("${rlib}")
        fi
    done
fi

if [ "${#TARGET_FILES[@]}" -eq 0 ]; then
    echo "DEGENERATE: target files count is 0, no ${PROFILE_DIR} binaries found"
    exit 1
fi

PATTERNS=()
while IFS= read -r line; do
    case "${line}" in ''|\#*) continue ;; esac
    PATTERNS+=("${line}")
done < "${PATTERN_FILE}"

TOTAL_VIOLATIONS=0
echo "Scanning ${PROFILE_DIR} artifacts for forbidden test backdoor patterns:"
for pat in "${PATTERNS[@]}"; do
    pat_total=0
    for target in "${TARGET_FILES[@]}"; do
        # Both symbol table (nm) and embedded string literals (strings): env-var names and CLI flags
        # are string constants that nm never shows.
        c1=0
        c2=0
        if command -v nm >/dev/null 2>&1; then
            c1=$(nm -C "${target}" 2>/dev/null | (grep -F -- "${pat}" || true) | wc -l | tr -d ' ')
        fi
        # rlibs are not deployable and their metadata lists cfg-stripped item names (rustc keeps them
        # for diagnostics), so string-scanning an rlib would be a false positive: nm only for rlibs.
        case "${target}" in
            *.rlib) c2=0 ;;
            *) c2=$(strings "${target}" 2>/dev/null | (grep -F -- "${pat}" || true) | wc -l | tr -d ' ') ;;
        esac
        pat_total=$((pat_total + c1 + c2))
    done
    echo "[PATTERN] pattern=${pat} count=${pat_total}"
    TOTAL_VIOLATIONS=$((TOTAL_VIOLATIONS + pat_total))
done

echo "TOTAL_SCANNED_FILES=${#TARGET_FILES[@]}"
echo "TOTAL_PATTERNS=${#PATTERNS[@]}"
echo "TOTAL_VIOLATIONS=${TOTAL_VIOLATIONS}"

if [ "${POSITIVE_CONTROL}" -eq 1 ]; then
    if [ "${TOTAL_VIOLATIONS}" -gt 0 ]; then
        echo "VERDICT=POSITIVE_CONTROL_OK: test-mock build flagged with total_violations=${TOTAL_VIOLATIONS} (>0)"
        exit 0
    else
        echo "VERDICT=POSITIVE_CONTROL_DEGENERATE: test-mock build produced total_violations=0, the scan cannot see test symbols"
        exit 1
    fi
fi

if [ "${TOTAL_VIOLATIONS}" -eq 0 ]; then
    echo "VERDICT=PASS: all pattern counts are 0, total_violations=${TOTAL_VIOLATIONS}"
    exit 0
else
    echo "VERDICT=FAIL: detected test backdoor patterns, total_violations=${TOTAL_VIOLATIONS}"
    exit 1
fi
