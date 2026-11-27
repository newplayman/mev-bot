#!/usr/bin/env python3
# smoke_adapter.py -- K11: REAL ledger rows (rh-arb-extension-ledger/v1) + on-chain receipts -> smoke evidence jsonl for smoke_gate.py.
# READ-ONLY on the ledger and the receipts input. No signing, no sending.
# K11 semantics (pkg15):
#   - Exclude NOT_MINED resolved attempts (unknown + unknown_resolved NOT_MINED + no settled + no receipt):
#     do NOT count towards the first N txs; written to EVID.excluded.jsonl; prints NOT_MINED_EXCLUDED ...
#   - Still fail: unknown with stop row.
#   - Paused unknown without resolution: emit nothing and do not fail (evaluated next poll).
#   - Old hash mined later (receipt present): treated as normal attempt.
#   - Superseded new attempt on same nonce: marked SUPERSEDED (not failed).
import argparse, json, os, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--ledger", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--excluded")
ap.add_argument("--receipts")
ap.add_argument("--rpc-env")
ap.add_argument("--since-rows", type=int, default=0)
ap.add_argument("--max-attempts", type=int, default=3)
ap.add_argument("--gas-budget", type=int)
ap.add_argument("--rpc-min-interval-s", type=float, default=0.25)
ap.add_argument("--raw-out")
ap.add_argument("--pending-grace-s", type=int, default=120)
ap.add_argument("--now-ns", type=int)
a = ap.parse_args()

def die(m):
    print("ADAPTER_ERROR " + m)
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

def load_receipts(path):
    rec = {}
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
    for r in objs:
        if isinstance(r, dict) and isinstance(r.get("result"), dict):
            r = r["result"]
        if isinstance(r, dict) and r.get("transactionHash"):
            rec[str(r["transactionHash"]).lower()] = r
    return rec

_last = [0.0]
RAW = []
def rpc_call(url, method, params, timeout=8):
    import urllib.request
    w = a.rpc_min_interval_s - (time.time() - _last[0])
    if w > 0:
        time.sleep(w)
    _last[0] = time.time()
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "smoke-adapter/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        res = json.loads(resp.read().decode()).get("result")
    RAW.append({"method": method, "params": params, "result": res})
    return res

def fetch_rpc(env_name, tx_hash):
    url = os.environ.get(env_name)
    if not url:
        raise RuntimeError("env var %s empty" % env_name)
    r = rpc_call(url, "eth_getTransactionReceipt", [tx_hash])
    if not isinstance(r, dict):
        return None
    t = rpc_call(url, "eth_getTransactionByHash", [tx_hash])
    if isinstance(t, dict) and "nonce" in t:
        r = dict(r)
        r["nonce"] = t["nonce"]
    return r

