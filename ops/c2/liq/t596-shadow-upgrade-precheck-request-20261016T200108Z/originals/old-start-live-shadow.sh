#!/bin/bash
# G2 LIVE SHADOW (RECORD-ONLY) — MUST BE STARTED BY A HUMAN, in the foreground (tmux/screen). No systemd unit, no cron, no auto-restart.
# It never submits, never loads a production key, never connects anywhere except 172.31.20.134:9642 (relay WS), 172.31.20.134:8547 (node RPC, read-only) and (v3 nodestate) 172.31.20.134:8548 (the own node newHeads WebSocket, ONE connection, own ledger).
set -euo pipefail
BASE="${G2_SHADOW_BASE:-/home/ubuntu/ohio_research/g2_live_shadow}"   # install dir (bin/ config/ runs/ logs/ host-ledger/): must be created by a human beforehand; nothing is auto-created
CONF="${G2_SHADOW_CONF:-$BASE/config/live-shadow.conf}"
[ -r "$CONF" ] || { echo "missing config $CONF (copy config/live-shadow.conf.example and edit)"; exit 2; }
# shellcheck disable=SC1090
. "$CONF"
: "${G2_HOST_LEDGER_DIR:?set G2_HOST_LEDGER_DIR (0700 dir, the SAME for every relay connector on this host)}"
: "${G2_UNIVERSE_FILE:?set G2_UNIVERSE_FILE (pool universe registry JSON, schema g2-universe-v1, produced by tier-2 from the census)}"
: "${G2_UNIVERSE_SHA256:?set G2_UNIVERSE_SHA256 (the sha256 tier-1 approved for that file)}"
: "${G2_MAX_RSS_MB:=1200}"     # live host: aarch64, 2 vCPU, 3.8 GB
: "${G2_NICE:=10}"
[ "$(id -u)" != "0" ] || { echo "refusing to run as root"; exit 2; }
# fail-closed: every directory must already exist with owner=us and mode 0700 (the binary re-validates --allowed-root and the ledger dir itself)
for d in "$BASE" "$BASE/runs" "$BASE/logs" "$G2_HOST_LEDGER_DIR"; do
  [ -d "$d" ] && [ ! -L "$d" ] || { echo "missing/symlink directory $d — create it by hand first (checklist step 3), refusing to auto-create"; exit 2; }
  [ "$(stat -c %a "$d")" = "700" ] && [ "$(stat -c %u "$d")" = "$(id -u)" ] || { echo "$d must be mode 700 and owned by $(id -un)"; exit 2; }
done

# ---- a previous permanent stop (4xx / challenge) blocks every start until a human removes the flag after tier-1 approval
if [ -e "$BASE/PERMANENT_STOP.flag" ]; then echo "PERMANENT_STOP.flag present ($(cat "$BASE/PERMANENT_STOP.flag")): not starting. Report to tier-1; only tier-1 may authorise removing it."; exit 6; fi
# ---- single instance (flock held for the life of the process; fd 9 is inherited across exec)
exec 9>"$BASE/run.lock"
flock -n 9 || { echo "another g2-live-shadow instance already holds $BASE/run.lock"; exit 3; }
# ---- optional extra guard: legacy feed lock used by the old R4 / r040-rust-feed process (path to be CONFIRMED read-only first)
if [ -n "${G2_LEGACY_FEED_LOCK:-}" ]; then exec 8>>"$G2_LEGACY_FEED_LOCK"; flock -n 8 || { echo "legacy feed lock $G2_LEGACY_FEED_LOCK is held: the old feed process owns the relay connection. STOP and report to tier-1."; exit 4; }; fi

# ---- read-only preflight. No process-table scanning (V006): 9642 occupancy via `ss` WITHOUT -p; process existence only for KNOWN pid files.
if ss -Htn state established '( dport = :9642 )' 2>/dev/null | grep -q .; then
  echo "an ESTABLISHED connection to :9642 already exists on this host (details intentionally not listed)."
  echo "NOT starting (never open a second relay connection). Report to tier-1."; exit 4
fi
for pf in "$BASE/run.pid" ${G2_KNOWN_PIDFILES:-}; do
  [ -r "$pf" ] || continue
  pid="$(tr -dc '0-9' < "$pf" | head -c 10)"; [ -n "$pid" ] || continue
  if [ -n "$(ps -o pid= -p "$pid" 2>/dev/null)" ]; then
    echo "PID $pid (from $pf) is alive: comm=$(ps -o comm= -p "$pid" 2>/dev/null). NOT starting. Report to tier-1."; exit 4
  fi
