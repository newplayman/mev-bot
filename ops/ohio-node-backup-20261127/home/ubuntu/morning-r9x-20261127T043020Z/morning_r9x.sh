#!/bin/bash
# morning_r9x.sh -- pkg17 r9x (DRAFT; derived from morning_r9r_final.sh by tag/pin substitution + HEADLAG_HOLD args + hold/cap pin checks; NOT launch-ready: see OPEN_ITEMS_CN.md)
# (inherited text follows) pkg16b r9x one-shot user launch script (runs ON Ohio, as user ubuntu, in an interactive "ssh -t" session).
#
# THIS SCRIPT IS LAUNCHED BY THE USER PERSONALLY. It needs the Fable money gate AND the user's authorization words (quoted verbatim in chat).
# It is NOT a launch authorization and nothing in it permits the launch by itself. It starts a REAL-MONEY live run (live_start.sh) at step 5.
#
# Hard rules in this file: no rm, no mv-overwrite, no sed -i, no pkill/killall/kill -9, no reset, no overwrite of anything. Every write is create-only
# (noclobber) or append-only (state file). Nothing is ever deleted. Old ledgers are never touched. No key/secret text is in this file
# (the signer path is typed by the user inside live_prep.sh, hidden, never seen here). The only process signal it ever uses is "ps -p" (read-only).
#
# Package: pkg19-ca939f21  (RTAG r9x), installed at /data/eipd/live-r7usdg-pkg19-ca939f21 (scripts) and /data/eipd/pkg19-ca939f21 (package tree).
# Order of the steps follows GENESIS_R9N_CMDS_CN.txt: S, T, A0, (W), 0, A, 1, 2, 3, 4  then  5 live_start, 6 supervisor K12.
# r9x supervisor-failure rule (Fable ruling 20261121 sec.2.3 item 2): the evidence-gate release (DRILL_GATE_RELEASED) holds ONLY while the smoke segment (supervisor K12) is alive.
#   If the engine is up and the supervisor cannot be started / dies within the first ~15 s / refuses its args, or you press Ctrl-C between step 5 and a confirmed supervisor,
#   this script itself runs the package's own  live_stop.sh --tag TAG  (SIGTERM by pid, comm-checked, never kill -9) and prints that the release no longer holds and the engine is stopped.
#   It never leaves a bare engine running on purpose; if live_stop.sh itself fails it prints a loud banner with the exact command for you to run.
#
# Usage (live):  bash morning_r9x.sh --window-end YYYY-MM-DDTHH:MM:SSZ --B N [--hard-deadline YYYY-MM-DDTHH:MM:SSZ] [--kit DIR]
#   --window-end  exactly ONE UTC timestamp = the WINDOW_END of your authorization words; must be <= now + 48 h.
#   --B           submit budget for this launch (written to authority/submit-budget-r9x-1.env). Allowed 2..15 (= min(20 consec, 24 submits) - 5; live_prep re-checks it against the ledger).
#                 (pkg.env NEW_CAP_MAX_SUBMIT=24 is the authority cap, NOT B. v3: caps are fixed per launch (consec 20, submit 24), so the live_prep brake allows 2 <= B <= min(20,24) - 5 = 15 on a genesis ledger. live_start.sh takes only --tag; B reaches it through prep.env SUBMIT_BUDGET_THIS_LAUNCH.)
#   --hard-deadline  optional; default = --window-end. Needs now < HARD <= WINDOW_END. live_start stops the engine at min(prep DUR, WINDOW_END, HARD).
#   --kit DIR     where the supervisor K12 files live on Ohio (default: the directory of this script). Needs the 6 files pinned below.
#   --dry         print what WOULD run plus all read-only checks; runs NO live_* script, writes NOTHING (no state, no log dir, no authority file).
#   --list        show the state file and exit.
#   --allow-retry 4   (live only) after you read the step-4 log and confirmed the failed prep wrote no authority-live file: allow step 4 to run again once.
# Resume: run the SAME command again. Steps with DONE_<step> in $ROOT/run/morning_r9x.state are skipped; non-repeatable steps (genesis real, live_start, supervisor) first check
#   whether they already happened (file / pid file) and then REPORT instead of redoing.
# Exit codes: 0 ok | 2 bad args | 3 declined | 4 refused by the UTC date gate (live only; before anything is written) | 10+N failed at step number N (S=1 T=2 A0=3 W=4 0=5 A=6 1=7 2=8 3=9 4=10 5=11 6=12; preflight=10).
#
# INFERRED / UNPROVEN items are marked  !!INFERRED!!  below and listed in README_CN.md (section: unproven list).
set -u
set -o noclobber
umask 077

# ---------------------------------------------------------------- UTC date + pin-state gate (pkg16b r9x)
# This is the FIRST executable block: before it nothing is written, no process is started, no ssh/network is used.
# Why (derive_genesis.py _k2_gate, lines 249-267 of the pkg16 tree): derive compares the OLD ledger (r9p) spend of the CURRENT UTC day with pkg.env:
#   pin ON  = pkg.env has PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI=<wei>: derive demands old_daily_spent_today == <wei>. The value 52387558164000 is the r9p spend of UTC 2026-11-23, so it is true ONLY on 2026-11-23.
#           On 2026-11-24 the old spend is 0 != pin -> DERIVE_K2_DAY_EXPECT_MISMATCH.
#   pin OFF = key absent (package rebuilt with SAMEDAY_PIN=off): derive demands old_daily_spent_today == 0, true only from UTC 2026-11-24 00:00 (on 11-23 the old spend is > 0 -> DERIVE_K2_DAY).
# So there is no flag to edit: the switch IS the package build. This gate reads the installed pkg.env and checks today's UTC date against that pin state.
# Pin ON also needs the run (steps A..4 re-derive) to finish before UTC midnight: refused when less than GATE_PIN_MARGIN_S (5400 s = 90 min) are left in the UTC day.
# --dry and --list write nothing and start nothing: they are NOT refused; they print a loud WARNING instead.
# GATE_BEGIN
GATE_PIN_DAY=2026-11-23
GATE_OFF_MIN_DAY=2000-01-01   # pkg17: neutralised. Per-run cap (day_cap = total_cap): derive no longer needs old_daily_spent_today == 0, so there is no UTC-day wait
GATE_PIN_MARGIN_S=5400
GATE_PKGENV=/data/eipd/live-r7usdg-pkg19-ca939f21/pkg.env
date_gate() {  # $1 = UTC date YYYY-MM-DD ; $2 = pin state on|off ; $3 = seconds left in the UTC day ; rc 0 = allowed, rc 4 = refused (reason on stderr)
  local d=${1:-} ps=${2:-} left=${3:-}
  case "${d}" in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
    *) echo "REFUSED: cannot read the UTC date (got '${d}'). Nothing was written, nothing was started." >&2; return 4;;
  esac
  case "${ps}" in
    on)
      if [ "${d}" != "${GATE_PIN_DAY}" ]; then
        echo "REFUSED: pkg.env carries the same-day pin PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI, valid ONLY on UTC ${GATE_PIN_DAY}; today is ${d}. 此包带同日钉值，只能在 UTC ${GATE_PIN_DAY} 当天发；11-24 起须用 SAMEDAY_PIN=off 重建的包（不带钉值）。Nothing was written, nothing was started." >&2
        return 4
      fi
      case "${left}" in ''|*[!0-9]*) echo "REFUSED: cannot read the seconds left in the UTC day (got '${left}'). Nothing was written, nothing was started." >&2; return 4;; esac
      if [ "${left}" -lt "${GATE_PIN_MARGIN_S}" ]; then
        echo "REFUSED: only ${left} s left in UTC ${d}; the pinned package must finish steps A..4 before UTC midnight (need >= ${GATE_PIN_MARGIN_S} s). 离 UTC 24:00（北京 08:00）不足 90 分钟，钉值包不发；等 11-24 用关钉包。Nothing was written, nothing was started." >&2
        return 4
      fi;;
    off)
      if [ "$(( 10#${d//-/} ))" -lt "$(( 10#${GATE_OFF_MIN_DAY//-/} ))" ]; then
        echo "REFUSED: pkg.env has NO same-day pin, so derive needs old_daily_spent_today == 0, true only from UTC ${GATE_OFF_MIN_DAY} 00:00; today is ${d}. 此包不带同日钉值，须 UTC ${GATE_OFF_MIN_DAY} 00:00 之后（北京 8 点）才能发。Nothing was written, nothing was started." >&2
        return 4
      fi;;
    *) echo "REFUSED: cannot determine the pin state of ${GATE_PKGENV} (missing, unreadable or malformed PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI line). Nothing was written, nothing was started." >&2; return 4;;
  esac
  return 0
}
GATE_RO=0
for _ga in "$@"; do case "${_ga}" in --dry|--list) GATE_RO=1;; esac; done
GATE_PS=
if [ -r "${GATE_PKGENV}" ]; then
  _gk=$(grep -c '^PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI' "${GATE_PKGENV}" 2>/dev/null)
  _gw=$(grep -c '^PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI=[0-9][0-9]*$' "${GATE_PKGENV}" 2>/dev/null)
  if [ "${_gk}" = 1 ] && [ "${_gw}" = 1 ]; then GATE_PS=on; elif [ "${_gk}" = 0 ]; then GATE_PS=off; fi
