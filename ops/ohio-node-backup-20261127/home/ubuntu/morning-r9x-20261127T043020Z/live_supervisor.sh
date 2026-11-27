#!/bin/bash
# live_supervisor.sh -- kit v1 / K9: formal-B from the start (B is set by the engine launch args, NOT here); first SMOKE_N txs are reconciled one by one; window-end / stop-file / issuer-or-engine-exit auto-stop for ONE live run (TAG).
# K10 stop order (TERM only, comm-checked, never KILL): 1 issuer -> drain (wait <= --drain-max-s for in-flight txs to settle; read-only ledger via ledger_pending.py; timeout => DONE drain=DRAIN_TIMEOUT + nonces, stop continues)
#   -> 3 engine, then guard/rate-guard/brake-guard/probe -> 4 reconcile, obs-watch (last, they settle the in-flight txs). Known names + default comm: engine g2-live-shadow*, issuer python3*, reconcile python3*, guard/rate-guard/brake-guard/obs-watch bash*, probe feed-probe*.
# It NEVER starts an engine, NEVER signs, NEVER sends, NEVER restarts anything, NEVER uses KILL/pkill/killall.
# pkg17 EXCEPTION (the only deletion): with --hold-sentinel it creates and later removes ITS OWN hold sentinel file (basename must be HEADLAG_HOLD, absolute path, guarded) -- `rm -f -- $HOLDF`. Nothing else is ever deleted.
# Its only action on processes: SIGTERM of the PIDs recorded in $ROOT/run/*-$TAG.pid, after the comm check (same method as live_stop.sh term_pid:
#   read pid file, comm must match the expected one, only TERM, wait GRACE s, still alive => record + WARN, no escalation).
# Start line is given by the caller (the user), e.g.:
#   ( setsid nohup bash live_supervisor.sh --root ROOT --tag TAG --window-end EPOCH > ROOT/run/live-supervisor-TAG.out 2>&1 < /dev/null & echo $! > ROOT/run/live-supervisor-TAG.pid )
# The supervisor's own pid file (live-supervisor-TAG.pid) is excluded from the TERM set by name (SELF_NAME), so it never signals itself.
# Triggers (first one wins): (1) now >= WINDOW_END ; (2) stop file $ROOT/run/STOP-$TAG exists ; (3) issuer or engine was seen alive (comm ok) and is now gone
#   (brake guard stopped the issuer / engine exited) ; the remaining recorded processes are then stopped too.
# K9 smoke: no release hook, no mid-run B change. The first --smoke-n (default 3) txs of the formal run are reconciled mechanically (smoke_adapter.py: real ledger rows + chain receipts -> evidence; smoke_gate.py:
#   count/stamps/receipt present (success or revert)/ledger nonce == chain nonce and consecutive/no SUBMIT_UNKNOWN/gas<=budget/spend ledger==chain/brake count). Any mismatch => reason=SMOKE_FAIL, TERM only.
#   All pass => keep monitoring to window end (no release). Window ends with fewer than N complete => DONE=SMOKE_INCOMPLETE (TERM only).
# DONE marker: $ROOT/run/live-supervisor-done-$TAG.txt (noclobber: one run per tag; an existing marker => refuse to start, exit 2).
# pkg17 HEADLAG_HOLD (needs --hold-sentinel PATH --hold-max-s N --hold-recover-ok-s N; without --hold-sentinel the pkg16b behaviour is unchanged: HEADLAG => the run ends):
#   headlag_check rc 1 => create PATH (the issuer withholds leases while it exists: HEADLAG_HOLD), the run CONTINUES; hold lifted (PATH removed) when headlag_check prints HEADLAG_OK continuously for
#   --hold-recover-ok-s s (0 = first HEADLAG_OK); accumulated hold longer than --hold-max-s on the CURRENT hold => reason HEADLAG (DONE=HEADLAG, hold stays in place). A stale PATH at start => refuse (exit 2).
#   Hold creation failure => falls back to ending the run (reason HEADLAG). Every other stop trigger is unchanged.
# --paused-unknown-timeout-s N (default 960 = the pkg16b value): the PAUSED_UNKNOWN wait before LEDGER_STOPPED_UNKNOWN.
# exit: 0 stopped and DONE written (DONE=YES or DONE=NO line inside), 2 bad args / marker exists.
set -u
set -o noclobber
umask 077

ledger_bad() {   # prints status:detail; rc 0 = stop/aborted/bad (immediate stop), rc 2 = PAUSED_UNKNOWN, rc 1 = ok. read-only, python3 -I -B
  python3 -I -B -c 'import json,sys
n0=int(sys.argv[2]); path=sys.argv[1]
try: rows=[l for l in open(path,"rb").read().splitlines() if l.strip()]
except Exception: print("UNPARSEABLE:read"); sys.exit(0)
events = []
for r in rows[n0:]:
    try: e=json.loads(r)
    except Exception: print("UNPARSEABLE:row"); sys.exit(0)
    events.append(e)

# 1. stop or aborted rows trigger immediate stop
for e in events:
    if e.get("event") in ("stop", "aborted"):
        print("%s:%s" % (e.get("event"), e.get("reason","")))
        sys.exit(0)

# 2. analyze unknown events per attempt
settled_nonces = set()
for e in events:
    if e.get("event") == "settled" and e.get("nonce") is not None:
        settled_nonces.add(e.get("nonce"))

by_att = {}
for e in events:
    aid = e.get("attempt_id")
    if aid:
        by_att.setdefault(aid, []).append(e)

for aid, ev_list in by_att.items():
    has_unk = any(ev.get("event") == "unknown" for ev in ev_list)
    has_res = any(ev.get("event") == "unknown_resolved" for ev in ev_list)
    has_settled = any(ev.get("event") == "settled" for ev in ev_list)
    unk_ev = next((ev for ev in ev_list if ev.get("event") == "unknown"), None)
    nonce = next((ev.get("nonce") for ev in ev_list if ev.get("nonce") is not None), None)
    same_nonce_settled = (nonce is not None and nonce in settled_nonces)
    if has_unk and not (has_res or has_settled or same_nonce_settled):
        print("PAUSED_UNKNOWN:%s:%s:%s" % (aid, str(nonce) if nonce is not None else "", unk_ev.get("error_type", "") if unk_ev else ""))
        sys.exit(2)

sys.exit(1)' "${1:-$LEDGER}" "${2:-$LEDGER_N0}" 2>/dev/null
}

