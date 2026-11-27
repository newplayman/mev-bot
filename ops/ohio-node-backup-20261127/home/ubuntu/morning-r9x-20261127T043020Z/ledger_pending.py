#!/usr/bin/env python3
# ledger_pending.py -- K11: READ-ONLY in-flight (pending) check on the extension ledger, used by live_supervisor.sh drain phase. No signing/sending/process action.
# In-flight attempt = attempt_id (rows[--since-rows:]) that has a submit_started row and NO settled row, and (if --receipts FILE given) whose tx hash has no receipt in that file.
#   tx hash = submitted.tx_hash else submit_started.expected_tx_hash. Receipt file: jsonl/JSON list, bare receipts or {"result":{...}} wrappers (only entries with transactionHash).
# K11 semantics (pkg15):
#   - Attempts with an unresolved unknown (unknown row without matching unknown_resolved, or stop SUBMIT_UNKNOWN) => ledger is stopped for good: reported as UNKNOWN, rc 5.
#   - Attempts with unknown_resolved (and no receipt, no settled) => HELD_RESERVE: listed separately, NOT counted as in-flight, does NOT trigger rc 5.
#   - In-flight txs with no resolution and no receipt => still waited as in-flight (rc 4).
# stdout: LEDGER_PENDING n=<k> nonces=<csv|none> unknown=<0|1> held_reserve_n=<m> held_nonces=<csv|none> held_reserve_wei=<wei> ;
# rc 0 = none in-flight (even if HELD_RESERVE present), 4 = in-flight pending, 5 = unresolved unknown present, 2 = error.
import argparse, json, sys

ap = argparse.ArgumentParser()
ap.add_argument("--ledger", required=True)
ap.add_argument("--since-rows", type=int, default=0)
ap.add_argument("--receipts")
a = ap.parse_args()

def die(m):
    print("LEDGER_PENDING_ERROR " + m)
    sys.exit(2)

try:
    rows = [json.loads(l) for l in open(a.ledger, "rb").read().splitlines() if l.strip()]
except Exception as e:
    die("ledger unreadable: %s" % type(e).__name__)

rows = rows[a.since_rows:]
have = set()
if a.receipts:
    try:
        raw = open(a.receipts, "rb").read().decode()
        objs = []
        try:
            j = json.loads(raw)
            objs = j if isinstance(j, list) else [j]
        except Exception:
            for ln in raw.splitlines():
                if ln.strip():
                    try:
                        objs.append(json.loads(ln))
                    except Exception:
                        pass
        for o in objs:
            if isinstance(o, dict) and isinstance(o.get("result"), dict):
                o = o["result"]
            if isinstance(o, dict) and o.get("transactionHash"):
                have.add(str(o["transactionHash"]).lower())
    except Exception as e:
        die("receipts unreadable: %s" % type(e).__name__)

by, order = {}, []
# Track all events per attempt
for e in rows:
    aid = e.get("attempt_id")
    ev = e.get("event")
    if not aid:
        continue
    d = by.setdefault(aid, {})
    d.setdefault(ev, e)
    if ev == "stop":
        d["_stop"] = e
        if str(e.get("reason", "")).startswith("SUBMIT_UNKNOWN"):
            d["_stop_unknown"] = True
    if e.get("nonce") is not None:
        d.setdefault("_nonce", e.get("nonce"))
    if ev == "submit_started" and aid not in order:
        order.append(aid)

# Evaluate unresolved unknown:
# Any attempt that has unknown or stop:SUBMIT_UNKNOWN
# A unknown is resolved if:
#   - has unknown_resolved and NO stop row
#   - OR it has its own settled row
#   - OR another attempt on the same nonce has settled row
settled_nonces = {d.get("_nonce") for d in by.values() if "settled" in d and d.get("_nonce") is not None}

unresolved_unknowns = []
for aid, d in by.items():
    is_unk = ("unknown" in d) or d.get("_stop_unknown", False)
    if is_unk:
        if "_stop" not in d:
            self_settled = "settled" in d
            same_nonce_settled = d.get("_nonce") in settled_nonces
            if ("unknown_resolved" in d) or self_settled or same_nonce_settled:
                continue
        unresolved_unknowns.append(aid)

has_unresolved_unknown = len(unresolved_unknowns) > 0

pend = []
held_reserve = []

for aid in order:
    d = by[aid]
    if "settled" in d:
        continue
    # If another attempt on same nonce already settled, this attempt is superseded and not pending
    if d.get("_nonce") in settled_nonces:
        continue
    tx = str((d.get("submitted") or {}).get("tx_hash") or d["submit_started"].get("expected_tx_hash") or "").lower()
    if tx and tx in have:
        continue
    # Check if this attempt is resolved without settled and without receipt
    if ("unknown_resolved" in d) and ("_stop" not in d):
        # HELD_RESERVE: not counted as in-flight
        mc = int((d.get("reserve") or {}).get("max_cost_wei") or 0)
        held_reserve.append((aid, d.get("_nonce"), mc))
        continue
    pend.append(d.get("_nonce"))

held_nonces_str = ",".join(str(n) for _, n, _ in held_reserve) if held_reserve else "none"
held_reserve_wei = sum(mc for _, _, mc in held_reserve)

print("LEDGER_PENDING n=%d nonces=%s unknown=%d held_reserve_n=%d held_nonces=%s held_reserve_wei=%d" % (
    len(pend),
    ",".join(str(n) for n in pend) if pend else "none",
    1 if has_unresolved_unknown else 0,
    len(held_reserve),
    held_nonces_str,
    held_reserve_wei
))

if has_unresolved_unknown:
    sys.exit(5)
elif pend:
    sys.exit(4)
else:
    sys.exit(0)
