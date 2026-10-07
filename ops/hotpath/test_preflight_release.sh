#!/usr/bin/env bash
# Positive/negative controls for ops/hotpath/preflight_release.sh and the perf-profile defenses.
# Builds real artifacts (release without features; perf WITH test-mock) and checks every verdict
# from exit codes / output. Each line printed is computed from the observed result.
# Usage: ops/hotpath/test_preflight_release.sh      (needs cargo; runs 1 cargo command at a time)
set -uo pipefail
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-3}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
PRE="${HERE}/preflight_release.sh"
SCAN="${ROOT}/rh_submit/tests/check_no_test_symbols.sh"
FAIL=0
ok()  { echo "PASS  $1"; }
bad() { echo "FAIL  $1"; FAIL=$((FAIL + 1)); }
expect_rc() { # desc, expected_rc(0|nonzero), actual_rc
    local d="$1" want="$2" got="$3"
    if [ "${want}" = "0" ]; then
        [ "${got}" -eq 0 ] && ok "${d} (rc=${got})" || bad "${d}: expected rc=0, got rc=${got}"
    else
        [ "${got}" -ne 0 ] && ok "${d} (rc=${got}, nonzero as required)" || bad "${d}: expected nonzero rc, got 0"
    fi
}

echo "== build release artifacts (no features)"
( cd "${ROOT}/rh_submit" && cargo build --release >/dev/null 2>&1 ); expect_rc "release build rh_submit" 0 $?
( cd "${ROOT}/rh_ctl" && cargo build --release >/dev/null 2>&1 ); expect_rc "release build rh_ctl" 0 $?
REL_H="${ROOT}/rh_submit/target/release/rh-ctl-harness"
REL_B="${ROOT}/rh_ctl/target/release/rh_ctl_bench"

echo "== C1 preflight accepts the real release binaries"
out="$("${PRE}" "${REL_H}" "${REL_B}" 2>&1)"; rc=$?
expect_rc "preflight release harness + bench" 0 ${rc}
echo "${out}" | grep -q "sha256: " && ok "sha256 printed" || bad "sha256 not printed"

echo "== C2 perf + test-mock build WITHOUT RH_ALLOW_PERF_TEST_BUILD must fail in build.rs"
( cd "${ROOT}/rh_submit" && env -u RH_ALLOW_PERF_TEST_BUILD cargo build --profile perf --features test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "perf+test-mock without env: cargo exit ${rc} (expected 101)" || bad "perf+test-mock without env: cargo exit ${rc}, expected 101"

echo "== C3 perf + test-mock build WITH explicit env succeeds (positive control artifact)"
( cd "${ROOT}/rh_submit" && RH_ALLOW_PERF_TEST_BUILD=1 cargo build --profile perf --features test-mock >/dev/null 2>&1 ); expect_rc "perf+test-mock with env builds" 0 $?
PERF_H="${ROOT}/rh_submit/target/perf/rh-ctl-harness"
[ -f "${PERF_H}" ] && ok "perf artifact exists" || bad "perf artifact missing: ${PERF_H}"
info="$("${PERF_H}" --build-info 2>/dev/null)"
echo "perf build-info: ${info}"
case "${info}" in *'"profile":"perf"'*) ok "perf build-info profile=perf";; *) bad "perf build-info profile not perf";; esac
case "${info}" in *'"test_bypasses_compiled":true'*) ok "perf build-info test_bypasses_compiled=true";; *) bad "perf build-info bypass flag not true";; esac

echo "== C4 preflight REFUSES the perf test-mock harness (path layer)"
out="$("${PRE}" "${PERF_H}" 2>&1)"; rc=$?
expect_rc "preflight refuses perf harness" nonzero ${rc}
echo "${out}" | grep -q "path contains /perf/" && ok "refusal reason names /perf/" || bad "refusal reason missing"

echo "== C5 the symbol scan FLAGS the perf test-mock harness"
out="$(bash "${SCAN}" --profile perf 2>&1)"; rc=$?
expect_rc "scan --profile perf returns violation" nonzero ${rc}
viol="$(echo "${out}" | sed -n 's/^TOTAL_VIOLATIONS=//p')"
[ -n "${viol}" ] && [ "${viol}" -gt 0 ] && ok "scan counted ${viol} violations in perf artifacts" || bad "scan counted '${viol}' violations (expected > 0)"
echo "${out}" | grep -E "pattern=RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND count=[1-9]" >/dev/null \
    && ok "hook string RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND detected" || bad "hook string not detected"
echo "${out}" | grep -E "pattern=TEST_FORBIDDEN_PREFIXES count=[1-9]" >/dev/null \
    && ok "symbol TEST_FORBIDDEN_PREFIXES detected in perf build" || bad "symbol TEST_FORBIDDEN_PREFIXES not detected"
