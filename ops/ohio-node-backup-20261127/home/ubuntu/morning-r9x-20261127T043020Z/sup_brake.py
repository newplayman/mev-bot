#!/usr/bin/env python3
# sup_brake.py -- K11: supervisor's INDEPENDENT second brake (SUP_BRAKE). READ-ONLY on ledger/receipts. No signing, no sending, no process action (the supervisor does the TERM).
# K11 update:
#   unknown attempt: if on-chain receipt exists (old tx mined later), it is COUNTED in brake (revert / consec / spend);
#   only if receipt is missing (no receipt yet or unmined) is it skipped as unknown.
import argparse, json, os, sys, time

def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--since-rows", type=int, default=0)
    ap.add_argument("--receipts")
    ap.add_argument("--rpc-env")
    ap.add_argument("--cache")
    ap.add_argument("--consec-max", type=int, default=35)
    ap.add_argument("--fail-cap-wei", type=int, default=654676734170000)
    ap.add_argument("--spend-scope", choices=["all", "revert"], default="all")
    ap.add_argument("--max-fetch", type=int, default=8)
    ap.add_argument("--rpc-min-interval-s", type=float, default=0.25)
    ap.add_argument("--table", action="store_true")
    a = ap.parse_args()

    def die(m):
        print("SUP_BRAKE_ERROR " + m)
        sys.exit(2)

    def hx(v):
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, int):
            return v
        try:
            return int(v, 16) if str(v).lower().startswith("0x") else int(v)
        except Exception:
            return None

    def norm(r):
        if isinstance(r, dict) and isinstance(r.get("result"), dict):
            r = r["result"]
        if not (isinstance(r, dict) and r.get("transactionHash")):
            return None
        s, g, p = hx(r.get("status")), hx(r.get("gasUsed")), hx(r.get("effectiveGasPrice"))
        if s not in (0, 1) or g is None or p is None:
            return None
        return {"tx": str(r["transactionHash"]).lower(), "status": s, "gas": g, "price": p}

    rec = {}
    def load_jsonish(path):
        raw = open(path, "rb").read().decode()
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
        return objs

    try:
        if a.receipts:
            for o in load_jsonish(a.receipts):
                n = norm(o)
                if n:
                    rec[n["tx"]] = n
        if a.cache and os.path.exists(a.cache):
            for o in load_jsonish(a.cache):
                if isinstance(o, dict) and "tx" in o and "status" in o:
                    rec.setdefault(o["tx"], o)
    except Exception as e:
        die("receipts/cache unreadable: %s" % type(e).__name__)

    if not a.receipts and not a.rpc_env:
        die("need --receipts FILE and/or --rpc-env NAME")

    try:
        rows = [json.loads(l) for l in open(a.ledger, "rb").read().splitlines() if l.strip()]
    except Exception as e:
        die("ledger unreadable: %s" % type(e).__name__)

    rows = rows[a.since_rows:]
    order, by = [], {}
    for e in rows:
        aid = e.get("attempt_id")
        ev = e.get("event")
        if not aid:
            continue
        d = by.setdefault(aid, {})
        d.setdefault(ev, e)
        if ev == "stop" and str(e.get("reason", "")).startswith("SUBMIT_UNKNOWN"):
            d["_stop_unknown"] = True
        if ev == "submit_started" and aid not in order:
            order.append(aid)

    _last = [0.0]
    fetched = [0]
    def fetch(tx):
        import urllib.request
        url = os.environ.get(a.rpc_env or "")
        if not url:
            return None
        w = a.rpc_min_interval_s - (time.time() - _last[0])
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()
        fetched[0] += 1
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionReceipt", "params": [tx]}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "sup-brake/1"})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                res = json.loads(resp.read().decode()).get("result")
        except Exception as e:
            print("SUP_BRAKE_WARN rpc fetch failed %s" % type(e).__name__)
            return None
        n = norm(res) if isinstance(res, dict) else None
        if n and a.cache:
            with open(a.cache, "a") as f:
                f.write(json.dumps(n, sort_keys=True) + "\n")
        return n

    consec = maxc = counted = unknown = pending = 0
    spend = spend_f = 0
    trip = []
    trip_at = None

    for idx, aid in enumerate(order, 1):
        d = by[aid]
        sub = d.get("submitted")
        ss = d["submit_started"]
        is_unknown = ("unknown" in d) or d.get("_stop_unknown")
        tx = str((sub or {}).get("tx_hash") or ss.get("expected_tx_hash") or "").lower()
        r = rec.get(tx)
        if r is None and tx and a.rpc_env and fetched[0] < a.max_fetch:
            r = fetch(tx)
            if r:
                rec[tx] = r

        # K11: if unknown attempt has receipt, COUNT it in brake; only skip if NO receipt
        if is_unknown and r is None:
            unknown += 1
            continue

        if r is None:
            pending += 1
            continue

        counted += 1
        fee = r["gas"] * r["price"]
        if r["status"] == 0:
            consec += 1
            spend_f += fee
        else:
            consec = 0

        if a.spend_scope == "all" or r["status"] == 0:
            spend += fee
        maxc = max(maxc, consec)
        if a.table:
            print("SUP_ROW n=%d attempt=%s status=%d consec=%d fee_wei=%d spend_cum_wei=%d" % (idx, aid, r["status"], consec, fee, spend))
        if not trip:
            if a.consec_max > 0 and consec >= a.consec_max:
                trip.append("SUP_BRAKE_CONSEC")
            if a.fail_cap_wei > 0 and spend >= a.fail_cap_wei:
                trip.append("SUP_BRAKE_SPEND")
            if trip:
                trip_at = (idx, aid, consec, spend)

    print("SUP_BRAKE_STATE consec=%d max_consec=%d spend_wei=%d spend_failed_wei=%d counted=%d attempts=%d unknown=%d pending=%d scope=%s consec_max=%d fail_cap_wei=%d"
          % (consec, maxc, spend, spend_f, counted, len(order), unknown, pending, a.spend_scope, a.consec_max, a.fail_cap_wei))
    if trip:
        for c in trip:
            print("SUP_BRAKE_FAIL %s at_n=%d attempt=%s consec=%d spend_wei=%d" % ((c,) + trip_at))
        sys.exit(1)
    sys.exit(0)

try:
    _main()
except SystemExit:
    raise
except BaseException as _e:
    print("SUP_BRAKE_ERROR uncaught %s" % type(_e).__name__)
    sys.exit(2)