fi
GATE_NOW=$(date -u '+%F %H %M %S' 2>/dev/null) || GATE_NOW=
GATE_DATE=; GATE_LEFT=; _gh=; _gm=; _gs=
read -r GATE_DATE _gh _gm _gs <<< "${GATE_NOW}"
case "${_gh}${_gm}${_gs}" in [0-9][0-9][0-9][0-9][0-9][0-9]) GATE_LEFT=$(( 86400 - (10#${_gh}*3600 + 10#${_gm}*60 + 10#${_gs}) ));; esac
if ! date_gate "${GATE_DATE}" "${GATE_PS}" "${GATE_LEFT}"; then
  if [ "${GATE_RO}" = 1 ]; then echo "WARNING (read-only --dry/--list continues; a live run would be REFUSED right now): the date/pin gate above failed." >&2
  else exit 4; fi
fi
# GATE_END

# ---------------------------------------------------------------- constants (package-bound)
RTAG=r9x
PKGTAG=pkg19-ca939f21
ROOT=/home/ubuntu/v5-v8b3-20261108
PKG=/data/eipd/${PKGTAG}
SC=/data/eipd/live-r7usdg-${PKGTAG}
SNAP_ROOT=/home/ubuntu/ledger-snaps
EXPECT_NONCE=226                      # K5: genesis must read latest == 226 (pkg19-b: r9w closed ledger; derive-pins.env NEW_GENESIS_NONCE=ONCHAIN_LATEST_NONCE=PENDING_NONCE=226, ONCHAIN_STATE=CLOSED branch C; GEN_EXPECT_NONCE of the derive output is cross-checked against it)
RPC_LOCAL=http://127.0.0.1:8547       # loopback node RPC (live_start.sh default RPC); no secret in it
SUP_CONSEC=20                         # == pkg.env NEW_CAP_CONSEC (v3: fixed 20 per launch, user decision 2026-11-25T16:56Z)
SUP_FAIL_WEI=525857900594000          # == pkg.env NEW_CAP_FAIL  (pkg19-b: derived from the r9w closed ledger)
HL_P50_MS=100; HL_WIN_S=300; HL_PAIR=0.85
HOLD_MAX_S=1800; HOLD_RECOVER_OK_S=300; PAUSED_UNKNOWN_TIMEOUT_S=960   # pkg17 fill-ins; chk lines below assert == pkg.env PIN_HOLD_MAX_S / PIN_HOLD_RECOVER_OK_S / PIN_PAUSED_UNKNOWN_TIMEOUT_S
DRAIN_MAX_S=1800
WIN_MAX_AHEAD_S=172800
EXPECT_USER=ubuntu
# pkg17: live_supervisor.sh is the pkg16b K12 supervisor + HEADLAG_HOLD (sentinel) + --paused-unknown-timeout-s; the 5 helpers are byte-identical to pkg16b.
# supervisor K12 kit pins (full sha256). live_supervisor.sh / ledger_pending.py / smoke_adapter.py / smoke_gate.py / sup_brake.py = p5a-pkg15-go-20261121T1300Z/k12/k11/ (K12, accept2/ACCEPT_K12_CN.md);
# headlag_check.py = unchanged since K9 (K10 kit p5a-relaunch-kit-v1-20261121T0302Z-K10; K12 did not touch it). live_supervisor.sh = 9c23c648... (kit files are byte-identical to the pkg15 kit-r9p files; shas recomputed for pkg16)
KIT_FILES="live_supervisor.sh headlag_check.py ledger_pending.py smoke_adapter.py smoke_gate.py sup_brake.py"
kit_pin() { case "$1" in
  live_supervisor.sh) echo ee0ac9ed923451b227c58e358a7cffc418dfdc9e3e13178d4222ef319620bc52;;
  headlag_check.py)   echo 0abe00543500c7c58a59326ec703b2521c29b3d20e5567c99e939a239c09ab01;;
  ledger_pending.py)  echo 22ae8a19907f1bbde0d850d2fd9fa080d264edc3cd9e05d2170adb8fe3fe1994;;
  smoke_adapter.py)   echo e94beee18ac1086084ff316ebd7c25fc4bfea4d12beb8bb9e094a32ed67aa132;;
  smoke_gate.py)      echo 4306ab20be1261562f399543a48f275ece66a9312b876ed4df668c3a685c3445;;
  sup_brake.py)       echo 5605ff70b9ff61c6eee28e89c7c376836e0bbe7db21d0ebabd315f513fb9cda7;;
  *) echo "";; esac; }

# ---------------------------------------------------------------- package pins (full sha256, computed with shasum/hashlib from the pkg16 files on the Mac)
# SC = /data/eipd/live-r7usdg-pkg19-ca939f21 (installed by upload_r7usdg.sh), PKG = /data/eipd/pkg19-ca939f21 (tree), BIN = /data/eipd/bin-pkg17-ca939f21 (upload_bindir_pkg16b.sh).
# pkg.env has TWO legal builds: pin ON (this build; same-day pin 52387558164000, UTC 2026-11-23 only) and pin OFF (rebuild with SAMEDAY_PIN=off, from UTC 2026-11-24).
# final: the OFF build now exists (P/final/pkg-OFF, SAMEDAY_PIN=off). ON/OFF differ ONLY in pkg.env and the 4 scripts that pin its sha (live_prep/live_start/live_status/live_stop): pinned as _ON/_OFF pairs below, selected by GATE_PS. Tree MANIFEST, derive-pins, live_check, v5_dryrun, bin files are identical in both packages.
PKGENV_SHA_ON=   # pkg17: there is no pin-ON build; empty => any pin-ON pkg.env fails closed
PKGENV_SHA_OFF=29110baf0238591991587294a49c6cff530893a08467d15fd15f37e9aa31217c
PIN_ON_WEI=52387558164000
PKGENV_SHA_PIN=; case "${GATE_PS:-}" in on) PKGENV_SHA_PIN=${PKGENV_SHA_ON};; off) PKGENV_SHA_PIN=${PKGENV_SHA_OFF};; esac
sc_pin_on() { case "$1" in
  live_prep.sh)    echo "";;
  live_start.sh)   echo "";;
  live_status.sh)  echo "";;
  live_stop.sh)    echo "";;
  live_check.sh)   echo "";;
  v5_dryrun_r4.sh) echo "";;
  *) echo "";; esac; }
sc_pin_off() { case "$1" in
  live_prep.sh)    echo c57b8d68cc26397a968d438cc094dacf5e1be7eb5e28197d9b98252e11e8ef87;;
  live_start.sh)   echo 6e722206afcab7d2a9e46b3ce7c03c74d3557737f2bdcc06702eb14c364a760e;;
  live_status.sh)  echo 92e09e9801d2219a1113f558abd6a0b6c5ea60477e5b3e69ce96d446f2be6829;;
  live_stop.sh)    echo c26a091491bb7d9bce7f3ed73e05335a50839ee25e2f62ac3718cf6f4df57c65;;
  live_check.sh)   echo b29fd56d7a6b7c26128f08dafb96d22554c9feb4117e2e7ad1d8d4d859739c8e;;
  v5_dryrun_r4.sh) echo 41c7df839e8a56518f6e5b44d41f46e62c0801e50a84bcdf34d40f9afa7b72cf;;
  *) echo "";; esac; }
sc_pin() { case "${GATE_PS:-}" in on) sc_pin_on "$1";; off) sc_pin_off "$1";; *) echo "";; esac; }
bin_pin() { case "$1" in
  g2-live-shadow.canon-pkg17) echo ca939f2162567335a28a50cd25b245f3fd8590f01630465d64dae6d1f22bd9a3;;
  pool_blacklist.json)        echo 8b912f7646a5017eb00ae67aa4b9c4a2ff2df74387c757921d0d6ff11b29925c;;
  dynamic_pools.json)         echo 362e96375b608a61d65ad79b5134d5fc732e382b2a96ed9b53aad01192762575;;
  *) echo "";; esac; }
TREE_MANIFEST_SHA=d2cd0c6b13a28efcbd8311b1bdaf3dfb981aa00ff121c9a28d6ca86c0cfab9e8       # ${PKG}/MANIFEST.txt (= P9_MANIFEST_SHA of upload_r7usdg.sh)
DERIVE_PINS_SHA=d9d619f903881598727b3dfead7ddd6fc6e48c329ae80c0f8bbae7b23c9c60ac         # ${PKG}/derive13/derive-pins.env (= pkg.env PIN_DERIVE_PINS_SHA)
BIN=/data/eipd/bin-pkg17-ca939f21

PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd) || HERE=.

# ---------------------------------------------------------------- args
WEND=; BUD=; HARD=; DRY=0; RETRY=; LISTONLY=0; KIT=
usage() {
  echo "usage: bash morning_r9x.sh --window-end YYYY-MM-DDTHH:MM:SSZ --B N [--hard-deadline TS] [--kit DIR] [--dry] [--list] [--allow-retry 4]" >&2
  [ $# -eq 0 ] || echo "ARGS: $*" >&2
  exit 2
}
while [ $# -gt 0 ]; do
  case "$1" in
    --window-end)    [ -z "${WEND}" ] || usage "--window-end given twice"; [ $# -ge 2 ] || usage "--window-end needs a value"; WEND=$2; shift 2;;
    --B)             [ -z "${BUD}" ] || usage "--B given twice"; [ $# -ge 2 ] || usage "--B needs a value"; BUD=$2; shift 2;;
    --hard-deadline) [ -z "${HARD}" ] || usage "--hard-deadline given twice"; [ $# -ge 2 ] || usage "--hard-deadline needs a value"; HARD=$2; shift 2;;
    --kit)           [ $# -ge 2 ] || usage "--kit needs a value"; KIT=$2; shift 2;;
    --allow-retry)   [ $# -ge 2 ] || usage "--allow-retry needs a value"; RETRY=$2; shift 2;;
    --dry)  DRY=1; shift;;
    --list) LISTONLY=1; shift;;
    *) usage "unknown argument $1";;
  esac
done