done
# ---- the universe file defines WHAT is watched: it must exist, be a regular file (no symlink) and match the approved sha256; the sha is written to the start record (binary: LIVE_SHADOW_START.universe + runs/<id>/universe-loaded.json)
[ -f "$G2_UNIVERSE_FILE" ] && [ ! -L "$G2_UNIVERSE_FILE" ] || { echo "universe file $G2_UNIVERSE_FILE missing or a symlink"; exit 2; }
UNI_SHA="$(sha256sum "$G2_UNIVERSE_FILE" | cut -d' ' -f1)"
[ "$UNI_SHA" = "$G2_UNIVERSE_SHA256" ] || { echo "universe sha256 mismatch: file=$UNI_SHA approved=$G2_UNIVERSE_SHA256"; exit 5; }
echo "[start] universe $G2_UNIVERSE_FILE sha256=$UNI_SHA"
# ---- (v3.1b) registry schema decides what else is required. rh-pool-universe.v1 (R2 registry) = the registry file PLUS its evidence.jsonl: every pool field is re-checked against that evidence inside the binary,
#      so the evidence file is pinned by sha256 too (G2_UNIVERSE_EVIDENCE_SHA256, REQUIRED, mismatch = refuse). g2-universe-v1 (hand-made/test format) has no evidence file.
UNI_SCHEMA="$(grep -m1 -o '"schema"[[:space:]]*:[[:space:]]*"[^"]*"' "$G2_UNIVERSE_FILE" | head -1 | sed 's/^.*:[[:space:]]*"\(.*\)"$/\1/')"
EVARGS=()
case "$UNI_SCHEMA" in
  rh-pool-universe.v1)
    [ -n "${G2_UNIVERSE_EVIDENCE_SHA256:-}" ] || { echo "set G2_UNIVERSE_EVIDENCE_SHA256 (sha256 of the registry evidence.jsonl that tier-1 approved; the universe schema is rh-pool-universe.v1)"; exit 2; }
    case "$G2_UNIVERSE_EVIDENCE_SHA256" in *[!0-9a-f]*|"") echo "G2_UNIVERSE_EVIDENCE_SHA256 must be 64 lowercase hex"; exit 2;; esac
    [ "${#G2_UNIVERSE_EVIDENCE_SHA256}" = "64" ] || { echo "G2_UNIVERSE_EVIDENCE_SHA256 must be 64 lowercase hex"; exit 2; }
    EV_FILE="${G2_UNIVERSE_EVIDENCE_FILE:-$(dirname "$G2_UNIVERSE_FILE")/evidence.jsonl}"
    [ -f "$EV_FILE" ] && [ ! -L "$EV_FILE" ] || { echo "universe evidence file $EV_FILE missing or a symlink (rh-pool-universe.v1 needs it; set G2_UNIVERSE_EVIDENCE_FILE or put evidence.jsonl next to the universe file)"; exit 2; }
    EV_SHA="$(sha256sum "$EV_FILE" | cut -d' ' -f1)"
    [ "$EV_SHA" = "$G2_UNIVERSE_EVIDENCE_SHA256" ] || { echo "universe evidence sha256 mismatch: file=$EV_SHA approved=$G2_UNIVERSE_EVIDENCE_SHA256"; exit 5; }
    EVARGS=(--universe-evidence "$EV_FILE")
    echo "[start] universe evidence $EV_FILE sha256=$EV_SHA (schema $UNI_SCHEMA)"
    # (v3.1c) V3 storage layouts differ per pool implementation: the per-implementation layout table is REQUIRED for this schema and pinned by sha256 (pools of unknown layout are not loaded; there is no default layout)
    [ -n "${G2_UNIVERSE_LAYOUT_SHA256:-}" ] || { echo "set G2_UNIVERSE_LAYOUT_SHA256 (sha256 of layouts.json that tier-1 approved; schema rh-pool-universe.v1 has no default V3 layout)"; exit 2; }
    case "$G2_UNIVERSE_LAYOUT_SHA256" in *[!0-9a-f]*) echo "G2_UNIVERSE_LAYOUT_SHA256 must be 64 lowercase hex"; exit 2;; esac
    [ "${#G2_UNIVERSE_LAYOUT_SHA256}" = "64" ] || { echo "G2_UNIVERSE_LAYOUT_SHA256 must be 64 lowercase hex"; exit 2; }
    LAY_FILE="${G2_UNIVERSE_LAYOUT_FILE:-$(dirname "$G2_UNIVERSE_FILE")/layouts.json}"
    [ -f "$LAY_FILE" ] && [ ! -L "$LAY_FILE" ] || { echo "layout table $LAY_FILE missing or a symlink"; exit 2; }
    LAY_SHA="$(sha256sum "$LAY_FILE" | cut -d' ' -f1)"
    [ "$LAY_SHA" = "$G2_UNIVERSE_LAYOUT_SHA256" ] || { echo "layout table sha256 mismatch: file=$LAY_SHA approved=$G2_UNIVERSE_LAYOUT_SHA256"; exit 5; }
    EVARGS+=(--universe-layouts "$LAY_FILE")
    echo "[start] V3 layout table $LAY_FILE sha256=$LAY_SHA"
    # (v3.1d) per-token transfer-tax table (TAX GATE): REQUIRED for this schema, pinned by sha256. Pools with a TAXED / UNKNOWN-tax token never enter a candidate (shadow AND production).
    [ -n "${G2_UNIVERSE_TOKEN_TAX_SHA256:-}" ] || { echo "set G2_UNIVERSE_TOKEN_TAX_SHA256 (sha256 of token-tax.json that tier-1 approved; schema rh-pool-universe.v1 has no default tax assumption)"; exit 2; }
    case "$G2_UNIVERSE_TOKEN_TAX_SHA256" in *[!0-9a-f]*) echo "G2_UNIVERSE_TOKEN_TAX_SHA256 must be 64 lowercase hex"; exit 2;; esac
    [ "${#G2_UNIVERSE_TOKEN_TAX_SHA256}" = "64" ] || { echo "G2_UNIVERSE_TOKEN_TAX_SHA256 must be 64 lowercase hex"; exit 2; }
    TAX_FILE="${G2_UNIVERSE_TOKEN_TAX_FILE:-$(dirname "$G2_UNIVERSE_FILE")/token-tax.json}"
    [ -f "$TAX_FILE" ] && [ ! -L "$TAX_FILE" ] || { echo "token tax table $TAX_FILE missing or a symlink"; exit 2; }
    TAX_SHA="$(sha256sum "$TAX_FILE" | cut -d' ' -f1)"
    [ "$TAX_SHA" = "$G2_UNIVERSE_TOKEN_TAX_SHA256" ] || { echo "token tax table sha256 mismatch: file=$TAX_SHA approved=$G2_UNIVERSE_TOKEN_TAX_SHA256"; exit 5; }
    EVARGS+=(--universe-token-tax "$TAX_FILE")
    echo "[start] token tax table $TAX_FILE sha256=$TAX_SHA";;
  g2-universe-v1)
    [ -z "${G2_UNIVERSE_EVIDENCE_SHA256:-}" ] || echo "[start] NOTE: G2_UNIVERSE_EVIDENCE_SHA256 ignored (schema g2-universe-v1 has no evidence file)"
    [ -z "${G2_UNIVERSE_LAYOUT_SHA256:-}" ] || echo "[start] NOTE: G2_UNIVERSE_LAYOUT_SHA256 ignored (schema g2-universe-v1 = synthetic/test format, standard V3 layout)"
    [ -z "${G2_UNIVERSE_TOKEN_TAX_SHA256:-}" ] || echo "[start] NOTE: G2_UNIVERSE_TOKEN_TAX_SHA256 ignored (schema g2-universe-v1 uses the per-pool tax_free flag)";;
  *) echo "universe schema '$UNI_SCHEMA' not recognised (expected rh-pool-universe.v1 or g2-universe-v1)"; exit 2;;
