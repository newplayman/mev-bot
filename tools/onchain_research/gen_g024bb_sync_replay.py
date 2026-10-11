#!/usr/bin/env python3
"""Offline replay of the fixed G024AU/AV receipt set with parent M comparison."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
OUT = DATA / "g024bb/out"
sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure as current  # noqa: E402
from tools.onchain_research import gen_g024ba_real_fixture as ba  # noqa: E402


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    old_path = OUT / "cycle_closure_09828cae_snapshot.py"
    old_source = subprocess.run(["git", "show", "09828cae:tools/onchain_research/cycle_closure.py"],
                                cwd=ROOT, check=True, capture_output=True).stdout
    old_path.write_bytes(old_source)
    spec = importlib.util.spec_from_file_location("cycle_closure_parent_09828cae", old_path)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    m_path = ROOT / "tools/onchain_research/cycle_closure.py"
    old_sha = hashlib.sha256(old_source).hexdigest()
    new_sha = sha(m_path)
    inputs, pairs, skipped = ba.scan()
    before_after, independent, selected = [], [], []
    for item in pairs:
        row, tx, receipt = item["row"], item["row"]["tx"], item["row"]["receipt"]
        saved = copy.deepcopy((tx, receipt))
        chain_value = row.get("namespace", {}).get("chain", row.get("chain", "unknown"))
        # Namespace and chain remain separate; never stringify an entire namespace dict.
        chain = str(chain_value) if not isinstance(chain_value, dict) else "unknown"
        pre = old.analyze(tx, receipt, chain=chain)
        post = current.analyze(tx, receipt, chain=chain)
        if saved != (tx, receipt):
            raise RuntimeError("analyzer mutated source pair")
        flows = ba.independent_flows(tx, receipt) if current.hxint(receipt.get("status")) == 1 else {}
        if not ba._m_matches_independent(post, flows):
            raise RuntimeError("actor ledgers differ from BA independent Transfer accounting")
        sync_logs = []
        for ordinal, log in enumerate(receipt.get("logs", [])):
            if log.get("topics", [None])[0] == current.SYNC:
                sync_logs.append({"ordinal": ordinal, "logIndex": log.get("logIndex"),
                                  "reserve0_raw": str(int(log["data"][2:66], 16)),
                                  "reserve1_raw": str(int(log["data"][66:130], 16))})
        rowout = {"sample_id": row.get("sample_id", "UNKNOWN"), "index": str(item["index"]),
                  "pair_sha256": ba.pair_sha(tx, receipt), "source_bindings": item["bindings"],
                  "before": {"observed_token_cycle": pre["observed_token_cycle"], "swap_event_count": pre["swap_event_count"], "unknown_reasons": pre["unknown_reasons"]},
                  "after": {"observed_token_cycle": post["observed_token_cycle"], "swap_event_count": post["swap_event_count"],
                            "informational_events": post.get("informational_events", []), "unknown_reasons": post["unknown_reasons"]},
                  "independent_actor_flows": flows, "ledger_match": True, "sync_receipt_locators": sync_logs}
        before_after.append(rowout)
        independent.append({"sample_id": rowout["sample_id"], "pair_sha256": rowout["pair_sha256"],
                            "flows": flows, "ledger_match": True})
        if post["observed_token_cycle"] is True and post["swap_event_count"] >= 2 and ba._positive(post, flows):
            selected.append({"sample_id": rowout["sample_id"], "pair_sha256": rowout["pair_sha256"],
                             "copied_pair": {"tx": tx, "receipt": receipt}, "source_bindings": item["bindings"]})
    if len(pairs) != 17:
        raise RuntimeError(f"expected 17 fixed source pairs, got {len(pairs)}")
    payloads = {
        "before_after.json": {"parent_baseline": "09828cae", "old_m_source_sha256": old_sha,
                               "new_m_source_sha256": new_sha, "rows": before_after},
        "independent_actor_flows.json": independent,
        "coverage.json": {"status": "OBSERVED_REAL_POSITIVE" if selected else "NOT_FOUND",
                          "positive_status": "TESTED" if selected else "NOT_TESTED", "positive_count": len(selected),
                          "pair_count": len(pairs), "input_files": inputs, "skipped": skipped,
                          "source_pair_limit": 100, "final_fixture_limit": 3,
                          "final_fixture_count": min(len(selected), 3),
                          "selected_fixtures": selected[:3],
                          "sync_log_count": sum(len(x["sync_receipt_locators"]) for x in before_after),
                          "sync_integer_decode_sample": [x for r in before_after for x in r["sync_receipt_locators"]][:2],
                          "full_closure": "UNKNOWN: no complete internal/native trace, valuation or FX evidence",
                          "identity": "UNKNOWN: Sync topic identifies shape only"}}
    for name, obj in payloads.items():
        (OUT / name).write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    manifest = {"parent_baseline": "09828cae", "old_m_source_sha256": old_sha,
                "new_m_source_sha256": new_sha, "ba_helper_source_sha256": sha(ROOT / "tools/onchain_research/gen_g024ba_real_fixture.py"),
                "replay_source_sha256": sha(Path(__file__)), "inputs": inputs,
                "outputs": {p.name: sha(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name != "inputoutputSHAmanifest.json"}}
    summary = {"pair_count": len(pairs), "sync_logs": payloads["coverage.json"]["sync_log_count"],
               "positive_status": payloads["coverage.json"]["positive_status"],
               "positive_count": len(selected), "old_m_source_sha256": old_sha,
               "new_m_source_sha256": new_sha, "output": str(OUT)}
    (OUT / "stdout.json").write_text(json.dumps(summary, sort_keys=True) + "\n")
    manifest["outputs"]["stdout.json"] = sha(OUT / "stdout.json")
    (OUT / "inputoutputSHAmanifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