if [ "${1:-}" = "--ledger-bad" ]; then
  ledger_bad "${2:-}" "${3:-0}"
  exit $?
fi


ROOT=; TAG=; WEND=; GRACE=30; POLL=5; ALLOW_PAST=0
LEDGER=; LEDGER_N0=; SMOKEN=3; EVID=; STAMPS=; GATE=; ADAPTER=; RECEIPTS=; RPCENV=; GASBUDGET=; PGRACE=120; SBC=35; SBCAP=654676734170000; SBSCOPE=all; SBCHK=; SB_ON=0; SB_DETAIL=; SB_STATE=; SB_WARNED=; ALSO=; ANOW=; HLFILE=; HLP50=100; HLWIN=300; HLPAIR=0.99; HLNOW=; HLCHK=; HL_DETAIL=; HL_WARNED=; DRAINMAX=1800; DRAINPOLL=2; PROBEPF=; DRAIN_ST=none; DRAIN_WAITED=0; DRAIN_NONCES=none
EX_CNT=0; EX_WEI=0
PAUSED_UNKNOWN_AT=""
PAUSED_UNKNOWN_AID=""
HOLDF=; HOLDMAX=; HOLDOK=; PUTO=960; HOLD_ON=0; HOLD_START=; HOLD_OK_SINCE=; HOLD_TOTAL=0; HOLD_COUNT=0
HERE=$(cd "$(dirname "$0")" && pwd)
declare -a CMAP_OVR=()
while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT=${2:-}; shift 2;; --tag) TAG=${2:-}; shift 2;; --window-end) WEND=${2:-}; shift 2;;
    --grace) GRACE=${2:-}; shift 2;; --poll) POLL=${2:-}; shift 2;; --allow-past) ALLOW_PAST=1; shift;;
    --smoke-n) SMOKEN=${2:-}; shift 2;;   # 0 = smoke off (generic use only); default 3
    --adapter) ADAPTER=${2:-}; shift 2;; --receipts) RECEIPTS=${2:-}; shift 2;; --rpc-env) RPCENV=${2:-}; shift 2;;   # receipts: offline file and/or NAME of an env var holding a read-only RPC URL. K10: on Ohio point it at the LOCAL node env var (e.g. --rpc-env LOCAL_NODE_RPC, exported by the user's shell with the local-node URL); never put a URL or key on the command line; the URL is never printed
    --headlag-file) HLFILE=${2:-}; shift 2;; --headlag-p50-ms) HLP50=${2:-}; shift 2;; --headlag-window-s) HLWIN=${2:-}; shift 2;; --headlag-paired-min) HLPAIR=${2:-}; shift 2;;   # headlag watchdog (work/headlag.jsonl): p50 > P50 ms or PAIRED rate < MIN over WINDOW s => TERM all
    --headlag-now-ns) HLNOW=${2:-}; shift 2;; --headlag-check) HLCHK=${2:-}; shift 2;;   # test only: fixed clock / helper path
    --drain-max-s) DRAINMAX=${2:-}; shift 2;; --drain-poll-s) DRAINPOLL=${2:-}; shift 2;;   # K10: after TERM of the issuer, wait at most N s for in-flight (pending) txs to settle (read-only ledger) before TERM of engine/guards; timeout => DRAIN_TIMEOUT in DONE, stop continues in order, never KILL
    --probe-pidfile) PROBEPF=${2:-}; shift 2;;   # K10: probe pid file lives in the probe user's dir ($LD/probe.pid), not ROOT/run; absolute path; omitted = probe not handled (live_stop.sh collects it)
    --adapter-now-ns) ANOW=${2:-}; shift 2;;   # test only: fixed clock for the adapter's pending-grace age
    --gas-budget) GASBUDGET=${2:-}; shift 2;; --pending-grace) PGRACE=${2:-}; shift 2;;
    --sup-brake-consec) SBC=${2:-}; shift 2;; --sup-brake-fail-cap-wei) SBCAP=${2:-}; shift 2;; --sup-brake-spend-scope) SBSCOPE=${2:-}; shift 2;; --sup-brake-check) SBCHK=${2:-}; shift 2;;   # K9c SUP_BRAKE (independent 2nd brake from on-chain receipts); 0 = that limb off; scope all|revert; --sup-brake-check = test-only helper path
    --ledger) LEDGER=${2:-}; shift 2;;   # read-only: any row appended after supervisor start with event stop/unknown/aborted => TERM everything
    --evidence) EVID=${2:-}; shift 2;; --stamps) STAMPS=${2:-}; shift 2;; --gate) GATE=${2:-}; shift 2;;
    --hold-sentinel) HOLDF=${2:-}; shift 2;; --hold-max-s) HOLDMAX=${2:-}; shift 2;; --hold-recover-ok-s) HOLDOK=${2:-}; shift 2;; --paused-unknown-timeout-s) PUTO=${2:-}; shift 2;;   # pkg17
    --comm) CMAP_OVR+=("${2:-}"); shift 2;;   # NAME=PATTERN override/addition of the expected comm (glob), e.g. --comm engine=g2-live-shadow*
    *) echo "STOP_AT=ARGS unknown argument $1" >&2; exit 2;;
  esac