echo "${out}" | grep -E "pattern=--test-drop-aux-worker count=[1-9]" >/dev/null \
    && ok "flag --test-drop-aux-worker detected in perf build" || bad "flag --test-drop-aux-worker not detected"
echo "${out}" | grep -E "pattern=--mock-seq-wrong-hash count=[1-9]" >/dev/null \
    && ok "flag --mock-seq-wrong-hash detected in perf build" || bad "flag --mock-seq-wrong-hash not detected"

echo "== C6 spoofed path: perf binary copied under a fake /target/release/ must STILL be refused (build-info + scan layers)"
SPOOF="$(mktemp -d)/target/release"; mkdir -p "${SPOOF}"; cp "${PERF_H}" "${SPOOF}/rh-ctl-harness"
out="$("${PRE}" "${SPOOF}/rh-ctl-harness" 2>&1)"; rc=$?
expect_rc "preflight refuses spoofed-path perf binary" nonzero ${rc}
echo "${out}" | grep -E "profile is not release|test_bypasses_compiled is not false" >/dev/null \
    && ok "refused by build-info layer" || bad "spoofed binary not refused by build-info layer: ${out}"

echo "== C7 fake binaries under /target/release/"
FK="$(mktemp -d)/target/release"; mkdir -p "${FK}"
mk() { # name, json, extra
    printf '#!/bin/sh\n# %s\nif [ "$1" = "--build-info" ]; then echo '"'"'%s'"'"'; exit 0; fi\nexit 0\n' "$3" "$2" > "${FK}/$1"; chmod +x "${FK}/$1"; }
mk clean '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "clean"
mk bypass '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":true,"features":["test-mock"]}' "bypass"
mk perfprof '{"bin":"x","version":"0","profile":"perf","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "perfprof"
mk hook '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "RH_TEST_PAUSE_AFTER_SEND_RAW"
mk p_prefix '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "TEST_FORBIDDEN_PREFIXES"
mk p_drop '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "--test-drop-aux-worker"
mk p_seq '{"bin":"x","version":"0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":[]}' "--mock-seq-wrong-hash"
mk nobuildinfo '' "none"
"${PRE}" "${FK}/clean" >/dev/null 2>&1; expect_rc "fake clean binary accepted" 0 $?
"${PRE}" "${FK}/bypass" >/dev/null 2>&1; expect_rc "fake bypass=true refused" nonzero $?
"${PRE}" "${FK}/perfprof" >/dev/null 2>&1; expect_rc "fake profile=perf refused" nonzero $?
"${PRE}" "${FK}/hook" >/dev/null 2>&1; expect_rc "fake binary containing RH_TEST_ hook string refused by scan" nonzero $?
"${PRE}" "${FK}/p_prefix" >/dev/null 2>&1; expect_rc "fake binary containing planted TEST_FORBIDDEN_PREFIXES refused by scan" nonzero $?
"${PRE}" "${FK}/p_drop" >/dev/null 2>&1; expect_rc "fake binary containing planted --test-drop-aux-worker refused by scan" nonzero $?
"${PRE}" "${FK}/p_seq" >/dev/null 2>&1; expect_rc "fake binary containing planted --mock-seq-wrong-hash refused by scan" nonzero $?
"${PRE}" "${FK}/nobuildinfo" >/dev/null 2>&1; expect_rc "binary without --build-info output refused" nonzero $?
"${PRE}" "${FK}/clean" "${FK}/bypass" >/dev/null 2>&1; expect_rc "one bad binary among good ones fails the whole run" nonzero $?

echo "== C8 debug path refused"
DBG="$(mktemp -d)/target/debug"; mkdir -p "${DBG}"; cp "${FK}/clean" "${DBG}/clean"
"${PRE}" "${DBG}/clean" >/dev/null 2>&1; expect_rc "path containing /debug/ refused" nonzero $?
NOTREL="$(mktemp -d)"; cp "${FK}/clean" "${NOTREL}/clean"
"${PRE}" "${NOTREL}/clean" >/dev/null 2>&1; expect_rc "path not under /target/release/ refused" nonzero $?

