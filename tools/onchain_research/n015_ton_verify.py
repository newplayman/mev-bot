#!/usr/bin/env python3
"""Offline TON evidence checks and strict-cycle criterion counterexamples.

Raw TON block records do not expose a complete signer-owned token balance
ledger or decoded DEX invocation trace. Such records are classified UNKNOWN.
"""
import hashlib
import json
import os
import sys

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TON/20261010T204320Z-high-luna"
RAW = os.path.join(DATA_DIR, "rpc_raw")
CANDIDATES = os.path.join(DATA_DIR, "candidates_reviewed.json")


def strict_cycle(record):
    """Return (bool|None, reasons); unknown fields never silently become zero."""
    required = ("actor", "balance_owner", "asset_deltas", "dex_swap_invocations")
    missing = [key for key in required if key not in record]
    if missing:
        return None, ["missing:" + ",".join(missing)]
    actor, deltas = record["actor"], record["asset_deltas"]
    if record["balance_owner"] != actor:
        return False, ["balance-ledger-owner-mismatch"]
    if not isinstance(deltas, dict) or not isinstance(record["dex_swap_invocations"], list):
        return None, ["invalid-ledger-shape"]
    tolerance = record.get("dust_tolerance", {})
    if not isinstance(tolerance, dict) or any(float(x) < 0 for x in tolerance.values()):
        return False, ["invalid-dust-tolerance"]
    a = record.get("asset_a")
    if a not in deltas:
        return None, ["asset-A-missing"]
    net_a = float(deltas[a])
    out_a = float(record.get("asset_a_outgoing", 0))
    in_a = float(record.get("asset_a_incoming", 0))
    if out_a <= 0 or in_a <= 0 or net_a <= 0:
        return False, ["asset-A-not-paid-and-returned-with-positive-net"]
    for asset, net in deltas.items():
        if asset == a:
            continue
        if abs(float(net)) > float(tolerance.get(asset, 0)):
            return False, ["intermediate-net-outside-dust:" + asset]
    invocations = record["dex_swap_invocations"]
    if len(invocations) < 2 or any(x.get("actor") != actor or not x.get("actual", False) for x in invocations):
        return False, ["fewer-than-two-actual-actor-owned-dex-invocations"]
    return True, ["all-criterion-fields-satisfied"]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify():
    synthetic = [
        {"actor":"alice","balance_owner":"alice","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":10.2,"asset_deltas":{"TON":0.2,"JET":0.0001},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"alice","actual":True},{"actor":"alice","actual":True}]},
        {"actor":"alice","balance_owner":"alice","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":10.2,"asset_deltas":{"TON":0.2,"JET":1},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"alice","actual":True},{"actor":"alice","actual":True}]},
        {"actor":"alice","balance_owner":"alice","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":10.2,"asset_deltas":{"TON":0.2,"JET":0},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"bob","actual":True},{"actor":"alice","actual":True}]},
        {"actor":"alice","balance_owner":"bob","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":10.2,"asset_deltas":{"TON":0.2,"JET":0},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"alice","actual":True},{"actor":"alice","actual":True}]},
        {"actor":"alice","balance_owner":"alice","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":9,"asset_deltas":{"TON":-1,"JET":0},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"alice","actual":True},{"actor":"alice","actual":True}]},
        {"actor":"alice","balance_owner":"alice","asset_a":"TON","asset_a_outgoing":10,"asset_a_incoming":10.2,"asset_deltas":{"TON":0.2,"JET":0},"dust_tolerance":{"JET":0.001},"dex_swap_invocations":[{"actor":"alice","actual":True}]},
    ]
    expected = [True, False, False, False, False, False]
    observed = [strict_cycle(x)[0] for x in synthetic]
    assert observed == expected, (observed, expected)
    print(f"synthetic criterion counterexamples: PASS positive={observed.count(True)} negative={observed.count(False)} unknown={observed.count(None)}")
    candidates = json.load(open(CANDIDATES))
    checked = []
    for c in candidates:
        paths = [os.path.join(RAW, f) for f in os.listdir(RAW) if f.startswith(f"block_{c['seqno']}_")]
        if not paths:
            checked.append({"cand_id":c["cand_id"],"classification":"UNKNOWN","reason":"raw-block-missing"})
            continue
        path = paths[0]
        raw = open(path,"rb").read()
        block = json.loads(raw)
        txs = block.get("result",{}).get("transactions",[])
        idx = c["index_in_block"]
        if idx >= len(txs):
            checked.append({"cand_id":c["cand_id"],"classification":"UNKNOWN","reason":"index-out-of-range","raw_sha256":sha(path)})
            continue
        tx = txs[idx]
        account = tx.get("account", "")
        actual_hash = tx.get("transaction_id",{}).get("hash", "")
        derived = ""
        if actual_hash:
            import base64
            derived = base64.b64decode(actual_hash + "==").hex()
        assert account.lower() == c["account"].lower(), f"{c['cand_id']}: account mismatch"
        assert derived.lower() == c["tx_hash_hex"].lower(), f"{c['cand_id']}: tx hash mismatch"
        assert sha(path) == c["raw_cache_sha256"], f"{c['cand_id']}: raw SHA mismatch"
        verdict, why = strict_cycle({"actor":account})
        assert verdict is None
        checked.append({"cand_id":c["cand_id"],"classification":"UNKNOWN","reason":"owned-asset-ledger-and-decoded-dex-invocations-missing","tx_hash_verified":True,"account_verified":True,"raw_sha256":sha(path),"fee_nanoton":int(tx.get("fee",0)),"balance_assertion":"unavailable-from-this-raw-schema"})
    print(f"real frozen candidates: {len(checked)}")
    for c in checked:
        print(f"{c['cand_id']} {c['classification']} raw_sha256={c.get('raw_sha256','MISSING')} tx_hash_verified={c.get('tx_hash_verified',False)} account_verified={c.get('account_verified',False)} fee_nanoton={c.get('fee_nanoton','UNKNOWN')} balance={c.get('balance_assertion','UNKNOWN')} reason={c['reason']}")
    print("strict-cycle real sample count: UNKNOWN (criterion evidence absent; UNKNOWN excluded from any zero/count claim)")


if __name__ == "__main__":
    verify()