done
bad() { echo "STOP_AT=ARGS $1" >&2; exit 2; }
[ -n "$ROOT" ] && [ -n "$TAG" ] && [ -n "$WEND" ] || bad "--root, --tag, --window-end are required"
case "$ROOT" in /*) ;; *) bad "--root must be absolute";; esac
case "$ROOT" in *[!A-Za-z0-9_./:@,=+-]*) bad "--root charset";; esac
case "$TAG" in ''|*[!A-Za-z0-9_.-]*) bad "TAG charset";; esac
case "$WEND" in ''|*[!0-9]*) bad "--window-end must be an epoch integer";; esac
case "$DRAINMAX" in ''|*[!0-9]*) bad "--drain-max-s integer";; esac
case "$DRAINPOLL" in ''|*[!0-9]*|0) bad "--drain-poll-s positive integer";; esac
case "$PROBEPF" in ''|/*) ;; *) bad "--probe-pidfile must be absolute";; esac
case "$PROBEPF" in *[!A-Za-z0-9_./:@,=+-]*) bad "--probe-pidfile charset";; esac
case "$GRACE" in ''|*[!0-9]*) bad "--grace integer";; esac
case "$POLL" in ''|*[!0-9]*|0) bad "--poll positive integer";; esac
RUN=$ROOT/run
# K10: --headlag-file omitted => INFERRED $ROOT/run/w$TAG/headlag.jsonl (inferred from pkg13 live_start.sh/g2_live_shadow.rs, NOT proven on a real run; a missing/stale/short file is warn-only, never a stop); "off" disables
HLSRC=given
if [ "$HLFILE" = off ]; then HLFILE=; HLSRC=off; elif [ -z "$HLFILE" ]; then HLFILE=$RUN/w$TAG/headlag.jsonl; HLSRC=inferred; fi
if [ -n "$HLFILE" ]; then
  case "$HLFILE" in /*) ;; *) bad "--headlag-file must be absolute";; esac
  [ -n "$HLCHK" ] || HLCHK=$HERE/headlag_check.py
  [ -f "$HLCHK" ] || bad "headlag helper missing: $HLCHK"
  case "$HLP50$HLWIN$HLPAIR" in *[!0-9.]*) bad "headlag parameters must be numbers";; esac
fi
# pkg17: hold / paused-unknown parameters
case "$PUTO" in ''|*[!0-9]*|0) bad "--paused-unknown-timeout-s positive integer";; esac
if [ -n "$HOLDF" ]; then
  case "$HOLDF" in /*) ;; *) bad "--hold-sentinel must be absolute";; esac
  case "$HOLDF" in *[!A-Za-z0-9_./:@,=+-]*) bad "--hold-sentinel charset";; esac
  [ "${HOLDF##*/}" = HEADLAG_HOLD ] || bad "--hold-sentinel basename must be HEADLAG_HOLD (the only file this script may delete)"
  case "$HOLDMAX" in ''|*[!0-9]*|0) bad "--hold-max-s positive integer (required with --hold-sentinel)";; esac
  case "$HOLDOK" in ''|*[!0-9]*) bad "--hold-recover-ok-s non-negative integer (required with --hold-sentinel)";; esac
  [ -n "$HLFILE" ] || bad "--hold-sentinel needs the headlag watchdog (--headlag-file must not be off)"
  [ ! -e "$HOLDF" ] && [ ! -L "$HOLDF" ] || bad "hold sentinel already exists: $HOLDF (stale sentinel would withhold leases silently; one hold state per run)"
else
  [ -z "$HOLDMAX$HOLDOK" ] || bad "--hold-max-s / --hold-recover-ok-s need --hold-sentinel"
fi
SEG1=off
case "$SBC$SBCAP" in ''|*[!0-9]*) bad "--sup-brake-consec / --sup-brake-fail-cap-wei must be non-negative integers";; esac
case "$SBSCOPE" in all|revert) ;; *) bad "--sup-brake-spend-scope all|revert";; esac
case "$LEDGER" in ''|/*) ;; *) bad "--ledger must be absolute";; esac
case "$SMOKEN" in ''|*[!0-9]*) bad "--smoke-n integer";; esac
case "$PGRACE" in ''|*[!0-9]*) bad "--pending-grace integer";; esac
if [ "$SMOKEN" -gt 0 ]; then
  [ -n "$LEDGER" ] || bad "--ledger (absolute) is required for the smoke check (or --smoke-n 0)"
  [ -n "$RECEIPTS$RPCENV" ] || bad "smoke needs --receipts FILE and/or --rpc-env NAME"
  case "$RECEIPTS" in ''|/*) ;; *) bad "--receipts must be absolute";; esac
  case "$RPCENV" in ''|*[!A-Za-z0-9_]*) [ -z "$RPCENV" ] || bad "--rpc-env must be an env var NAME";; esac
  [ -n "$EVID" ] || EVID=$RUN/smoke-evidence-$TAG.jsonl
  [ -n "$GATE" ] || GATE=$HERE/smoke_gate.py
  [ -n "$ADAPTER" ] || ADAPTER=$HERE/smoke_adapter.py
  [ -f "$GATE" ] || bad "gate checker missing: $GATE"
  [ -f "$ADAPTER" ] || bad "adapter missing: $ADAPTER"
  SEG1=pending
fi
SEG1_DETAIL=
# SUP_BRAKE is on when a ledger and a receipts source exist and at least one limb is non-zero (smoke already requires both; with --smoke-n 0 and no receipts it is off, stated in the log)
if [ -n "$LEDGER" ] && [ -n "$RECEIPTS$RPCENV" ] && { [ "$SBC" -gt 0 ] || [ "$SBCAP" -gt 0 ]; }; then
  SB_ON=1; [ -n "$SBCHK" ] || SBCHK=$HERE/sup_brake.py; [ -f "$SBCHK" ] || bad "sup_brake helper missing: $SBCHK"
  SBCACHE=$ROOT/run/sup-brake-cache-$TAG.jsonl
fi
[ -d "$RUN" ] || bad "run dir missing: $RUN"
DONEF=$RUN/live-supervisor-done-$TAG.txt
STOPF=$RUN/STOP-$TAG
SELF_NAME=live-supervisor
[ ! -e "$DONEF" ] || bad "DONE marker exists: $DONEF (one supervisor run per tag; no restart)"
NOW=$(date +%s)
if [ "$WEND" -le "$NOW" ] && [ "$ALLOW_PAST" != 1 ]; then bad "window-end $WEND is not in the future (now=$NOW); typo guard"; fi

utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }
comm_of() { local c; c=$(ps -o comm= -p "$1" 2>/dev/null); c=${c##*/}; echo "$c"; }   # ps field: comm only
trimnum() { tr -d ' \r\n\t'; }