# test-only overrides: honored ONLY with --dry (a stub ROOT on d3 / Mac); refused otherwise
if [ -n "${M9_ROOT-}${M9_PKG-}${M9_SC-}${M9_SNAP-}${M9_USER-}" ]; then
  [ "${DRY}" = 1 ] || usage "M9_* overrides exist only with --dry"
  ROOT=${M9_ROOT:-${ROOT}}; PKG=${M9_PKG:-${PKG}}; SC=${M9_SC:-${SC}}; SNAP_ROOT=${M9_SNAP:-${SNAP_ROOT}}; EXPECT_USER=${M9_USER:-${EXPECT_USER}}
fi
[ -n "${KIT}" ] || KIT=${HERE}
case "${ROOT}${PKG}${SC}${SNAP_ROOT}${KIT}" in *[!A-Za-z0-9_./:@,=+-]*) usage "path charset (only A-Za-z0-9 _ . / : @ , = + -)";; esac
STATE=${ROOT}/run/morning_r9x.state

utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }
STEPID=--; STEPN=0; LOGD=; MASTER=
say() { local s; s="$(utc) [${STEPID}] $*"; echo "${s}"; if [ -n "${MASTER}" ]; then echo "${s}" >> "${MASTER}"; fi; }
state_has() { [ -f "${STATE}" ] && grep -qx "$1" "${STATE}"; }
state_val() { [ -f "${STATE}" ] || return 0; grep "^VAL_$1=" "${STATE}" | tail -n 1 | cut -d= -f2-; }
state_add() { if [ "${DRY}" = 1 ]; then say "DRY: would append to state: $1"; return 0; fi; echo "$1" >> "${STATE}"; }
done_list() { if [ -f "${STATE}" ]; then grep '^DONE_' "${STATE}" | tr '\n' ' '; else echo "(no state file)"; fi; }
die() { local rc=$1; shift; say "FAIL: $*"; say "COMPLETED STEPS SO FAR (state): $(done_list)"; say "Nothing was deleted or restarted. Re-run the same command to resume after the cause is fixed (or hand the output to the advisor)."; exit "${rc}"; }
fail() { die $((10 + STEPN)) "$@"; }   # failure of the current step
# WOULD(): in --dry a failed check is printed and the run continues; live: stop
chk() { # chk "description" command...  (command rc 0 = pass)
  local d=$1; shift
  if "$@" >/dev/null 2>&1; then say "CHECK PASS: ${d}"; return 0; fi
  if [ "${DRY}" = 1 ]; then say "CHECK WOULD-FAIL (dry, continuing): ${d}"; return 0; fi
  fail "CHECK FAILED: ${d}"
}
# r9x: engine up but supervisor not confirmed => never leave a bare engine. NAKED=1 from the end of step 5 until the supervisor is confirmed alive (step 6).
NAKED=0
sup_stop_engine() {  # $1 = TAG, $2 = why. Runs the package's OWN live_stop.sh (SIGTERM by pid, comm-checked, no kill -9, nothing deleted). rc 0 = engine stopped, 1 = live_stop failed.
  local tag=$1 why=$2 rc=0
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN (only if the supervisor were not confirmed: ${why}): ( cd / && bash ${SC}/live_stop.sh --tag ${tag} )"; return 0; fi
  NAKED=0
  say "SUPERVISOR_NOT_CONFIRMED: ${why}"
  if [ -z "${tag}" ]; then
    echo "!!!!!!!!!!!! NO TAG KNOWN: cannot run live_stop.sh. If g2-live-shadow is running, stop it yourself:  bash ${SC}/live_stop.sh --tag <TAG from ${STATE}> !!!!!!!!!!!!"
    say "SUP_FAIL_STOP_INCOMPLETE no-tag"; return 1
  fi
  say "证据闸放行只在冒烟段在时成立；supervisor 不在，现在停引擎: bash ${SC}/live_stop.sh --tag ${tag}  (SIGTERM by pid, comm-checked; no kill -9)"
  state_add "STARTED_SUP_FAIL_STOP"
  ( cd / && bash "${SC}/live_stop.sh" --tag "${tag}" ) 2>&1 | tee "${LOGD}/6_sup_fail_live_stop.log"; rc=${PIPESTATUS[0]}
  case "${rc}" in
    0|20)
      say "证据闸放行只在冒烟段在时成立，已停 (live_stop.sh rc=${rc}; rc 20 = stopped but the stop-time ledger snapshot is missing: tell the advisor)"
      state_add "SUP_FAIL_STOPPED"; return 0;;
    *)
      echo "!!!!!!!!!!!! live_stop.sh rc=${rc}: THE ENGINE MAY STILL BE RUNNING WITHOUT A SUPERVISOR. Read the last STOP_AT line above, then run yourself:  bash ${SC}/live_stop.sh --tag ${tag} !!!!!!!!!!!!"
      say "SUP_FAIL_STOP_INCOMPLETE rc=${rc}"; state_add "SUP_FAIL_STOP_INCOMPLETE"; return 1;;
  esac
}
sup_fail() {  # $1 = TAG, $2 = why: stop the engine, then fail the step (exit code 10+STEPN)
  sup_stop_engine "$1" "$2" || true
  fail "$2"
}
on_int() {
  echo; echo "INTERRUPTED (Ctrl-C). Completed: $(done_list)"
  if [ "${NAKED}" = 1 ] && [ "${DRY}" = 0 ]; then
    echo "Engine is up and the supervisor is not confirmed: stopping the engine with live_stop.sh (do NOT press Ctrl-C again)."
    sup_stop_engine "$(state_val TAG)" "Ctrl-C before the supervisor was confirmed" || true
  else echo "Nothing was killed or deleted by this script. Re-run the same command to resume."; fi
  exit 130
}
trap on_int INT

ts_epoch() { python3 -I -B -c 'import sys,calendar,time; print(calendar.timegm(time.strptime(sys.argv[1],"%Y-%m-%dT%H:%M:%SZ")))' "$1"; }
is_ts() { case "$1" in 20[0-9][0-9]-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-5][0-9]Z) return 0;; esac; return 1; }
sha_of() { sha256sum "$1" 2>/dev/null | cut -c1-64 || shasum -a 256 "$1" | cut -c1-64; }
ps_line() { ps -o pid=,etimes=,comm= -p "$1" 2>/dev/null || ps -o pid=,comm= -p "$1" 2>/dev/null; }   # pid/etimes/comm only (never full command lines)
have_tty() { ( : </dev/tty ) 2>/dev/null; }

# ---------------------------------------------------------------- argument validation (before anything else)
[ "${LISTONLY}" = 1 ] && { if [ -f "${STATE}" ]; then cat "${STATE}"; else echo "no state file ${STATE}"; fi; exit 0; }
if [ -n "${RETRY}" ]; then
  [ "${RETRY}" = 4 ] || usage "--allow-retry accepts only 4"
  [ "${DRY}" = 0 ] || usage "--allow-retry is live only"
  state_has STARTED_4 || usage "step 4 has no STARTED_4 marker; nothing to retry"
  echo "RETRY_OK_4 utc=$(utc)" >> "${STATE}" && echo "retry for step 4 allowed once (state line appended, nothing deleted)"; exit 0
fi
[ -n "${WEND}" ] && [ -n "${BUD}" ] || usage "--window-end and --B are required"
is_ts "${WEND}" || usage "--window-end must be exactly one timestamp YYYY-MM-DDTHH:MM:SSZ (got '${WEND}')"
[ -n "${HARD}" ] || HARD=${WEND}
is_ts "${HARD}" || usage "--hard-deadline must be YYYY-MM-DDTHH:MM:SSZ"
case "${BUD}" in [2-9]|1[0-5]) ;; *) usage "--B must be an integer 2..15 (got '${BUD}')";; esac
WEND_E=$(ts_epoch "${WEND}") || usage "cannot parse --window-end"
HARD_E=$(ts_epoch "${HARD}") || usage "cannot parse --hard-deadline"
NOW_E=$(date -u +%s)
[ "${HARD_E}" -le "${WEND_E}" ] || usage "HARD_DEADLINE ${HARD} is later than WINDOW_END ${WEND}"
[ "${HARD_E}" -gt "${NOW_E}" ] || usage "HARD_DEADLINE ${HARD} is not in the future (now $(utc))"
[ "${WEND_E}" -le $((NOW_E + WIN_MAX_AHEAD_S)) ] || usage "WINDOW_END ${WEND} is more than 48 h after now ($(utc))"
[ "$((HARD_E - NOW_E))" -ge 5400 ] || usage "less than 90 min to HARD_DEADLINE: live_start needs >= 3600 s of run time after the prep steps"
SUP_WEND_E=${WEND_E}

# ---------------------------------------------------------------- expected authorization-words formats (echoed to the user; same rules live_prep.sh enforces)
print_words_format() {
cat <<MSG
------------------------------------------------------------------------------
EXPECTED FORMAT of the words you paste (live_prep.sh B1w / B4a rules; paste, newline, Ctrl-D):
 [B1w window words] your own chat words that extend the authority window:
   - contain EXACTLY ONE UTC timestamp YYYY-MM-DDTHH:MM:SSZ, and it must equal  ${WEND}  (the --window-end you gave)
   - not empty, not just yes/y, no placeholder text (the Chinese word for 'user fills'), <= 4096 bytes
   - stored create-only as ${ROOT}/authority/window-words-${RTAG}.txt (a second paste is never needed; a stored file is re-parsed, not rewritten)
 [B4a run words, asked inside live_prep --stage full] your own chat words that authorize the run:
   - not empty, not just yes/y, no placeholder text; its sha256 must DIFFER from ${ROOT}/authority/user-words.txt
 [signer path, asked inside live_prep --stage full] path of your signer file, typed hidden (not echoed): mode 600, owner ubuntu, 1..256 bytes, not a symlink
------------------------------------------------------------------------------
MSG
}