def main():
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
        if ev == "stop":
            d["_stop"] = e
            if str(e.get("reason", "")).startswith("SUBMIT_UNKNOWN"):
                d["_stop_unknown"] = True
        if e.get("nonce") is not None:
            d.setdefault("_nonce", e.get("nonce"))
        if ev == "submit_started" and aid not in order:
            order.append(aid)

    # Find settled attempts per nonce to identify superseded attempts
    settled_by_nonce = {}
    for aid, d in by.items():
        if "settled" in d:
            n = d.get("_nonce")
            if n is not None:
                settled_by_nonce[n] = aid

    rec = {}
    if a.receipts:
        try:
            rec = load_receipts(a.receipts)
        except Exception as e:
            die("receipts unreadable: %s" % type(e).__name__)
    elif not a.rpc_env:
        die("need --receipts FILE or --rpc-env NAME")

    now_ns = a.now_ns if a.now_ns is not None else int(time.time() * 1e9)
    grace_ns = a.pending_grace_s * 1_000_000_000

    out = []
    excluded = []
    pending = 0

    for aid in order:
        if len(out) >= a.max_attempts:
            break
        d = by[aid]
        ss = d["submit_started"]
        sub = d.get("submitted")
        st = d.get("settled")
        rs = d.get("reserve")
        has_stop = ("stop" in d) or d.get("_stop_unknown", False)
        has_unk = "unknown" in d
        has_res = "unknown_resolved" in d
        res_type = (d.get("unknown_resolved") or {}).get("resolution")

        tx = (sub or {}).get("tx_hash") or ss.get("expected_tx_hash")
        tx_str = str(tx).lower() if tx else ""
        nonce_val = hx((sub or ss).get("nonce"))

        # Look up receipt
        r = rec.get(tx_str) if tx_str else None
        if r is None and tx_str and a.rpc_env:
            try:
                r = fetch_rpc(a.rpc_env, tx)
                if r:
                    rec[tx_str] = r
            except Exception as e:
                print("ADAPTER_WARN rpc fetch failed attempt=%s %s" % (aid, type(e).__name__))
                r = None

        # Condition 1: Exclude NOT_MINED resolved attempt
        # (has unknown, has unknown_resolved resolution==NOT_MINED, no settled, no receipt, and no stop)
        if has_unk and has_res and res_type == "NOT_MINED" and (st is None) and (r is None) and (not has_stop):
            mc_wei = hx(rs.get("max_cost_wei")) if rs else 0
            ex_row = {
                "attempt_id": aid,
                "nonce": nonce_val,
                "tx_hash": tx,
                "reserve_wei": mc_wei,
                "reserve_state": "HELD_PENDING"
            }
            excluded.append(ex_row)
            print("NOT_MINED_EXCLUDED attempt=%s nonce=%s tx=%s reserve_wei=%s reserve_state=HELD_PENDING"
                  % (aid, nonce_val, tx, mc_wei))
            continue  # Does not count towards the first N txs; do not break prefix!

        # Check if attempt is resolved: has unknown_resolved, or self settled, or another attempt on same nonce settled
        is_settled_self = (st is not None)
        is_superseded = (nonce_val in settled_by_nonce and settled_by_nonce[nonce_val] != aid)
        is_resolved_unk = has_res or is_settled_self or is_superseded

        # Condition 2: Paused unknown without resolution (no stop, no resolution, no receipt)
        # "暂停中未解除 unknown 不出行也不判失败（下一轮再评）"
        # 已了结的 unknown 不算暂停中
        if has_unk and (not is_resolved_unk) and (not has_stop) and (r is None):
            pending += 1
            break  # Stop prefix traversal; evaluated next poll

        # Condition 3: Still fail: unknown with stop row
        if has_stop and (has_unk or d.get("_stop_unknown")):
            row = {
                "attempt_id": aid,
                "nonce_ledger": nonce_val,
                "nonce_chain": None,
                "receipt": None,
                "submit_unknown": True,
                "gas_used": None,
                "gas_budget": a.gas_budget,
                "fee_ledger": None,
                "fee_chain": None,
                "tx_hash_ok": None
            }
            out.append(row)
            continue

        # Condition 4: Superseded attempt on same nonce (another attempt already settled this nonce)
        if nonce_val in settled_by_nonce and settled_by_nonce[nonce_val] != aid and (st is None) and (r is None):
            # Superseded new attempt on same nonce, not failed
            row = {
                "attempt_id": aid,
                "nonce_ledger": nonce_val,
                "nonce_chain": None,
                "receipt": "superseded",
                "superseded": True,
                "submit_unknown": False,
                "gas_used": None,
                "gas_budget": a.gas_budget,
                "fee_ledger": None,
                "fee_chain": None,
                "tx_hash_ok": None
            }
            out.append(row)
            continue

        # Condition 5: Normal attempt (or old hash mined later with receipt)
        t0 = (sub or {}).get("accepted_unix_ns") or ss.get("started_unix_ns") or 0
        aged = (now_ns - t0) > grace_ns
        final = (st is not None) or (r is not None and st is not None) or aged
        if not final:
            pending += 1
            break  # Prefix only

        row = {
            "attempt_id": aid,
            "nonce_ledger": nonce_val,
            "nonce_chain": None,
            "receipt": None,
            "submit_unknown": False if (r is not None or st is not None) else bool(has_unk or (sub is None and r is None)),
            "gas_used": None,
            "gas_budget": None,
            "fee_ledger": hx((st or {}).get("actual_fee_wei")),
            "fee_chain": None,
            "tx_hash_ok": None
        }
        eff_r = r
        if eff_r is None and st and isinstance(st.get("receipt_binding"), dict):
            eff_r = st.get("receipt_binding")

        if eff_r is not None:
            g = hx(eff_r.get("gasUsed") if "gasUsed" in eff_r else eff_r.get("gas_used"))
            p = hx(eff_r.get("effectiveGasPrice") if "effectiveGasPrice" in eff_r else eff_r.get("effective_gas_price_wei"))
            s = hx(eff_r.get("status"))
            row["nonce_chain"] = hx(eff_r.get("nonce") or nonce_val)
            row["receipt"] = "success" if s == 1 else ("reverted" if s == 0 else None)
            row["gas_used"] = g
            row["fee_chain"] = g * p if (g is not None and p is not None) else None
            tx_h = eff_r.get("transactionHash") or eff_r.get("transaction_hash") or eff_r.get("tx_hash")
            row["tx_hash_ok"] = (str(tx_h).lower() == tx_str) if tx_h else True
            if a.gas_budget is not None:
                row["gas_budget"] = a.gas_budget
            elif rs and hx(rs.get("max_cost_wei")) is not None and p:
                row["gas_budget"] = hx(rs.get("max_cost_wei")) // p
        elif a.gas_budget is not None:
            row["gas_budget"] = a.gas_budget

        out.append(row)

    # Write evidence output
    tmp = a.out + ".tmp"
    with open(tmp, "w") as f:
        for r in out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, a.out)

    # Write excluded output
    ex_file = a.excluded if a.excluded else (a.out.rsplit(".jsonl", 1)[0] + ".excluded.jsonl")
    tmp_ex = ex_file + ".tmp"
    with open(tmp_ex, "w") as f:
        for ex in excluded:
            f.write(json.dumps(ex, sort_keys=True) + "\n")
    os.replace(tmp_ex, ex_file)

    if a.raw_out and RAW:
        with open(a.raw_out, "x") as f:
            for r in RAW:
                f.write(json.dumps(r, sort_keys=True) + "\n")

    print("ADAPTER_OK attempts_in_ledger=%d emitted=%d excluded=%d pending=%d since_rows=%d"
          % (len(order), len(out), len(excluded), pending, a.since_rows))

if __name__ == "__main__":
    main()