# expected comm (bash glob) per pid-file name; unknown name => never signalled
expect_for() {
  local n=$1 o k
  for o in ${CMAP_OVR[@]+"${CMAP_OVR[@]}"}; do k=${o%%=*}; if [ "$k" = "$n" ]; then echo "${o#*=}"; return; fi; done
  case "$n" in
    engine) echo 'g2-live-shadow*';;
    issuer) echo 'python3*';;
    guard|rate-guard|brake-guard) echo 'bash*';;
    feedprobe|probe|feedprobe-guard) echo 'feed-probe*';;
    reconcile) echo 'python3*';;
    obs-watch) echo 'bash*';;
    *) echo '';;
  esac
}
# engine first, issuer second, then the rest in glob order
list_pidfiles() {
  local f n out_e= out_i= rest=
  for f in "$RUN"/*-"$TAG".pid; do
    [ -e "$f" ] || continue
    n=${f##*/}; n=${n%-"$TAG".pid}
    [ "$n" = "$SELF_NAME" ] && continue
    case "$n" in engine) out_e=$f;; issuer) out_i=$f;; *) rest="$rest $f";; esac
  done
  [ -n "$out_e" ] && echo "$out_e"
  [ -n "$out_i" ] && echo "$out_i"
  for f in $rest; do echo "$f"; done
  [ -n "$PROBEPF" ] && [ -e "$PROBEPF" ] && echo "$PROBEPF"
  return 0
}
name_of() { local n=${1##*/}; if [ -n "$PROBEPF" ] && [ "$1" = "$PROBEPF" ]; then echo probe; return; fi; echo "${n%-"$TAG".pid}"; }
pid_of() { local p; p=$(cat "$1" 2>/dev/null | trimnum); case "$p" in ''|*[!0-9]*) echo "";; *) echo "$p";; esac; }
match() { case "$1" in $2) return 0;; esac; return 1; }   # $2 intentionally unquoted: glob

# ---- recorded comm per pid (taken while the process is alive; stop-time comm must equal it too) ----
# portable (bash 3.2 ok): variables SNAPC_<name> = "pid:comm", SEEN_<name> = 1
key() { echo "${1//[!A-Za-z0-9_]/_}"; }
snapc_get() { local v="SNAPC_$(key "$1")"; echo "${!v:-}"; }
seen_get() { local v="SEEN_$(key "$1")"; echo "${!v:-}"; }
snapshot() {
  local f n p c e
  for f in $(list_pidfiles); do
    n=$(name_of "$f"); p=$(pid_of "$f"); [ -n "$p" ] || continue
    c=$(comm_of "$p"); [ -n "$c" ] || continue
    e=$(expect_for "$n"); [ -n "$e" ] || continue
    if match "$c" "$e"; then
      if [ -z "$(snapc_get "$n")" ]; then printf -v "SNAPC_$(key "$n")" '%s' "$p:$c"; fi
      printf -v "SEEN_$(key "$n")" '%s' 1
    fi
  done
  return 0
}
gone_after_seen() {   # $1 name ; 0 if seen alive earlier and now the recorded pid is gone / comm changed
  local n=$1 p c e
  [ "$(seen_get "$n")" = 1 ] || return 1
  p=$(snapc_get "$n"); p=${p%%:*}
  c=$(comm_of "$p"); e=$(expect_for "$n")
  if [ -z "$c" ]; then return 0; fi
  match "$c" "$e" || return 0
  return 1
}