IFS= read -r -d '' PYW <<'PYEOF' || true
import re, sys
const = sys.argv[1]
t = sys.stdin.buffer.read().decode("utf-8", "replace")
low = re.sub(r"\s", "", t).lower()
def bad(m):
    print("WORDS_BAD " + m); sys.exit(1)
if low in ("", "yes", "y"): bad("empty or only yes/y")
if "\u7528\u6237\u586b" in t: bad("placeholder text")
if len(t.encode("utf-8")) > 4096: bad("longer than 4096 bytes")
found = sorted(set(re.findall(r"(?<![0-9A-Za-z])[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z(?![0-9A-Za-z])", t)))
if len(found) != 1: bad("need exactly one distinct UTC timestamp, found %r" % (found,))
if found[0] != const: bad("timestamp %s != --window-end %s" % (found[0], const))
print("WORDS_OK window_end=" + found[0])
PYEOF

IFS= read -r -d '' PYG <<'PYEOF' || true
import json, os, sys
want_nonce = int(sys.argv[2]); f = open(sys.argv[1], "rb").read().decode("utf-8", "replace")
js = None
for ln in f.splitlines():
    s = ln.strip()
    if s.startswith("{") and s.endswith("}"):
        try: js = json.loads(s)
        except Exception: pass
if js is None: print("GEN_BAD no JSON line"); sys.exit(1)
if js.get("status") != "WRITTEN": print("GEN_BAD status=%r (want WRITTEN)" % js.get("status")); sys.exit(1)
if int(js.get("next_nonce", -1)) != want_nonce: print("GEN_BAD next_nonce=%r != %d" % (js.get("next_nonce"), want_nonce)); sys.exit(1)
sn = js.get("snapshot")
if not sn or not os.path.exists(sn): print("GEN_BAD snapshot path missing/absent: %r" % (sn,)); sys.exit(1)
print("GEN_OK status=WRITTEN next_nonce=%d snapshot=%s event_sha256=%s" % (want_nonce, sn, js.get("event_sha256")))
PYEOF

# ---------------------------------------------------------------- preflight (read-only; always runs)
preflight() {
  STEPID=P; STEPN=0
  say "morning_r9x start dry=${DRY} pkg=${PKGTAG} rtag=${RTAG} window_end=${WEND} hard=${HARD} B=${BUD} kit=${KIT} root=${ROOT}"
  say "self sha256=$(sha_of "$0" | cut -c1-16) now=$(utc)"
  chk "running as user ${EXPECT_USER}" test "$(id -un)" = "${EXPECT_USER}"
  chk "python3 present" command -v python3
  chk "setsid present" command -v setsid
  chk "sudo -n works (live_start.sh starts the probe via sudo -n)" sudo -n true
  [ "${DRY}" = 1 ] || have_tty || fail "no controlling terminal: run inside an interactive session (ssh -t); live_prep needs /dev/tty for the pastes and the hidden signer path"
  chk "ROOT dir exists: ${ROOT}" test -d "${ROOT}"
  chk "ROOT/run exists" test -d "${ROOT}/run"
  chk "ROOT/authority exists" test -d "${ROOT}/authority"
  chk "SC dir exists: ${SC}" test -d "${SC}"
  chk "PKG dir exists: ${PKG}" test -d "${PKG}"
  local f
  for f in live_prep.sh live_start.sh live_status.sh live_stop.sh pkg.env; do chk "SC/${f} present" test -f "${SC}/${f}"; done
  chk "PKG/tools/gen_v5_genesis.py present" test -f "${PKG}/tools/gen_v5_genesis.py"
  chk "PKG/python/ledger_snap.py present" test -f "${PKG}/python/ledger_snap.py"
  chk "PKG/derive13/derive-pins.env present" test -f "${PKG}/derive13/derive-pins.env"
  chk "pkg.env RTAG=${RTAG}" grep -qx "RTAG=${RTAG}" "${SC}/pkg.env"
  chk "pkg.env PKGTAG=${PKGTAG}" grep -qx "PKGTAG=${PKGTAG}" "${SC}/pkg.env"
  chk "pkg.env LEDGER_MODE=genesis" grep -qx "LEDGER_MODE=genesis" "${SC}/pkg.env"
  chk "pkg.env NEW_CAP_CONSEC=${SUP_CONSEC} (== SUP_BRAKE consec)" grep -qx "NEW_CAP_CONSEC=${SUP_CONSEC}" "${SC}/pkg.env"
  chk "pkg.env NEW_CAP_FAIL=${SUP_FAIL_WEI} (== SUP_BRAKE fail cap wei)" grep -qx "NEW_CAP_FAIL=${SUP_FAIL_WEI}" "${SC}/pkg.env"
  chk "pkg.env NEW_CAP_MAX_SUBMIT=24 (authority cap; B=${BUD} is separate and must be <= 15)" grep -qx "NEW_CAP_MAX_SUBMIT=24" "${SC}/pkg.env"
  chk "pkg.env PIN_HOLD_MAX_S=${HOLD_MAX_S} (== supervisor --hold-max-s)" grep -qx "PIN_HOLD_MAX_S=${HOLD_MAX_S}" "${SC}/pkg.env"
  chk "pkg.env PIN_HOLD_RECOVER_OK_S=${HOLD_RECOVER_OK_S} (== supervisor --hold-recover-ok-s)" grep -qx "PIN_HOLD_RECOVER_OK_S=${HOLD_RECOVER_OK_S}" "${SC}/pkg.env"
  chk "pkg.env PIN_PAUSED_UNKNOWN_TIMEOUT_S=${PAUSED_UNKNOWN_TIMEOUT_S} (== supervisor --paused-unknown-timeout-s)" grep -qx "PIN_PAUSED_UNKNOWN_TIMEOUT_S=${PAUSED_UNKNOWN_TIMEOUT_S}" "${SC}/pkg.env"
  chk "pkg.env per-run cap: NEW_CAP_DAY == NEW_CAP_TOTAL" test "$(grep -c '^NEW_CAP_DAY=' "${SC}/pkg.env")" = 1 -a "$(grep '^NEW_CAP_DAY=' "${SC}/pkg.env" | cut -d= -f2)" = "$(grep '^NEW_CAP_TOTAL=' "${SC}/pkg.env" | cut -d= -f2)"
  chk "live_start.sh issuer argv carries the sentinel path the supervisor will create (${ROOT}/run/w<TAG>/HEADLAG_HOLD)" grep -qF -e '--hold-sentinel "$ROOT/run/w$TAG/HEADLAG_HOLD" \' "${SC}/live_start.sh"
  chk "pins provenance is ohio (not standin)" grep -qx "PINS_PROVENANCE=ohio" "${PKG}/derive13/derive-pins.env"
  chk "derive-pins ONCHAIN_STATE=CLOSED (branch C)" grep -qx "ONCHAIN_STATE=CLOSED" "${PKG}/derive13/derive-pins.env"
  chk "derive-pins NEW_GENESIS_NONCE=${EXPECT_NONCE}" grep -qx "NEW_GENESIS_NONCE=${EXPECT_NONCE}" "${PKG}/derive13/derive-pins.env"
  chk "derive-pins.env sha256 == pin $(printf '%s' "${DERIVE_PINS_SHA}" | cut -c1-8)" test "$(sha_of "${PKG}/derive13/derive-pins.env")" = "${DERIVE_PINS_SHA}"
  chk "tree MANIFEST.txt sha256 == pin $(printf '%s' "${TREE_MANIFEST_SHA}" | cut -c1-8)" test "$(sha_of "${PKG}/MANIFEST.txt")" = "${TREE_MANIFEST_SHA}"
  say "pin state of the installed pkg.env: ${GATE_PS:-UNKNOWN} (on = same-day pin, UTC ${GATE_PIN_DAY} only; off = no pin, from UTC ${GATE_OFF_MIN_DAY})"
  case "${GATE_PS:-}" in
    on)  chk "pkg.env PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI=${PIN_ON_WEI}" grep -qx "PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI=${PIN_ON_WEI}" "${SC}/pkg.env";;
    off) chk "pkg.env has NO PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI line" test "$(grep -c '^PIN_EXPECT_OLD_DAILY_SPENT_TODAY_WEI' "${SC}/pkg.env")" = 0;;
    *)   chk "pkg.env pin state readable" false;;
  esac
  chk "pkg.env sha256 == pin for pin state '${GATE_PS:-?}' (ON/OFF pair)" test -n "${PKGENV_SHA_PIN}" -a "$(sha_of "${SC}/pkg.env")" = "${PKGENV_SHA_PIN}"
  for f in live_prep.sh live_start.sh live_status.sh live_stop.sh live_check.sh v5_dryrun_r4.sh; do
    chk "SC/${f} sha256 == pin $(sc_pin "${f}" | cut -c1-8)" test "$(sha_of "${SC}/${f}")" = "$(sc_pin "${f}")"
  done
  for f in g2-live-shadow.canon-pkg17 pool_blacklist.json dynamic_pools.json; do
    chk "BIN/${f} sha256 == pin $(bin_pin "${f}" | cut -c1-8)" test "$(sha_of "${BIN}/${f}")" = "$(bin_pin "${f}")"
  done
  for f in ${KIT_FILES}; do
    chk "kit file ${f} present in ${KIT}" test -f "${KIT}/${f}"
    if [ -f "${KIT}/${f}" ]; then
      chk "kit file ${f} sha256 == pin $(kit_pin "${f}" | cut -c1-8)" test "$(sha_of "${KIT}/${f}")" = "$(kit_pin "${f}")"
    fi
  done
  [ -f "${KIT}/live_supervisor.sh" ] && chk "bash -n live_supervisor.sh" bash -n "${KIT}/live_supervisor.sh"
  # launch-once guard: no engine of ours may already be running before the launch step is done
  if ! state_has DONE_5 && ! state_has STARTED_5; then
    local eng; eng=$(ps -eo pid=,etimes=,comm= 2>/dev/null | grep -E ' g2-live-shadow' | head -n 5)
    if [ -n "${eng}" ]; then
      say "an engine process is running (pid etimes comm): ${eng}"
      [ "${DRY}" = 1 ] && say "CHECK WOULD-FAIL (dry): engine running while this package is not launched" || fail "g2-live-shadow is running but this script has not launched pkg ${PKGTAG} (DERIVE_ENGINE_RUNNING-type stop). Stop only your own PIDs, then re-run."
    else say "CHECK PASS: no g2-live-shadow process running"; fi
  fi
  # pre-existing artifacts of this package without state: reported (the steps' own already-happened guards decide)
  for f in "${ROOT}/authority/window-${RTAG}.env" "${ROOT}/authority/authority-ro-${RTAG}.json" "${ROOT}/ledger/ext-ledger-${PKGTAG}.jsonl" "${ROOT}/authority/authority-live-${RTAG}.json"; do
    [ -e "${f}" ] && say "NOTE existing artifact: ${f}  (state: $(done_list))"
  done
  say "PREFLIGHT_DONE"
}