echo "== C9 release + test-mock must not build (rh_sender, rh_submit)"
( cd "${ROOT}/rh_sender" && cargo build --release --features test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_sender release+test-mock: exit ${rc}" || bad "rh_sender release+test-mock: exit ${rc}, expected 101"
( cd "${ROOT}/rh_submit" && cargo build --release --features test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_submit release+test-mock: exit ${rc}" || bad "rh_submit release+test-mock: exit ${rc}, expected 101"

echo "== C10 live + test-mock mutual exclusion must fail in build.rs / compile_error"
( cd "${ROOT}/rh_sender" && cargo build --release --features live,test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_sender release+live+test-mock: exit ${rc} (mutually exclusive)" || bad "rh_sender release+live+test-mock: exit ${rc}, expected 101"
( cd "${ROOT}/rh_submit" && cargo build --release --features live,test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_submit release+live+test-mock: exit ${rc} (mutually exclusive)" || bad "rh_submit release+live+test-mock: exit ${rc}, expected 101"
( cd "${ROOT}/rh_engine" && cargo build --release --features live,test-mock >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_engine release+live+test-mock: exit ${rc} (mutually exclusive)" || bad "rh_engine release+live+test-mock: exit ${rc}, expected 101"
( cd "${ROOT}/rh_ctl" && cargo build --release --features live,test-helpers >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_ctl release+live+test-helpers: exit ${rc} (mutually exclusive)" || bad "rh_ctl release+live+test-helpers: exit ${rc}, expected 101"
( cd "${ROOT}/rh_sender" && cargo build --release --features live,perf >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_sender release+live+perf: exit ${rc} (mutually exclusive)" || bad "rh_sender release+live+perf: exit ${rc}, expected 101"
( cd "${ROOT}/rh_submit" && cargo build --release --features live,perf >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_submit release+live+perf: exit ${rc} (mutually exclusive)" || bad "rh_submit release+live+perf: exit ${rc}, expected 101"
( cd "${ROOT}/rh_engine" && cargo build --release --features live,perf >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "rh_engine release+live+perf: exit ${rc} (mutually exclusive)" || bad "rh_engine release+live+perf: exit ${rc}, expected 101"

echo "== C11 no-live release omits live and test-injection paths"
( cd "${ROOT}/rh_engine" && cargo build --release >/dev/null 2>&1 ); expect_rc "rh_engine release without live" 0 $?
NO_LIVE_ENGINE="${ENGINE_DIR:-${ROOT}/rh_engine}/target/release/rh-engine"
no_live_info="$("${NO_LIVE_ENGINE}" --build-info 2>/dev/null)"
case "${no_live_info}" in *'"features":["live"]'*) bad "no-live build-info incorrectly lists live";; *) ok "no-live build-info omits live feature";; esac
if strings "${NO_LIVE_ENGINE}" | grep -Fq 'L2 armed check failed'; then bad "no-live engine contains the live arming path"; else ok "no-live engine has no live arming path string"; fi
if nm -C "${NO_LIVE_ENGINE}" 2>/dev/null | grep -Fq 'EngineMode::Live'; then bad "no-live engine contains EngineMode::Live symbol"; else ok "no-live engine has no EngineMode::Live symbol"; fi
if strings "${NO_LIVE_ENGINE}" | grep -F -e '--test-inject-orders' -e '--test-inject-delay-ms' -e '--mock-sequencer-port' >/dev/null; then
    bad "no-live engine contains test injection/sequencer CLI markers"
else
    ok "no-live engine omits test injection/sequencer CLI markers"
fi

echo "== C12 build and preflight the real live release binary"
( cd "${ROOT}/rh_engine" && cargo build --release --features live >/dev/null 2>&1 ); expect_rc "rh_engine live release build" 0 $?
LIVE_ENGINE="${ROOT}/rh_engine/target/release/rh-engine"
info="$("${LIVE_ENGINE}" --build-info 2>/dev/null)"
echo "live build-info: ${info}"
case "${info}" in *'"features":["live"]'*) ok "live build-info includes live";; *) bad "live build-info missing live feature";; esac
strings "${LIVE_ENGINE}" | grep -F 'L2 armed check failed' >/dev/null && ok "live release contains live arming gate" || bad "live release missing live arming gate"
out="$("${PRE}" "${LIVE_ENGINE}" 2>&1)"; rc=$?
expect_rc "preflight accepts real live release engine" 0 ${rc}
echo "${out}" | grep -q "PREFLIGHT=PASS" && ok "real live engine passes preflight" || bad "real live engine failed preflight: ${out}"

echo "== C13 preflight accepts release binary with live feature marker"
mk live_bin '{"bin":"rh-engine","version":"0.1.0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":["live"]}' "live_bin"
"${PRE}" "${FK}/live_bin" >/dev/null 2>&1; expect_rc "fake live binary accepted" 0 $?

echo "== C14 perf + live must fail in build.rs"
( cd "${ROOT}/rh_submit" && cargo build --profile perf --features live >/dev/null 2>&1 ); rc=$?
[ "${rc}" -eq 101 ] && ok "perf+live: exit ${rc} (forbidden)" || bad "perf+live: exit ${rc}, expected 101"

echo "== SUMMARY failures=${FAIL}"
[ "${FAIL}" -eq 0 ]