smoke_eval() {   # REASON=SMOKE_FAIL on any mismatch in the first SMOKEN txs; SEG1=PASS when all SMOKEN pass. Fail-closed: adapter error => fail.
  local rows out rc aout arc nr
  [ -f "$LEDGER" ] || return 0
  nr=$(ledger_rows); [ "$nr" -gt "$LEDGER_N0" ] || return 0
  declare -a AA=(--ledger "$LEDGER" --out "$EVID" --excluded "$EVID.excluded.jsonl" --since-rows "$LEDGER_N0" --max-attempts "$SMOKEN" --pending-grace-s "$PGRACE")
  [ -n "$RECEIPTS" ] && AA+=(--receipts "$RECEIPTS"); [ -n "$RPCENV" ] && AA+=(--rpc-env "$RPCENV")
  [ -n "$ANOW" ] && AA+=(--now-ns "$ANOW")
  [ -n "$GASBUDGET" ] && AA+=(--gas-budget "$GASBUDGET");
  aout=$(python3 -I -B "$ADAPTER" "${AA[@]}" 2>&1); arc=$?
  echo "$aout" | sed 's/^/SMOKE_ADAPTER /'
  if [ "$arc" != 0 ]; then SEG1=FAIL; SEG1_DETAIL=ADAPTER_ERROR; REASON=SMOKE_FAIL; return 0; fi
  rows=0; [ -f "$EVID" ] && rows=$(grep -c . "$EVID" 2>/dev/null)
  local exc=0 evarg="$EVID"   # F2: excluded rows alone (0 evidence rows) must still reach the gate so EXCLUDED_TOO_MANY (>2) can fire
  [ -f "$EVID.excluded.jsonl" ] && exc=$(grep -c . "$EVID.excluded.jsonl" 2>/dev/null)
  [ -n "$exc" ] || exc=0
  if [ "$rows" -le 0 ]; then [ "$exc" -gt 0 ] || return 0; evarg=/dev/null; fi
  local -a GA=(--evidence "$evarg" --excluded "$EVID.excluded.jsonl" --n "$SMOKEN"); [ -n "$STAMPS" ] && GA+=(--stamps "$STAMPS")
  if [ "$rows" -lt "$SMOKEN" ]; then GA+=(--partial); fi
  out=$(python3 -I -B "$GATE" "${GA[@]}" 2>&1); rc=$?
  EX_CNT=$(echo "$out" | sed -n 's/.*EXCLUDED=\([0-9]*\).*/\1/p' | head -1)
  EX_WEI=$(echo "$out" | sed -n 's/.*HELD_RESERVE_WEI=\([0-9]*\).*/\1/p' | head -1)
  if [ "$rc" != 0 ]; then
    echo "$out" | sed 's/^/SMOKE /'
    SEG1=FAIL; SEG1_DETAIL=$(echo "$out" | grep '^GATE_FAIL' | cut -d' ' -f2 | sort -u | tr '\n' ','); REASON=SMOKE_FAIL; return 0
  fi
  if [ "$rows" -ge "$SMOKEN" ]; then
    echo "$out" | sed 's/^/SMOKE /'
    echo "SMOKE_PASS first $SMOKEN txs reconciled EXCLUDED=${EX_CNT:-0} HELD_RESERVE_WEI=${EX_WEI:-0}; no release/hook: monitoring continues to window end"
    SEG1=PASS
  fi
  return 0
}