# ---------------------------------------------------------------- steps
UDG=${ROOT}/ledger/usdg-day-ledger.jsonl
NEWLED=${ROOT}/ledger/ext-ledger-${PKGTAG}.jsonl
WINENV=${ROOT}/authority/window-${RTAG}.env
BUDENV=${ROOT}/authority/submit-budget-${RTAG}-1.env
WORDS=${ROOT}/authority/window-words-${RTAG}.txt
AUTHRO=${ROOT}/authority/authority-ro-${RTAG}.json

# run a command, log to file, show output. dry: print only. usage: runlog LOGFILE cmd...
runlog() {
  local lf=$1; shift
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: $*"; return 0; fi
  "$@" 2>&1 | tee "${lf}"; return "${PIPESTATUS[0]}"
}

s_S() {  # S: snapshot dir check (read-only; the host sheet created it; this script never creates it)
  chk "SNAP_ROOT is '700 ${EXPECT_USER} directory'" test "$(stat -c '%a %U %F' "${SNAP_ROOT}" 2>/dev/null)" = "700 ${EXPECT_USER} directory"
  chk "readlink -f SNAP_ROOT == ${SNAP_ROOT}" test "$(readlink -f "${SNAP_ROOT}" 2>/dev/null)" = "${SNAP_ROOT}"
  local d1 d2; d1=$(stat -c %d /data 2>/dev/null); d2=$(stat -c %d "${SNAP_ROOT}" 2>/dev/null)
  say "device numbers /data=${d1:-?} SNAP_ROOT=${d2:-?}"
  chk "SNAP_ROOT on a different device than /data" test -n "${d1}" -a -n "${d2}" -a "${d1}" != "${d2}"
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: python3 -I -B ${PKG}/python/ledger_snap.py root-check --snap-root ${SNAP_ROOT}"; return 0; fi
  runlog "${LOGD}/S_rootcheck.log" python3 -I -B "${PKG}/python/ledger_snap.py" root-check --snap-root "${SNAP_ROOT}" || fail "ledger_snap root-check failed"
  say "S_OK"
}

s_T() {  # T: UTC date gate
  local d; d=$(date -u +%F); say "date -u = $(utc)"
  case "${d}" in 2026-11-1[0-8]|2026-11-0*|2026-10-*) fail "UTC date ${d} is before 2026-11-19 (old ledger spent on 11-18: derive would stop DERIVE_K2_DAY). Wait for UTC 2026-11-19 or later.";; esac
  say "T_OK date ${d} >= 2026-11-19"
}

# create-only write of a file with exact content; same content already there => reuse; different => stop. usage: create_exact FILE CONTENT_WITH_NEWLINE
create_exact() {
  local f=$1 want=$2 got
  if [ -e "${f}" ]; then
    got=$(cat "${f}"; echo x); got=${got%x}
    if [ "${got}" = "${want}" ]; then say "already present with IDENTICAL content, reused: ${f} sha256=$(sha_of "${f}")"; return 0; fi
    say "EXISTS WITH DIFFERENT CONTENT: ${f}"; say "--- existing ---"; printf '%s' "${got}"; say "--- wanted ---"; printf '%s' "${want}"
    fail "${f} exists with different content. It may not be changed or deleted (window/budget files are bound to the derived authority): hand to the advisor; a new RTAG package is the only recovery."
  fi
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-CREATE (noclobber, 0600): ${f}"; printf '%s' "${want}" | sed 's/^/    | /'; return 0; fi
  ( set -o noclobber; printf '%s' "${want}" > "${f}" ) || fail "cannot create ${f} (noclobber)"
  say "created ${f} sha256=$(sha_of "${f}") size=$(wc -c < "${f}" | tr -d ' ')"
}

s_A0() {  # A0: window.env + submit budget (create-only; sentinel keeps trailing newlines)
  local w b
  w=$(printf 'WINDOW_END=%s\nHARD_DEADLINE=%s\nx' "${WEND}" "${HARD}"); w=${w%x}
  b=$(printf 'SUBMIT_BUDGET_THIS_LAUNCH=%s\nx' "${BUD}"); b=${b%x}
  # only submit-budget-r9x-1.env may exist (live_prep picks the largest n; a .claimed marker means it was already used)
  local extra; extra=$(ls "${ROOT}/authority/" 2>/dev/null | grep -E "^submit-budget-${RTAG}[-.]" | grep -vx "submit-budget-${RTAG}-1.env")
  if [ -n "${extra}" ]; then
    say "other budget files present: ${extra}"
    if state_has DONE_4; then say "(step 4 is done; marker files expected)"; else fail "unexpected submit-budget-${RTAG}-* files (e.g. .claimed = already used): hand to the advisor"; fi
  fi
  create_exact "${WINENV}" "${w}"
  create_exact "${BUDENV}" "${b}"
  chk "window env size <= 256 bytes" test "$(wc -c < "${WINENV}" 2>/dev/null | tr -d ' ')" -le 256
  [ "${DRY}" = 1 ] || { say "window env now:"; cat "${WINENV}"; say "budget env now:"; cat "${BUDENV}"; }
  say "A0_OK (window and B are now bound to this derivation; a mistake means a new RTAG package, not an edit)"
}

s_W() {  # W: B1w words, validated here, stored create-only exactly as live_prep would (it then re-parses instead of asking again)
  print_words_format
  if [ -e "${WORDS}" ]; then
    say "words file exists (a previous attempt stored it): validating, not rewriting: sha256=$(sha_of "${WORDS}")"
    python3 -I -B -c "${PYW}" "${WEND}" < "${WORDS}" || fail "stored words ${WORDS} do not satisfy the format for --window-end ${WEND} (do not edit; a different window needs a new RTAG package)"
    say "W_OK (reused)"; return 0
  fi
  if [ "${DRY}" = 1 ]; then say "DRY: would read your words from /dev/tty (Ctrl-D), validate with the rules above, then create ${WORDS}"; return 0; fi
  have_tty || fail "no /dev/tty"
  echo "Paste YOUR OWN window words now (must contain exactly one timestamp == ${WEND}), newline, then Ctrl-D:" >&2
  local txt; txt=$(cat </dev/tty)
  printf '%s\n' "${txt}" | python3 -I -B -c "${PYW}" "${WEND}" || fail "pasted words rejected (see WORDS_BAD above); nothing was written"
  ( set -o noclobber; printf '%s\n' "${txt}" > "${WORDS}" ) || fail "cannot create ${WORDS} (exists? noclobber)"
  say "W_OK stored ${WORDS} sha256=$(sha_of "${WORDS}")"
}

pin() { grep "^$1=" "${PKG}/derive13/derive-pins.env" 2>/dev/null | head -n 1 | cut -d= -f2-; }
s_0() {  # 0: USDG ledger first snapshot
  local ps pz pr ls lz lr
  ps=$(pin USDG_LEDGER_SHA256); pz=$(pin USDG_LEDGER_SIZE); pr=$(pin USDG_LEDGER_ROWS)
  ls=$(sha_of "${UDG}"); lz=$(stat -c %s "${UDG}" 2>/dev/null); lr=$(wc -l < "${UDG}" 2>/dev/null | tr -d ' ')
  say "usdg ledger now sha256=${ls:-?} size=${lz:-?} rows=${lr:-?} ; pins sha256=${ps:-?} size=${pz:-?} rows=${pr:-?}"
  chk "usdg ledger sha256 == derive-pins USDG_LEDGER_SHA256" test -n "${ps}" -a "${ls}" = "${ps}"
  chk "usdg ledger size == pin" test -n "${pz}" -a "${lz}" = "${pz}"
  chk "usdg ledger rows == pin" test -n "${pr}" -a "${lr}" = "${pr}"
  # already happened?  (check = read-only prefix check of an existing snapshot)
  if [ "${DRY}" = 0 ] && python3 -I -B "${PKG}/python/ledger_snap.py" check --snap-root "${SNAP_ROOT}" --ledger "${UDG}" > "${LOGD}/0_precheck.log" 2>&1; then
    say "a matching snapshot of the USDG ledger ALREADY exists (not redone): $(grep -h '^PFX_OK' "${LOGD}/0_precheck.log" | cut -c1-200)"; say "0_OK (already happened)"; return 0
  fi
  runlog "${LOGD}/0_snap.log" python3 -I -B "${PKG}/python/ledger_snap.py" write --snap-root "${SNAP_ROOT}" --reason genesis-usdg --ledger "${UDG}" || fail "ledger_snap write failed"
  if [ "${DRY}" = 0 ]; then grep -q "^SNAP_OK ledger=${UDG}" "${LOGD}/0_snap.log" || fail "expected line 'SNAP_OK ledger=${UDG}' missing"; fi
  say "0_OK"
}

