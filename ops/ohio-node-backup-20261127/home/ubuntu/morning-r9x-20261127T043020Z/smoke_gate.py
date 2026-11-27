#!/usr/bin/env python3
# smoke_gate.py -- K11 smoke (first N txs of the formal run) mechanical gate; derived from K9 smoke_gate.py.
# READ-ONLY, no network, no signing. Never looks at PnL.
# usage: python3 -I -B smoke_gate.py --evidence FILE --n N [--stamps FILE] [--partial] [--excluded FILE]
import argparse, json, os, sys

ap = argparse.ArgumentParser()
ap.add_argument("--evidence", required=True)
ap.add_argument("--n", type=int, required=True)
ap.add_argument("--stamps")
ap.add_argument("--partial", action="store_true")
ap.add_argument("--excluded")
a = ap.parse_args()

fails = []
def F(code, msg):
    fails.append(code)
    print("GATE_FAIL %s %s" % (code, msg))

rows = []
try:
    for ln in open(a.evidence, "rb").read().splitlines():
        if ln.strip():
            rows.append(json.loads(ln))
except Exception as e:
    print("GATE_FAIL ROW_BAD evidence unreadable: %s" % e)
    sys.exit(1)

# Process excluded file if given
excluded_rows = []
if a.excluded and os.path.exists(a.excluded):
    try:
        for ln in open(a.excluded, "rb").read().splitlines():
            if ln.strip():
                excluded_rows.append(json.loads(ln))
    except Exception as e:
        F("ROW_BAD", "excluded unreadable: %s" % e)

excluded_count = len(excluded_rows)
held_reserve_wei = sum(int(r.get("reserve_wei", 0)) for r in excluded_rows)
if a.excluded:
    print("EXCLUDED_RESERVE count=%d held_reserve_wei=%d" % (excluded_count, held_reserve_wei))
    if excluded_count > 2:
        F("EXCLUDED_TOO_MANY", "count=%d > 2" % excluded_count)

if not a.partial and len(rows) < a.n:
    F("ROWS_COUNT", "rows=%d want>=%d" % (len(rows), a.n))

rows = rows[:a.n]

if a.stamps and not a.partial:
    try:
        sn = sum(1 for l in open(a.stamps, "rb") if l.strip())
    except Exception as e:
        sn = -1
    if sn < a.n:
        F("STAMPS_COUNT", "stamps_lines=%d want>=%d" % (sn, a.n))

prev_nonce = None
for i, r in enumerate(rows, 1):
    try:
        aid = r.get("attempt_id", "?")
        # Check if attempt is superseded (not failed!)
        if r.get("superseded") is True or r.get("receipt") == "superseded":
            # SUPERSEDED attempt does not fail gate checks
            continue

        if r.get("receipt") not in ("success", "reverted"):
            F("RECEIPT_MISSING", "row=%d attempt=%s receipt=%r" % (i, aid, r.get("receipt")))

        nl, nc = r.get("nonce_ledger"), r.get("nonce_chain")
        if not (isinstance(nl, int) and isinstance(nc, int) and not isinstance(nl, bool) and nl == nc):
            F("NONCE_MISMATCH", "row=%d attempt=%s ledger=%r chain=%r" % (i, aid, nl, nc))

        if r.get("tx_hash_ok") is False:
            F("TX_HASH_MISMATCH", "row=%d attempt=%s" % (i, aid))

        if r.get("submit_unknown") is not False:
            F("SUBMIT_UNKNOWN", "row=%d attempt=%s value=%r" % (i, aid, r.get("submit_unknown")))

        g, b = r.get("gas_used"), r.get("gas_budget")
        if not (isinstance(g, int) and isinstance(b, int) and g <= b):
            F("GAS_OVER_BUDGET", "row=%d attempt=%s gas_used=%r budget=%r" % (i, aid, g, b))

        fl, fc = r.get("fee_ledger"), r.get("fee_chain")
        if not (isinstance(fl, int) and isinstance(fc, int) and fl == fc):
            F("SPEND_MISMATCH", "row=%d attempt=%s fee_ledger=%r fee_chain=%r" % (i, aid, fl, fc))

        if prev_nonce is not None and isinstance(nl, int) and nl != prev_nonce + 1:
            F("NONCE_NOT_CONSECUTIVE", "row=%d attempt=%s nonce=%r prev=%r" % (i, aid, nl, prev_nonce))
        if isinstance(nl, int):
            prev_nonce = nl
    except Exception as e:
        F("ROW_BAD", "row=%d %s" % (i, e))

print("GATE_RESULT %s rows=%d n=%d fails=%d partial=%d EXCLUDED=%d HELD_RESERVE_WEI=%d"
      % ("PASS" if not fails else "FAIL", len(rows), a.n, len(fails), int(a.partial), excluded_count, held_reserve_wei))
sys.exit(0 if not fails else 1)