ledger_rows() { local n=0; [ -f "$LEDGER" ] && n=$(grep -c . "$LEDGER" 2>/dev/null); case "$n" in ''|*[!0-9]*) n=0;; esac; echo "$n"; }   # F3: always exactly one integer (empty file used to print "0\n0")
echo "live_supervisor start utc=$(utc) root=$ROOT tag=$TAG window_end=$WEND now=$NOW grace=${GRACE}s poll=${POLL}s"
echo "K10 config headlag=${HLFILE:-off}(${HLSRC}) probe_pidfile=${PROBEPF:-none} drain_max_s=$DRAINMAX drain_poll_s=$DRAINPOLL"
echo "pkg17 config hold_sentinel=${HOLDF:-off} hold_max_s=${HOLDMAX:-na} hold_recover_ok_s=${HOLDOK:-na} paused_unknown_timeout_s=$PUTO"
REASON=
LEDGER_HIT=
note() { if [ -z "$REASON" ]; then REASON=$1; else ALSO="${ALSO}$1,"; fi; }   # first condition wins and is the DONE reason; the others seen in the same round are listed in also=
sup_brake_eval() {   # K9c: independent second brake; fail-open on helper error (warn once), engine brake is the primary one
  local out rc
  declare -a BA=(--ledger "$LEDGER" --since-rows "$LEDGER_N0" --consec-max "$SBC" --fail-cap-wei "$SBCAP" --spend-scope "$SBSCOPE")
  [ -n "$RECEIPTS" ] && BA+=(--receipts "$RECEIPTS"); [ -n "$RPCENV" ] && BA+=(--rpc-env "$RPCENV" --cache "$SBCACHE")
  out=$(python3 -I -B "$SBCHK" "${BA[@]}" 2>&1); rc=$?
  SB_STATE=$(echo "$out" | grep '^SUP_BRAKE_STATE' | tail -1 | cut -d' ' -f2-4)
  case "$rc" in
    1) echo "$out" | grep -E '^SUP_BRAKE_(STATE|FAIL)'; SB_DETAIL=$(echo "$out" | grep '^SUP_BRAKE_FAIL' | cut -d' ' -f2 | sort -u | tr '\n' ','); note SUP_BRAKE;;
    0) SB_WARNED=;;
    *) if [ "$SB_WARNED" != "$out" ]; then echo "SUP_BRAKE_WARN helper error (brake NOT evaluated this poll, no stop): $(echo "$out" | head -2 | tr '\n' ' ')"; SB_WARNED=$out; fi;;
  esac
  return 0
}
hold_fail() {   # pkg17: headlag_check rc 1 in sentinel mode ($1 = its output): create the sentinel (once), keep running
  local why; why=$(echo "$1" | grep '^HEADLAG_FAIL' | cut -d' ' -f2 | sort -u | tr '\n' ',')
  HL_DETAIL=$why; HOLD_OK_SINCE=
  [ "$HOLD_ON" = 0 ] || return 0
  if ( : > "$HOLDF" ) 2>/dev/null; then
    HOLD_ON=1; HOLD_START=$NOW; HOLD_COUNT=$((HOLD_COUNT+1))
    echo "HEADLAG_HOLD_ON utc=$(utc) sentinel=$HOLDF count=$HOLD_COUNT reason=${why} (leases withheld; the run continues; lifted after HEADLAG_OK for ${HOLDOK}s; ends after ${HOLDMAX}s)"
  else
    echo "HEADLAG_HOLD_CREATE_FAILED sentinel=$HOLDF: falling back to ending the run"; HL_DETAIL="${why}HOLD_CREATE_FAILED,"; note HEADLAG
  fi
  return 0
}
hold_ok() {   # pkg17: headlag_check rc 0 ($1 = its output); only a real HEADLAG_OK counts towards recovery (HEADLAG_INSUFFICIENT does not)
  [ "$HOLD_ON" = 1 ] || return 0
  case "$1" in HEADLAG_OK*) ;; *) HOLD_OK_SINCE=; return 0;; esac
  [ -n "$HOLD_OK_SINCE" ] || HOLD_OK_SINCE=$NOW
  if [ $((NOW - HOLD_OK_SINCE)) -ge "$HOLDOK" ]; then
    if rm -f -- "$HOLDF" && [ ! -e "$HOLDF" ]; then
      HOLD_TOTAL=$((HOLD_TOTAL + NOW - HOLD_START)); echo "HEADLAG_HOLD_OFF utc=$(utc) held_s=$((NOW - HOLD_START)) hold_total_s=$HOLD_TOTAL (HEADLAG_OK for ${HOLDOK}s): leases resume"
      HOLD_ON=0; HOLD_START=; HOLD_OK_SINCE=
    else
      echo "HEADLAG_HOLD_REMOVE_FAILED sentinel=$HOLDF: the hold cannot be lifted, ending the run"; HL_DETAIL="${HL_DETAIL}HOLD_REMOVE_FAILED,"; note HEADLAG
    fi
  fi
  return 0
}
hold_tick() {   # pkg17: every poll while a hold is on: the CURRENT hold may not exceed --hold-max-s
  [ "$HOLD_ON" = 1 ] || return 0
  if [ $((NOW - HOLD_START)) -ge "$HOLDMAX" ]; then
    echo "HEADLAG_HOLD_MAX held_s=$((NOW - HOLD_START)) >= ${HOLDMAX}s: ending the run (hold stays in place)"; HL_DETAIL="${HL_DETAIL}HEADLAG_HOLD_MAX,"; note HEADLAG
  fi
  return 0
}
[ -n "$LEDGER" ] && LEDGER_N0=$(ledger_rows)
[ "$SB_ON" = 1 ] && echo "SUP_BRAKE enabled consec_max=$SBC fail_cap_wei=$SBCAP scope=$SBSCOPE (independent of the engine brake; from on-chain receipts; TERM only)" || echo "SUP_BRAKE off (needs --ledger + --receipts/--rpc-env and a non-zero limit)"
while :; do
  snapshot
  NOW=$(date +%s)
  if [ "$NOW" -ge "$WEND" ]; then note window_end; fi
  if [ -e "$STOPF" ]; then note stop_file; fi
  if gone_after_seen issuer; then note issuer_exited_brake_or_crash; fi
  if gone_after_seen engine; then note ENGINE_HALTED; fi
  if [ "$SEG1" = pending ]; then _r=$REASON; REASON=; smoke_eval; _s=$REASON; REASON=$_r; [ -z "$_s" ] || note "$_s"; fi
  if [ -n "$HLFILE" ]; then
    declare -a HA=(--file "$HLFILE" --window-s "$HLWIN" --p50-ms "$HLP50" --paired-min "$HLPAIR"); [ -n "$HLNOW" ] && HA+=(--now-ns "$HLNOW")
    _ho=$(python3 -I -B "$HLCHK" "${HA[@]}" 2>&1); _hr=$?
    case "$_hr" in
      1) echo "$_ho"; if [ -n "$HOLDF" ]; then hold_fail "$_ho"; else HL_DETAIL=$(echo "$_ho" | grep '^HEADLAG_FAIL' | cut -d' ' -f2 | sort -u | tr '\n' ','); note HEADLAG; fi;;
      3) _hk=$(echo "$_ho" | cut -d' ' -f1,2); if [ "$HL_WARNED" != "$_hk" ]; then echo "$_ho (warn only, no stop)"; HL_WARNED=$_hk; fi; HOLD_OK_SINCE=;;
      *) HL_WARNED=; [ -z "$HOLDF" ] || hold_ok "$_ho";;
    esac
    [ -z "$HOLDF" ] || hold_tick
  fi
  if [ "$SB_ON" = 1 ] && [ -f "$LEDGER" ]; then sup_brake_eval; fi
  if [ -n "$LEDGER" ] && [ -f "$LEDGER" ]; then
    _bad_out=$(ledger_bad)
    _bad_rc=$?
    if [ "$_bad_rc" = 0 ]; then
      LEDGER_HIT="$_bad_out"
      case "$LEDGER_HIT" in
        stop:SUBMIT_UNKNOWN*|unknown:*) note LEDGER_STOPPED_UNKNOWN;;
        UNPARSEABLE*) note LEDGER_UNREADABLE;;
        *) note LEDGER_STOPPED;;
      esac
    elif [ "$_bad_rc" = 2 ] || [[ "$_bad_out" == PAUSED_UNKNOWN:* ]]; then
      _cur_aid=$(echo "$_bad_out" | cut -d: -f2)
      if [ -z "$PAUSED_UNKNOWN_AT" ] || [ "$PAUSED_UNKNOWN_AID" != "$_cur_aid" ]; then
        PAUSED_UNKNOWN_AT=$NOW
        PAUSED_UNKNOWN_AID=$_cur_aid
        echo "LEDGER_PAUSED_UNKNOWN attempt=$_cur_aid: paused waiting for unknown_resolved (timeout ${PUTO}s)"
      fi
      _elapsed=$((NOW - PAUSED_UNKNOWN_AT))
      if [ "$_elapsed" -ge "$PUTO" ]; then
        echo "LEDGER_PAUSED_UNKNOWN_TIMEOUT attempt=$_cur_aid elapsed=${_elapsed}s >= ${PUTO}s without resolution: stopping"
        LEDGER_HIT="unknown_timeout:PAUSED_UNKNOWN_TIMEOUT"
        note LEDGER_STOPPED_UNKNOWN
      fi
    else
      if [ -n "$PAUSED_UNKNOWN_AT" ]; then
        echo "LEDGER_PAUSED_UNKNOWN_CLEARED attempt=$PAUSED_UNKNOWN_AID resolved after $((NOW - PAUSED_UNKNOWN_AT))s"
        PAUSED_UNKNOWN_AT=""
        PAUSED_UNKNOWN_AID=""
      fi
    fi
    [ -n "$REASON" ] || LEDGER_HIT=
  fi
  [ -z "$REASON" ] || break
  _rem=$((WEND - NOW)); _s=$POLL; [ "$_rem" -lt "$_s" ] && _s=$_rem; [ "$_s" -ge 1 ] || _s=1
  sleep "$_s"