esac
# production hard gate: only pools the registry marks production_eligible=true are loaded; the process refuses to start if none is. Default 0 = shadow (loads all, RECORDS eligibility per candidate leg).
case "${G2_REQUIRE_ELIGIBLE:-0}" in 0) RQARGS=();; 1) RQARGS=(--require-eligible); echo "[start] --require-eligible ON (production gate)";; *) echo "G2_REQUIRE_ELIGIBLE must be 0 or 1"; exit 2;; esac
[ -x "$BASE/bin/g2-live-shadow" ] || { echo "missing $BASE/bin/g2-live-shadow"; exit 2; }
( cd "$BASE" && grep -v -e DEPLOY-CHECKLIST -e AARCH64-BUILD-ONLY SHA256SUMS | sha256sum -c - ) || { echo "SHA256SUMS mismatch"; exit 5; }   # binary, scripts, config only

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)"
WD="$BASE/runs/$RUN_ID"                                   # created by the binary (0700); must not exist
NSARGS=()
if [ "${G2_NODESTATE:-1}" = "1" ]; then NSARGS=(--node-ws-url "${G2_NODE_WS_URL:-ws://172.31.20.134:8548}" --nodestate-read-mode "${G2_NODESTATE_READ_MODE:-receipts}"); echo "[start] nodestate ENABLED: node newHeads WS ${G2_NODE_WS_URL:-ws://172.31.20.134:8548}, read mode ${G2_NODESTATE_READ_MODE:-receipts}"; else echo "[start] nodestate DISABLED (G2_NODESTATE=0)"; fi
# informational only (the node may legitimately serve other clients): does this host already hold a WS to the node newHeads port? details intentionally not listed
if ss -Htn state established '( dport = :8548 )' 2>/dev/null | grep -q .; then echo "[start] NOTE: an ESTABLISHED connection to :8548 already exists on this host (maybe another client). The nodestate connector still opens ONE connection, gated by its own ledger."; fi
FXARGS=(--fullexec "${G2_FULLEXEC:-1}" --fullexec-diff-quarantine "${G2_FULLEXEC_DIFF_QUARANTINE:-3}")
[ "${G2_FULLEXEC:-1}" = "1" ] || [ "${G2_NODESTATE:-1}" = "1" ] || { echo "G2_FULLEXEC=0 requires G2_NODESTATE=1 (nothing would run)"; exit 2; }
echo "[start] fullexec=${G2_FULLEXEC:-1} (0 = nodestate-only; the relay feed is still read for the lag measurement), diff-quarantine=${G2_FULLEXEC_DIFF_QUARANTINE:-3}"
OFF=()
[ -n "${G2_L2_BLOCK_OFFSET:-}" ] && OFF=(--l2-block-offset "$G2_L2_BLOCK_OFFSET")
# ---- (v3.1b) the Stage-A budget sockets live at $WD/uds/budget.sock and $WD/nodestate/uds/budget.sock; sockaddr_un.sun_path holds 107 bytes + NUL (the binary refuses >=108: "UDS path exceeds Linux sockaddr_un limit")
UDS_LONGEST="$WD/nodestate/uds/budget.sock"; UDS_LEN="$(printf '%s' "$UDS_LONGEST" | LC_ALL=C wc -c | tr -d ' ')"
[ "$UDS_LEN" -le 107 ] || { echo "UDS path would be $UDS_LEN bytes (limit 107): $UDS_LONGEST -- shorten G2_SHADOW_BASE (/runs/RUN_ID adds 22 bytes, the socket suffix 26; default install dir = 89 bytes). Refusing to start."; exit 2; }
echo "[start] longest UDS path $UDS_LEN bytes (<=107 ok)"
echo "$WD" > "$BASE/run.workdir"
echo "[start] $RUN_ID record-only, nice=$G2_NICE, rss_cap=${G2_MAX_RSS_MB}MB, ledger=$G2_HOST_LEDGER_DIR, work_dir=$WD"
ulimit -c 0
# env -i: no inherited environment (the binary also refuses any key-like variable NAME). Run as a child (no exec) so the exit code can be inspected; NO restart loop exists.
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C \
  nice -n "$G2_NICE" "$BASE/bin/g2-live-shadow" \
  --allowed-root "$BASE/runs" --work-dir "$WD" --ledger-dir "$G2_HOST_LEDGER_DIR" --v2-fees "$BASE/config/v2_fee_table.toml" \
  --relay-url "${G2_RELAY_URL:-ws://172.31.20.134:9642}" --rpc-url "${G2_RPC_URL:-http://172.31.20.134:8547}" \
  "${OFF[@]}" "${NSARGS[@]}" "${FXARGS[@]}" --universe "$G2_UNIVERSE_FILE" "${EVARGS[@]}" "${RQARGS[@]}" --word-radius "${G2_WORD_RADIUS:-2}" --max-rss-mb "$G2_MAX_RSS_MB" --rollup-secs "${G2_ROLLUP_SECS:-3600}" --mode shadow \
  >>"$BASE/logs/$RUN_ID.out" 2>>"$BASE/logs/$RUN_ID.err" &
CHILD=$!
echo "$CHILD" > "$BASE/run.pid"
RC=0; wait "$CHILD" || RC=$?
echo "[exit] $RUN_ID rc=$RC"
if [ "$RC" = "4" ]; then
  echo "$RUN_ID $(date -u +%FT%TZ) rc=4 PERMANENT_STOP" > "$BASE/PERMANENT_STOP.flag"
  echo "PERMANENT STOP (4xx/challenge/ledger). Wrote $BASE/PERMANENT_STOP.flag. DO NOT restart. Report to tier-1."
fi
exit "$RC"