s_A() {  # A: derive
  local out=${LOGD}/A_derive.log
  say "NOTE: if this stops with DERIVE_K2_DAY / DERIVE_ENGINE_RUNNING / DERIVE_CHAIN_* / DERIVE_BRANCH_B1_REBUILD, that is the documented stop: nothing is deleted; hand the output to the advisor"
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: (cd / && bash ${SC}/live_prep.sh --stage derive --window-end ${WEND})  -> expects PKGENV_OK WINENV_OK WINDOW_WORDS_OK B1N_BRANCH_OK DERIVE_CAPS_COMPUTED C8_MATCH_OK CAPS_ENV_EQUAL DERIVE_OK|DERIVE_ALREADY_OK STAGE_A_DONE AUTH_RO_SHA256=<64hex>"; return 0; fi
  ( cd / && bash "${SC}/live_prep.sh" --stage derive --window-end "${WEND}" ) 2>&1 | tee "${out}"; local rc=${PIPESTATUS[0]}
  [ "${rc}" = 0 ] || fail "live_prep --stage derive rc=${rc}; last STOP line: $(grep -h 'STOP_AT=' "${out}" | tail -n 1)"
  local m
  for m in PKGENV_OK WINENV_OK WINDOW_WORDS_OK B1N_BRANCH_OK DERIVE_CAPS_COMPUTED C8_MATCH_OK CAPS_ENV_EQUAL; do
    grep -q "${m}" "${out}" || fail "expected marker ${m} missing in derive output"
  done
  grep -Eq 'DERIVE_OK|DERIVE_ALREADY_OK' "${out}" || fail "expected marker DERIVE_OK / DERIVE_ALREADY_OK missing"
  local sha; sha=$(grep -h '^STAGE_A_DONE AUTH_RO_SHA256=' "${out}" | tail -n 1 | sed 's/.*=//')
  case "${sha}" in [0-9a-f]*) [ "${#sha}" = 64 ] || fail "STAGE_A_DONE sha not 64 hex";; *) fail "no 'STAGE_A_DONE AUTH_RO_SHA256=' line";; esac
  chk "authority-ro-${RTAG}.json exists" test -f "${AUTHRO}"
  chk "authority-ro sha256 == STAGE_A_DONE value" test "$(sha_of "${AUTHRO}")" = "${sha}"
  state_add "VAL_AUTH_RO_SHA256=${sha}"
  local gn; gn=$(grep -ho 'GEN_EXPECT_NONCE=[0-9]*' "${out}" | tail -n 1 | sed 's/.*=//')
  if [ -n "${gn}" ]; then
    [ "${gn}" = "${EXPECT_NONCE}" ] || fail "derive GEN_EXPECT_NONCE=${gn} != ${EXPECT_NONCE}: do not run genesis; hand to the advisor and the user (an unknown tx from the main address?)"
    say "GEN_EXPECT_NONCE=${gn} (== ${EXPECT_NONCE})"
  else say "WARN no GEN_EXPECT_NONCE line in derive output (DERIVE_ALREADY_OK rerun?); using the constant ${EXPECT_NONCE} per the task and genesis dry-run's own K5 check"; fi
  say "A_OK AUTH_RO_SHA256=${sha}"
}

gen_args() { echo "--authority ${AUTHRO} --expect-nonce ${EXPECT_NONCE} --python-root ${PKG}/python --rpc-url ${RPC_LOCAL}"; }
s_1() {  # 1: genesis dry-run (reads 3 latest values; writes nothing)
  if [ -e "${NEWLED}" ]; then say "new genesis ledger ALREADY EXISTS (${NEWLED}): genesis dry-run skipped; step 2 will verify and report"; return 0; fi
  local out=${LOGD}/1_gendry.log
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: python3 -I -B ${PKG}/tools/gen_v5_genesis.py $(gen_args) --dry-run   -> expects ledger==${NEWLED} and next_nonce==${EXPECT_NONCE}"; return 0; fi
  # shellcheck disable=SC2046
  python3 -I -B "${PKG}/tools/gen_v5_genesis.py" $(gen_args) --dry-run 2>&1 | tee "${out}"; local rc=${PIPESTATUS[0]}
  [ "${rc}" = 0 ] || fail "genesis dry-run rc=${rc}"
  grep -Fq "${NEWLED}" "${out}" || fail "dry-run output does not show the ledger path ${NEWLED}"
  grep -Eq "\"?next_nonce\"?[:= ]+ *${EXPECT_NONCE}([^0-9]|$)" "${out}" || fail "dry-run next_nonce != ${EXPECT_NONCE}: do NOT run step 2; hand to the advisor and the user (main address sent a tx we do not know?)"
  say "1_OK genesis dry-run shows ledger path and next_nonce=${EXPECT_NONCE}"
}

s_2() {  # 2: genesis real (NOT repeatable): check whether it already happened first
  local out=${LOGD}/2_genreal.log
  if [ -e "${NEWLED}" ]; then
    say "ALREADY HAPPENED: ${NEWLED} exists: $(ls -l "${NEWLED}" | cut -c1-120); NOT redone"
    local rows; rows=$(wc -l < "${NEWLED}" | tr -d ' ')
    [ "${rows}" = 1 ] || fail "existing genesis ledger has ${rows} lines (want exactly 1 genesis row): hand to the advisor, do not touch it"
    python3 -I -B "${PKG}/python/ledger_snap.py" check --snap-root "${SNAP_ROOT}" --ledger "${NEWLED}" > "${LOGD}/2_existing_snapcheck.log" 2>&1 || fail "existing genesis ledger fails ledger_snap check (see ${LOGD}/2_existing_snapcheck.log): hand to the advisor"
    say "existing genesis ledger: 1 row, snapshot check OK -> treated as done"; return 0
  fi
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: python3 -I -B ${PKG}/tools/gen_v5_genesis.py $(gen_args) --snap-root ${SNAP_ROOT}   -> expects one JSON line status=WRITTEN next_nonce=${EXPECT_NONCE} snapshot=<path that exists>"; return 0; fi
  state_add "STARTED_2"
  # shellcheck disable=SC2046
  python3 -I -B "${PKG}/tools/gen_v5_genesis.py" $(gen_args) --snap-root "${SNAP_ROOT}" 2>&1 | tee "${out}"; local rc=${PIPESTATUS[0]}
  [ "${rc}" = 0 ] || fail "genesis real rc=${rc}. If a file with wrong next_nonce was written it is VOID (not deleted, not renamed): new PKGTAG + new RTAG via the advisor and the user"
  python3 -I -B -c "${PYG}" "${out}" "${EXPECT_NONCE}" | tee -a "${out}" || fail "genesis output check failed (see GEN_BAD): the file is VOID if written; new PKGTAG/RTAG via the advisor and the user"
  say "2_OK"
}

s_3() {  # 3: genesis verification
  chk "genesis ledger exists" test -f "${NEWLED}"
  [ "${DRY}" = 1 ] || ls -l "${NEWLED}" 2>&1 | tee -a "${LOGD}/3_verify.log"
  if [ "${DRY}" = 1 ]; then say "DRY-WOULD-RUN: python3 -I -B ${PKG}/python/ledger_snap.py check --snap-root ${SNAP_ROOT} --ledger ${NEWLED}   -> rc 0"; return 0; fi
  python3 -I -B "${PKG}/python/ledger_snap.py" check --snap-root "${SNAP_ROOT}" --ledger "${NEWLED}" 2>&1 | tee -a "${LOGD}/3_verify.log"; local rc=${PIPESTATUS[0]}
  [ "${rc}" = 0 ] || fail "ledger_snap check rc=${rc}"
  say "event_sha256 of the genesis (from step 2): $(grep -ho 'event_sha256=[0-9a-f]*' "${LOGD}/2_genreal.log" 2>/dev/null | tail -n 1)  (if empty: step 2 ran in an earlier session; see the older morning_r9x_* log dir)"
  say "3_OK"
}

