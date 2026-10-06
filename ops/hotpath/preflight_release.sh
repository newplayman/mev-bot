#!/usr/bin/env bash
# preflight_release.sh BIN...  -- deploy gate for rh-hotpath binaries.
#
# For EVERY binary argument (all must pass, otherwise exit non-zero and print REFUSED):
#   1. the real path must contain /target/release/ and must NOT contain /perf/ or /debug/;
#   2. `BIN --build-info` must report "profile":"release" AND "test_bypasses_compiled":false;
#   3. the test-symbol scan (patterns: rh_submit/tests/test_symbol_patterns.txt, nm + strings)
#      runs ON THAT FILE and must find 0 violations;
#   4. prints sha256 of the verified file.
# Never executes anything except `BIN --build-info` (which exits before touching any state).
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PATTERN_FILE="${RH_PREFLIGHT_PATTERN_FILE:-${SCRIPT_DIR}/../../rh_submit/tests/test_symbol_patterns.txt}"

if [ "$#" -eq 0 ]; then
    echo "usage: preflight_release.sh BIN..." >&2
    exit 2
fi
if [ ! -f "${PATTERN_FILE}" ]; then
    echo "REFUSED: DEGENERATE: pattern file not found: ${PATTERN_FILE}"
    exit 1
fi

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

FAILED=0
for bin in "$@"; do
    echo "--- preflight: ${bin}"
    if [ ! -f "${bin}" ]; then
        echo "REFUSED: ${bin}: file does not exist"; FAILED=1; continue
    fi
    real="$(cd "$(dirname "${bin}")" && pwd -P)/$(basename "${bin}")"

    case "${real}" in
        *"/perf/"*) echo "REFUSED: ${real}: path contains /perf/"; FAILED=1; continue ;;
        *"/debug/"*) echo "REFUSED: ${real}: path contains /debug/"; FAILED=1; continue ;;
    esac
    case "${real}" in
        *"/target/release/"*) ;;
        *) echo "REFUSED: ${real}: path is not under /target/release/"; FAILED=1; continue ;;
    esac

    info="$("${real}" --build-info 2>/dev/null | head -n 1)"
    if [ -z "${info}" ]; then
        echo "REFUSED: ${real}: --build-info produced no output"; FAILED=1; continue
    fi
    echo "build-info: ${info}"
    case "${info}" in
        *'"profile":"release"'*) ;;
        *) echo "REFUSED: ${real}: build-info profile is not release"; FAILED=1; continue ;;
    esac
    case "${info}" in
        *'"test_bypasses_compiled":false'*) ;;
        *) echo "REFUSED: ${real}: build-info test_bypasses_compiled is not false"; FAILED=1; continue ;;
    esac

    violations=0
    patterns=0
    while IFS= read -r pat; do
        case "${pat}" in ''|\#*) continue ;; esac
        patterns=$((patterns + 1))
        c1=0
        if command -v nm >/dev/null 2>&1; then
            c1=$(nm -C "${real}" 2>/dev/null | (grep -F -- "${pat}" || true) | wc -l | tr -d ' ')
        fi
        c2=$(strings "${real}" 2>/dev/null | (grep -F -- "${pat}" || true) | wc -l | tr -d ' ')
        n=$((c1 + c2))
        if [ "${n}" -ne 0 ]; then
            echo "  [SCAN-HIT] pattern=${pat} count=${n}"
        fi
        violations=$((violations + n))
    done < "${PATTERN_FILE}"
    echo "scan: patterns=${patterns} violations=${violations}"
    if [ "${patterns}" -eq 0 ]; then
        echo "REFUSED: ${real}: DEGENERATE scan (0 patterns)"; FAILED=1; continue
    fi
    if [ "${violations}" -ne 0 ]; then
        echo "REFUSED: ${real}: ${violations} test-symbol violations"; FAILED=1; continue
    fi

    echo "sha256: $(sha256_of "${real}")  ${real}"
    echo "OK: ${real}"
done

if [ "${FAILED}" -ne 0 ]; then
    echo "PREFLIGHT=REFUSED"
    exit 1
fi
echo "PREFLIGHT=PASS"
exit 0