done
if [ "$SEG1" = pending ]; then _r=$REASON; smoke_eval; [ "$SEG1" = FAIL ] || REASON=$_r; fi   # last look at the ledger before stopping
SMOKE_N=0; SMOKE_CHK=n/a
[ "$SEG1" != off ] && [ -f "$EVID" ] && SMOKE_N=$(grep -c . "$EVID" 2>/dev/null)
if [ "$SEG1" = pending ]; then
  SEG1=INCOMPLETE
  [ -f "$EVID" ] && SMOKE_N=$(grep -c . "$EVID" 2>/dev/null)
  if [ "$SMOKE_N" -gt 0 ]; then SMOKE_CHK=$(python3 -I -B "$GATE" --evidence "$EVID" --n "$SMOKEN" --partial 2>&1 | grep -E '^GATE_(FAIL|RESULT)' | cut -d' ' -f2-3 | tr '\n' ';'); else SMOKE_CHK=no_rows; fi
fi
if [ "$HOLD_ON" = 1 ]; then HOLD_TOTAL=$((HOLD_TOTAL + $(date +%s) - HOLD_START)); fi   # pkg17: hold still on at stop: counted, sentinel left in place
T_TRIG=$(utc)
echo "TRIGGER reason=$REASON also=${ALSO:-none} sup_brake=${SB_DETAIL:-none} utc=$T_TRIG"

# ---- stop phase (K10): TERM only, fixed order ----
# phase 1 issuer (no new leases) -> drain: wait for in-flight txs to settle (read-only ledger, at most DRAINMAX s) -> phase 3 engine, then guards/probe -> phase 4 reconcile, obs-watch (last: they settle the in-flight txs).
# Every signal = TERM after the comm check (expected comm known, equal to the comm recorded while alive). No KILL, no restart, no escalation. Names with no known expected comm are never signalled.
declare -a NAMES=() PIDS=() COMMB=() ACTS=() EXPS=() PFILES=() PHS=()
phase_of() { case "$1" in issuer) echo 1;; engine|guard|rate-guard|brake-guard|feedprobe|probe|feedprobe-guard) echo 3;; reconcile|obs-watch) echo 4;; *) echo 3;; esac; }   # unknown-but-overridden names (--comm NAME=..) go with the guards
for f in $(list_pidfiles); do
  n=$(name_of "$f"); p=$(pid_of "$f"); e=$(expect_for "$n")
  NAMES+=("$n"); PFILES+=("$f"); EXPS+=("${e:-<unknown_name>}"); PHS+=("$(phase_of "$n")")
  if [ -z "$p" ]; then PIDS+=("-"); COMMB+=("-"); ACTS+=("SKIP_BAD_PIDFILE"); echo "SKIP $n pidfile $f not numeric"; continue; fi
  c=$(comm_of "$p")
  PIDS+=("$p"); COMMB+=("${c:-<none>}")
  if [ -z "$c" ]; then ACTS+=("ALREADY_GONE"); echo "ALREADY_GONE $n pid=$p"; continue; fi
  if [ -z "$e" ]; then ACTS+=("SKIP_UNKNOWN_NAME"); echo "NOT_SIGNALLED $n pid=$p comm=$c (no expected comm known for this pid-file name)"; continue; fi
  ACTS+=("PENDING_TERM")
done
[ -n "$PROBEPF" ] && [ ! -e "$PROBEPF" ] && echo "PROBE_NOT_VISIBLE $PROBEPF missing or not readable by this user: probe not handled here; live_stop.sh collects it"

term_phase() {   # $1 = phase number: TERM the entries of that phase (list order: engine first, then the rest), then wait up to GRACE s for them
  local ph=$1 k n p c e _sn i _any
  for k in "${!NAMES[@]}"; do
    [ "${PHS[$k]}" = "$ph" ] && [ "${ACTS[$k]}" = PENDING_TERM ] || continue
    n=${NAMES[$k]}; p=${PIDS[$k]}; e=$(expect_for "$n"); c=$(comm_of "$p")
    if [ -z "$c" ]; then ACTS[$k]=ALREADY_GONE; echo "ALREADY_GONE $n pid=$p"; continue; fi
    _sn=$(snapc_get "$n")
    if ! match "$c" "$e"; then ACTS[$k]=SKIP_COMM_MISMATCH; echo "NOT_SIGNALLED $n pid=$p comm=$c expected=$e"; continue; fi
    if [ -n "$_sn" ] && [ "$_sn" != "$p:$c" ]; then ACTS[$k]=SKIP_COMM_MISMATCH; echo "NOT_SIGNALLED $n pid=$p comm=$c differs from recorded $_sn"; continue; fi
    if kill -TERM "$p" 2>/dev/null; then ACTS[$k]=TERM_SENT; echo "TERM_SENT $n pid=$p comm=$c phase=$ph utc=$(utc)"; else ACTS[$k]=TERM_FAILED; echo "TERM_FAILED $n pid=$p"; fi
  done
  i=0
  while [ "$i" -lt "$GRACE" ]; do
    _any=0
    for k in "${!NAMES[@]}"; do
      if [ "${PHS[$k]}" = "$ph" ] && [ "${ACTS[$k]}" = TERM_SENT ] && [ -n "$(comm_of "${PIDS[$k]}")" ]; then _any=1; fi
    done
    [ "$_any" = 0 ] && break
    sleep 1; i=$((i+1))
  done
}