latest_tag_from_logs() {  # TAG= lines from earlier prep logs of this script
  local f t
  for f in "${ROOT}"/run/morning_r9x_*/4_prepfull.log; do [ -f "${f}" ] || continue; t=$(grep -E '^TAG=[0-9]{8}T[0-9]{6}Z$' "${f}" | head -n 1 | sed 's/^TAG=//'); [ -n "${t}" ] && echo "${t}"; done | tail -n 1
}
s_4() {  # 4: live_prep --stage full (interactive: hidden signer path + run words)
  local want out=${LOGD}/4_prepfull.log
  want=$(state_val AUTH_RO_SHA256)
  if [ -z "${want}" ] && [ -f "${AUTHRO}" ]; then want=$(sha_of "${AUTHRO}"); say "WARN VAL_AUTH_RO_SHA256 not in state; using the current authority-ro sha256 ${want}"; fi
  if [ "${DRY}" = 1 ]; then
    print_words_format
    say "DRY-WOULD-RUN: (cd / && bash ${SC}/live_prep.sh --stage full --window-end ${WEND})  [tty prompts: hidden signer path, then B4a run words] -> expects DERIVE_MATCH PATHEQ_OK PFX_GATE_OK GENESIS_GATE_OK next_nonce=${EXPECT_NONCE} EXP_FROM_FILE_APPLIED BINDING_OK GENESIS_CAPS_OK B_N2_OK DUR_OK PREP_OK, AUTH_RO_SHA256==${want:-<from step A>}, TAG=<UTC>"
    return 0
  fi
  # already happened / partial?
  if state_has STARTED_4 && ! { [ -f "${STATE}" ] && grep -q '^RETRY_OK_4 utc=' "${STATE}"; }; then
    local t; t=$(latest_tag_from_logs)
    if [ -n "${t}" ] && grep -qx 'R6E_PREP=OK' "${ROOT}/run/fast-${t}/prep.env" 2>/dev/null; then
      say "ALREADY HAPPENED: step 4 had run earlier; ${ROOT}/run/fast-${t}/prep.env says R6E_PREP=OK -> TAG=${t} adopted, prep NOT redone"
      state_add "VAL_TAG=${t}"; return 0
    fi
    fail "PARTIAL: step 4 was started earlier but no complete prep.env was found (tag from logs: '${t:-none}'). Read the old log under ${ROOT}/run/morning_r9x_*/4_prepfull.log. Only if it stopped BEFORE B4a (no authority-live-${RTAG}.json): run  bash morning_r9x.sh --allow-retry 4  once, then re-run. Otherwise hand to the advisor."
  fi
  if [ -e "${ROOT}/authority/authority-live-${RTAG}.json" ]; then fail "${ROOT}/authority/authority-live-${RTAG}.json already exists but step 4 is not complete: hand to the advisor (not redone)"; fi
  print_words_format
  state_add "STARTED_4"
  say "starting live_prep --stage full; answer the prompts on this terminal (hidden signer path, then B4a run words + Ctrl-D)"
  ( cd / && bash "${SC}/live_prep.sh" --stage full --window-end "${WEND}" ) 2>&1 | tee "${out}"; local rc=${PIPESTATUS[0]}
  [ "${rc}" = 0 ] || fail "live_prep --stage full rc=${rc}; last STOP line: $(grep -h 'STOP_AT=' "${out}" | tail -n 1)"
  grep -qx 'PREP_OK' "${out}" || fail "no PREP_OK line"
  local m
  for m in DERIVE_MATCH PATHEQ_OK PFX_GATE_OK GENESIS_GATE_OK EXP_FROM_FILE_APPLIED BINDING_OK GENESIS_CAPS_OK B_N2_OK DUR_OK; do grep -q "${m}" "${out}" || fail "expected marker ${m} missing in prep output"; done
  grep -Eq "next_nonce *= *${EXPECT_NONCE}|next_nonce=${EXPECT_NONCE}" "${out}" || fail "prep output does not show next_nonce=${EXPECT_NONCE}"
  [ -n "${want}" ] && grep -q "AUTH_RO_SHA256=${want}" "${out}" || fail "prep AUTH_RO_SHA256 != derive's ${want:-<unknown>}"
  local tag; tag=$(grep -E '^TAG=[0-9]{8}T[0-9]{6}Z$' "${out}" | head -n 1 | sed 's/^TAG=//')
  [ -n "${tag}" ] || fail "no TAG= line in prep output"
  chk "prep.env of the new TAG says R6E_PREP=OK" grep -qx 'R6E_PREP=OK' "${ROOT}/run/fast-${tag}/prep.env"
  state_add "VAL_TAG=${tag}"
  say "4_OK TAG=${tag}"
}

s_5() {  # 5: live_start (REAL MONEY; NOT repeatable)
  local tag; tag=$(state_val TAG)
  if [ -z "${tag}" ]; then [ "${DRY}" = 1 ] && tag='<TAG-from-step-4>' || fail "no VAL_TAG in state (step 4 not complete)"; fi
  local RUN=${ROOT}/run/fast-${tag} out=${LOGD}/5_live_start.log
  # time left (live_start refuses DUR_START < 3600 s)
  local now left; now=$(date -u +%s); left=$((HARD_E - now))
  say "time to HARD_DEADLINE: ${left}s (live_start needs >= 3600)"
  [ "${left}" -ge 3660 ] || { [ "${DRY}" = 1 ] || fail "only ${left}s to HARD_DEADLINE: live_start would refuse (DUR<3600): needs a new package with a later window; hand to the advisor"; }
  # already happened?
  local pf found=0 pl
  for pf in "${ROOT}"/run/*-"${tag}".pid; do [ -e "${pf}" ] && found=1; done
  if [ "${found}" = 1 ] || [ -e "${RUN}/start-attempted" ]; then
    say "ALREADY HAPPENED (pid files / start-attempted exist for TAG=${tag}); live_start NOT run again. Process lines (pid etimes comm):"
    for pf in "${ROOT}"/run/*-"${tag}".pid; do [ -e "${pf}" ] || continue; pl=$(cat "${pf}" 2>/dev/null | tr -d ' \r\n'); say "  ${pf##*/}: $(ps_line "${pl}")"; done
    local prev; prev=$(grep -l '^START_OK$' "${ROOT}"/run/morning_r9x_*/5_live_start.log 2>/dev/null | tail -n 1)
    if [ -n "${prev}" ]; then say "START_OK was recorded in ${prev}: treated as started"; return 0; fi
    fail "TAG=${tag} shows start artifacts but this script has no START_OK record: do NOT restart; inspect with  bash ${SC}/live_status.sh --tag ${tag}  and stop with  bash ${SC}/live_stop.sh --tag ${tag}  yourself"
  fi
  chk "prep.env R6E_PREP=OK" grep -qx 'R6E_PREP=OK' "${RUN}/prep.env"
  chk "prep.env WINDOW_END=${WEND}" grep -qx "WINDOW_END=${WEND}" "${RUN}/prep.env"
  chk "prep.env SUBMIT_BUDGET_THIS_LAUNCH=${BUD}" grep -qx "SUBMIT_BUDGET_THIS_LAUNCH=${BUD}" "${RUN}/prep.env"
  if [ "${DRY}" = 1 ]; then
    say "DRY-WOULD-RUN: ( cd / && setsid nohup bash ${SC}/live_start.sh --tag ${tag} > ${LOGD}/5_live_start.log 2>&1 < /dev/null & echo \$! > ${LOGD}/5_live_start.wrapper.pid )   [B=${BUD} comes from prep.env SUBMIT_BUDGET_THIS_LAUNCH; WINDOW_END ${WEND} from prep.env; live_start.sh takes only --tag]"
    say "DRY: then polls the log up to 900 s for the line START_OK (fails on STOP_AT= or wrapper exit without START_OK); prints the PIDS line"; return 0
  fi
  state_add "STARTED_5"
  say "STARTING live_start (REAL-MONEY live path) tag=${tag} detached with setsid nohup"
  ( cd / && setsid nohup bash "${SC}/live_start.sh" --tag "${tag}" > "${out}" 2>&1 < /dev/null & echo $! > "${LOGD}/5_live_start.wrapper.pid" )
  sleep 2
  local wp; wp=$(cat "${LOGD}/5_live_start.wrapper.pid" 2>/dev/null | tr -d ' \r\n'); say "wrapper pid=${wp}"
  local i=0
  while [ "${i}" -lt 300 ]; do
    if grep -qx 'START_OK' "${out}" 2>/dev/null; then break; fi
    if grep -q '^STOP_AT=' "${out}" 2>/dev/null; then say "live_start stopped: $(grep -h 'STOP_AT=' "${out}" | tail -n 1)"; tail -n 20 "${out}"; fail "live_start did not start. Processes may ALREADY be running; nothing was killed. Run yourself:  bash ${SC}/live_stop.sh --tag ${tag}"; fi
    if [ -z "$(ps -o pid= -p "${wp}" 2>/dev/null)" ] && ! grep -qx 'START_OK' "${out}" 2>/dev/null; then tail -n 20 "${out}"; fail "live_start wrapper exited without START_OK. Processes may be running; nothing was killed. Run yourself:  bash ${SC}/live_stop.sh --tag ${tag}"; fi
    sleep 3; i=$((i + 1))
  done
  grep -qx 'START_OK' "${out}" || fail "no START_OK within 900 s; live_start may still be running: check  bash ${SC}/live_status.sh --tag ${tag} ; stop with  bash ${SC}/live_stop.sh --tag ${tag} yourself"
  tail -n 6 "${out}"
  NAKED=1   # r9x: engine is up, supervisor not yet confirmed (cleared in step 6; Ctrl-C meanwhile stops the engine)
  say "5_OK $(grep -h '^PIDS ' "${out}" | tail -n 1)"
}