drain_wait() {   # read-only: wait until no in-flight tx in the ledger (settled, or receipt present in --receipts FILE), at most DRAINMAX s; sets DRAIN_ST / DRAIN_WAITED / DRAIN_NONCES
  local out rc w=0 tf=$HERE/ledger_pending.py
  if [ -z "$LEDGER" ] || [ ! -f "$LEDGER" ]; then DRAIN_ST=SKIPPED_NO_LEDGER; echo "DRAIN skipped: no readable --ledger (cannot prove settlement)"; return 0; fi
  [ -f "$tf" ] || { DRAIN_ST=SKIPPED_NO_HELPER; echo "DRAIN skipped: helper missing $tf"; return 0; }
  declare -a PA=(--ledger "$LEDGER" --since-rows "${LEDGER_N0:-0}"); [ -n "$RECEIPTS" ] && PA+=(--receipts "$RECEIPTS")
  while :; do
    out=$(python3 -I -B "$tf" "${PA[@]}" 2>&1); rc=$?
    echo "DRAIN_CHECK waited=${w}s rc=$rc $(echo "$out" | head -1 | cut -c1-200)"
    case "$rc" in
      0) DRAIN_ST=OK; DRAIN_NONCES=none; break;;
      5) DRAIN_ST=SKIPPED_UNKNOWN; DRAIN_NONCES=$(echo "$out" | sed -n 's/.* nonces=\([^ ]*\).*/\1/p' | head -1); echo "DRAIN skipped: ledger has an unknown tx (stopped for good; the reconciler cannot settle it)"; break;;
      4) DRAIN_NONCES=$(echo "$out" | sed -n 's/.* nonces=\([^ ]*\).*/\1/p' | head -1);;
      *) DRAIN_NONCES=unavailable;;
    esac
    if [ "$w" -ge "$DRAINMAX" ]; then DRAIN_ST=DRAIN_TIMEOUT; echo "DRAIN_TIMEOUT after ${w}s in-flight nonces=$DRAIN_NONCES: continuing the stop in order (TERM only, no KILL)"; break; fi
    _d=$DRAINPOLL; [ $((DRAINMAX - w)) -lt "$_d" ] && _d=$((DRAINMAX - w)); [ "$_d" -ge 1 ] || _d=1
    sleep "$_d"; w=$((w+_d))
  done
  DRAIN_WAITED=$w
  return 0
}

echo "STOP_PHASE 1 issuer"; term_phase 1
echo "STOP_PHASE drain max=${DRAINMAX}s"; drain_wait
echo "STOP_PHASE 3 engine+guards+probe"; term_phase 3
echo "STOP_PHASE 4 reconcile+obs-watch"; term_phase 4

ALL_OK=yes
LINES=()
for k in "${!NAMES[@]}"; do
  p=${PIDS[$k]}; st=n/a
  if [ "$p" != "-" ]; then
    ca=$(comm_of "$p"); if [ -z "$ca" ]; then st=gone; else st="alive(comm=$ca)"; fi
  fi
  case "${ACTS[$k]}" in
    TERM_SENT)
      if [ "$st" != gone ]; then ALL_OK=no; echo "WARN STILL_ALIVE_AFTER_TERM ${NAMES[$k]} pid=$p ${GRACE}s; NO KILL sent, paste this to the advisor"; fi;;
    ALREADY_GONE) ;;
    *) ALL_OK=no;;
  esac
  LINES+=("PROC name=${NAMES[$k]} pid=$p pidfile=${PFILES[$k]} expected_comm=${EXPS[$k]} comm_before=${COMMB[$k]} phase=${PHS[$k]} action=${ACTS[$k]} after=$st")
done
{
  echo "DONE=$(if [ "$REASON" = SUP_BRAKE ]; then echo SUP_BRAKE; elif [ "$REASON" = HEADLAG ]; then echo HEADLAG; elif [ "$SEG1" = INCOMPLETE ]; then echo SMOKE_INCOMPLETE; elif [ "$SEG1" = FAIL ]; then echo SMOKE_FAIL; elif [ "$DRAIN_ST" = DRAIN_TIMEOUT ]; then echo NO; elif [ "$ALL_OK" = yes ] && [ "${#NAMES[@]}" -gt 0 ]; then echo YES; else echo NO; fi) stopped_clean=$ALL_OK drain=$DRAIN_ST drain_waited_s=$DRAIN_WAITED drain_inflight_nonces=$DRAIN_NONCES smoke_submitted=$SMOKE_N smoke_needed=$SMOKEN smoke_partial_check=${SMOKE_CHK} smoke_excluded=${EX_CNT:-0} smoke_held_reserve_wei=${EX_WEI:-0} reason=$REASON trigger_utc=$T_TRIG done_utc=$(utc) tag=$TAG root=$ROOT window_end=$WEND grace_s=$GRACE drain_max_s=$DRAINMAX n_pidfiles=${#NAMES[@]} ledger_hit=${LEDGER_HIT:-none} headlag=${HL_DETAIL:-none} also=${ALSO:-none} sup_brake=${SB_DETAIL:-none} sup_state=${SB_STATE:-none} smoke=$SEG1 smoke_fail=${SEG1_DETAIL:-none} hold_sentinel=${HOLDF:-off} hold_count=$HOLD_COUNT hold_total_s=$HOLD_TOTAL hold_on_at_stop=$HOLD_ON paused_unknown_timeout_s=$PUTO release_hook=none auto_restart=never kill_sent=never"
   for l in "${LINES[@]}"; do echo "$l"; done
} > "$DONEF"
cat "$DONEF"
exit 0