s_6() {  # 6: supervisor K12 (live_supervisor.sh 9c23c648)
  local tag; tag=$(state_val TAG)
  if [ -z "${tag}" ]; then [ "${DRY}" = 1 ] && tag='<TAG-from-step-4>' || fail "no VAL_TAG in state"; fi
  local RUN=${ROOT}/run supf=${ROOT}/run/live-supervisor-${tag}.pid supo=${ROOT}/run/live-supervisor-${tag}.out
  # r9x: a previous run already stopped the engine because the supervisor failed: never report that launch as started, never restart it
  if state_has SUP_FAIL_STOPPED || state_has SUP_FAIL_STOP_INCOMPLETE; then
    fail "an earlier run of this script stopped (or tried to stop) the engine because the supervisor could not be confirmed (state: SUP_FAIL_STOP*): this launch is OVER; the pid/DONE files of the supervisor are NOT evidence of a running smoke segment. Check  bash ${SC}/live_status.sh --tag ${tag}  and hand to the advisor."
  fi
  # already happened?
  if [ -e "${supf}" ] || [ -e "${RUN}/live-supervisor-done-${tag}.txt" ]; then
    local sp; sp=$(cat "${supf}" 2>/dev/null | tr -d ' \r\n')
    say "ALREADY HAPPENED: supervisor pid file / DONE marker exists for TAG=${tag}: pid=${sp:-?} -> $(ps_line "${sp}"); NOT started again"
    [ -e "${RUN}/live-supervisor-done-${tag}.txt" ] && say "DONE marker: $(head -n 3 "${RUN}/live-supervisor-done-${tag}.txt")"
    return 0
  fi
  # engine must be up (supervisor trigger 3 stops everything if engine/issuer are seen gone)
  local epf=${RUN}/engine-${tag}.pid ep
  ep=$(cat "${epf}" 2>/dev/null | tr -d ' \r\n')
  NAKED=1   # r9x: from here until the supervisor is confirmed alive, any failure/Ctrl-C stops the engine (sup_fail / on_int)
  if [ "${DRY}" = 0 ]; then [ -n "${ep}" ] && [ -n "$(ps -o pid= -p "${ep}" 2>/dev/null)" ] || sup_fail "${tag}" "engine pid file ${epf} missing or engine not alive: no supervisor started (live_stop.sh still run to collect probe/guards). Check live_status.sh --tag ${tag}"; fi
  local sup_e=${SUP_WEND_E}
  [ "${sup_e}" -gt "$(date -u +%s)" ] || { [ "${DRY}" = 1 ] || sup_fail "${tag}" "window end already passed"; }
  # probe pid file: lives in the probe user's dir $LD (uid 994) -- readable by ubuntu? unproven. !!INFERRED!!
  local ld pfarg=""
  ld=$(grep '^LD=' "${RUN}/ld-ptr-${tag}" 2>/dev/null | head -n 1 | cut -d= -f2-)
  if [ -n "${ld}" ] && [ -r "${ld}/probe.pid" ]; then pfarg="--probe-pidfile ${ld}/probe.pid"; say "probe pid file readable: ${ld}/probe.pid -> will be passed (TERM of uid-994 process may still EPERM: DONE=NO then, live_stop.sh collects it)"
  else say "NOTE !!INFERRED/UNPROVEN!! probe pid file not readable by ${EXPECT_USER} (LD='${ld:-?}'): --probe-pidfile NOT passed; the probe is left to live_stop.sh / its own ~10 min self-stop (supervisor prints PROBE_NOT_VISIBLE)"; fi
  # headlag file path is INFERRED from live_start.sh/g2_live_shadow.rs (REPORT pkg13-prep sec.3 item 5), not seen in a real run. !!INFERRED!!
  local hl=${RUN}/w${tag}/headlag.jsonl waited=0 hlok=0
  if [ "${DRY}" = 1 ]; then say "DRY: would wait up to 180 s for the INFERRED headlag file ${hl}; if still absent: supervisor is STILL started (window-end stop + SUP_BRAKE + smoke stay active) but the node-lag brake is INACTIVE and this script prints a loud banner"
  else
    while [ "${waited}" -lt 180 ]; do [ -s "${hl}" ] && { hlok=1; break; }; sleep 5; waited=$((waited + 5)); done
    if [ "${hlok}" = 1 ]; then say "headlag file present: ${hl} ($(wc -l < "${hl}" | tr -d ' ') lines)"
    else
      echo "!!!!!!!!!!!! HEADLAG FILE MISSING: ${hl} (path is INFERRED) !!!!!!!!!!!!"
      echo "!!! node-lag brake (p50>${HL_P50_MS}ms for ${HL_WIN_S}s / paired<${HL_PAIR}) is INACTIVE or unverified. Other supervisor limbs ARE active. Report to the advisor. !!!"
      say "HEADLAG_UNVERIFIED path=${hl}"
    fi
  fi
  local sargs="--root ${ROOT} --tag ${tag} --window-end ${sup_e} --ledger ${NEWLED} --rpc-env LOCAL_NODE_RPC --sup-brake-consec ${SUP_CONSEC} --sup-brake-fail-cap-wei ${SUP_FAIL_WEI} --headlag-file ${hl} --headlag-p50-ms ${HL_P50_MS} --headlag-window-s ${HL_WIN_S} --headlag-paired-min ${HL_PAIR} --drain-max-s ${DRAIN_MAX_S} --hold-sentinel ${RUN}/w${tag}/HEADLAG_HOLD --hold-max-s ${HOLD_MAX_S} --hold-recover-ok-s ${HOLD_RECOVER_OK_S} --paused-unknown-timeout-s ${PAUSED_UNKNOWN_TIMEOUT_S} ${pfarg}"
  say "supervisor args: ${sargs}"
  say "NOTE !!INFERRED!! --rpc-env LOCAL_NODE_RPC=${RPC_LOCAL} (local Ohio node): K10 selftest H1-H3 proved env-var URL handling on a stub server (K12 did not change the --rpc-env handling; K10 ran one real r9n round); K12's ledger/smoke logic was never run on a real process"
  if [ "${DRY}" = 1 ]; then
    say "DRY-WOULD-RUN: ( setsid nohup env LOCAL_NODE_RPC=${RPC_LOCAL} bash ${KIT}/live_supervisor.sh ${sargs} > ${supo} 2>&1 < /dev/null & echo \$! > ${supf} )   [window-end epoch ${sup_e} = ${WEND}; smoke-n default 3]"
    return 0
  fi
  state_add "STARTED_6"
  # shellcheck disable=SC2086
  ( setsid nohup env LOCAL_NODE_RPC="${RPC_LOCAL}" bash "${KIT}/live_supervisor.sh" ${sargs} > "${supo}" 2>&1 < /dev/null & echo $! > "${supf}" )
  sleep 3
  local sp; sp=$(cat "${supf}" 2>/dev/null | tr -d ' \r\n')
  say "supervisor pid=${sp}: $(ps_line "${sp}")"
  head -n 8 "${supo}" 2>/dev/null
  if grep -q '^STOP_AT=ARGS' "${supo}" 2>/dev/null; then sup_fail "${tag}" "supervisor refused its arguments: $(grep -h 'STOP_AT=' "${supo}" | head -n 1) (see ${supo})"; fi
  [ -n "${sp}" ] && [ -n "$(ps -o pid= -p "${sp}" 2>/dev/null)" ] || sup_fail "${tag}" "supervisor pid '${sp}' not alive after 3 s (see ${supo})"
  # r9x: second liveness check ~12 s later (early supervisor exits: bad kit file, python error, env)
  sleep 12
  if grep -q '^STOP_AT=' "${supo}" 2>/dev/null; then sup_fail "${tag}" "supervisor printed $(grep -h 'STOP_AT=' "${supo}" | head -n 1) within 15 s (see ${supo})"; fi
  [ -n "$(ps -o pid= -p "${sp}" 2>/dev/null)" ] || sup_fail "${tag}" "supervisor pid ${sp} exited within 15 s (see ${supo})"
  NAKED=0   # supervisor confirmed alive twice: the evidence-gate release condition (smoke segment present) holds
  say "6_OK supervisor K12 alive after 15 s: pid=${sp}"
}

# ---------------------------------------------------------------- dispatcher
STEPS="1:S:s_S 2:T:s_T 3:A0:s_A0 4:W:s_W 5:0:s_0 6:A:s_A 7:1:s_1 8:2:s_2 9:3:s_3 10:4:s_4 11:5:s_5 12:6:s_6"

if [ "${DRY}" = 1 ]; then
  say "DRY MODE: no live_* script is run, nothing is written (no state, no log dir, no authority file). Real checks run where the host allows."
  LOGD=/DRY/no-log-dir
else
  [ -d "${ROOT}/run" ] || { echo "FAIL ${ROOT}/run missing"; exit 11; }
  LOGD=${ROOT}/run/morning_r9x_$(date -u +%Y%m%dT%H%M%SZ)
  mkdir -m 700 "${LOGD}" || { echo "FAIL cannot create new log dir ${LOGD}"; exit 10; }
  MASTER=${LOGD}/master.log
fi
preflight
STEPN=0; STEPID=P
if [ "${DRY}" = 0 ]; then
  echo "Plan: window_end=${WEND} hard=${HARD} B=${BUD}; steps: S T A0 W 0 A 1 2 3 4 (prep full, interactive) 5 (live_start, REAL MONEY) 6 (supervisor). Already done: $(done_list)"
  printf 'This starts a REAL-MONEY live run. You must have the Fable money gate and your own authorization words. Type exactly GO-R9R-%s to continue: ' "${WEND}" >&2
  IFS= read -r ans </dev/tty || { echo "no answer"; exit 3; }
  [ "${ans}" = "GO-R9R-${WEND}" ] || { echo "declined (nothing written)"; exit 3; }
  [ -f "${STATE}" ] || { echo "STATE_FILE_CREATED utc=$(utc) rtag=${RTAG} pkg=${PKGTAG} window_end=${WEND} B=${BUD}" >> "${STATE}"; }
else
  say "DRY: would ask on tty: type exactly GO-R9R-${WEND}"
fi
for s in ${STEPS}; do
  n=${s%%:*}; r=${s#*:}; nm=${r%%:*}; fn=${r#*:}
  STEPN=${n}; STEPID=${nm}
  if state_has "DONE_${nm}"; then say "SKIP_ALREADY_DONE ${nm}"; continue; fi
  if [ "${DRY}" = 0 ]; then
    now=$(date -u +%s); [ "${now}" -lt "${HARD_E}" ] || fail "HARD_DEADLINE ${HARD} has passed before step ${nm}: no new step is started. Completed: $(done_list)"
  fi
  say "BEGIN ${nm}"
  "${fn}"; rc=$?
  [ "${rc}" = 0 ] || fail "step ${nm} returned rc=${rc}"
  state_add "DONE_${nm}"
  say "END ${nm} PASS"
done
STEPID=--
if [ "${DRY}" = 1 ]; then say "DRY RUN FINISHED: no step was actually executed, nothing written"; else say "ALL STEPS DONE: $(done_list)"; fi
if [ "${DRY}" = 0 ]; then
  tag=$(state_val TAG)
  say "TAG=${tag}"
  say "watch:  bash ${SC}/live_status.sh --tag ${tag}"
  say "stop (yourself, only if needed):  bash ${SC}/live_stop.sh --tag ${tag}   |  supervisor stop file:  touch ${ROOT}/run/STOP-${tag}"
  say "logs: ${LOGD}   supervisor out: ${ROOT}/run/live-supervisor-${tag}.out"
fi
exit 0
