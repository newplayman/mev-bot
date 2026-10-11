#!/usr/bin/env python3
"""Build a dated R041 carry closure from pinned local evidence, then run both validators."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

PINNED_RELATIVE = Path("ops/t2/liq/T001/R041-LIVE-EVIDENCE")
REQUIRED = (
    "budget-carry-settlements.jsonl", "budget-ledger.json", "budget-source-manifest.json",
    "prior-canonical-budget-closure.json", "journal-r041-live.jsonl", "canonical-evidence.json",
    "r028-live-config.json", "results-r041.json", "r041-summary.json",
)
HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text())


def decimal(value, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"UNKNOWN: {label} is not decimal") from None
    if not result.is_finite() or result < 0:
        raise ValueError(f"UNKNOWN: {label} is negative or nonfinite")
    return result


def hexint(value, label: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        raise ValueError(f"UNKNOWN: malformed {label}")
    return int(value, 16)


def jsonl(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f"UNKNOWN: malformed JSONL {path.name}:{number}") from None
        if not isinstance(row, dict):
            raise ValueError(f"UNKNOWN: non-object JSONL {path.name}:{number}")
        rows.append(row)
    return rows


def prepare(source_dir: Path, out: Path, dated_utc: str, *, today: str | None = None) -> dict:
    if date.fromisoformat(dated_utc).isoformat() != dated_utc:
        raise ValueError("UNKNOWN: date must be YYYY-MM-DD")
    today = today or datetime.now(timezone.utc).date().isoformat()
    if dated_utc != today:
        raise ValueError(f"UNKNOWN: requested date {dated_utc} differs from UTC date {today}")
    missing = [name for name in REQUIRED if not (source_dir / name).is_file()]
    if missing:
        raise ValueError(f"UNKNOWN: missing pinned input(s): {','.join(missing)}")

    carry_path = source_dir / "budget-carry-settlements.jsonl"
    carry_raw = carry_path.read_bytes()
    carry = jsonl(carry_path)
    if not carry:
        raise ValueError("UNKNOWN: prior trusted carry has no rows")
    seen = set()
    seen_hashes = set()
    carry_sum = Decimal(0)
    carry_today = Decimal(0)
    for row in carry:
        key = (row.get("task_run_id"), row.get("nonce"))
        if not isinstance(key[0], str) or type(key[1]) is not int or key in seen:
            raise ValueError("UNKNOWN: malformed or duplicate prior carry identity")
        seen.add(key)
        if row.get("status") != "SETTLED":
            raise ValueError("UNKNOWN: prior carry contains a non-settled status")
        tx_hash = str(row.get("result", row.get("transaction_hash", ""))).lower()
        if not HASH_RE.fullmatch(tx_hash) or tx_hash in seen_hashes:
            raise ValueError("UNKNOWN: prior carry transaction hash missing or counted more than once")
        seen_hashes.add(tx_hash)
        spend = decimal(row.get("spend_usd"), "prior carry spend")
        carry_sum += spend
        match = re.search(r"(20\d{6})T", key[0])
        if not match:
            raise ValueError("UNKNOWN: prior carry run date absent")
        run_date = f"{match.group(1)[:4]}-{match.group(1)[4:6]}-{match.group(1)[6:8]}"
        if run_date == dated_utc:
            carry_today += spend

    prior_ledger = load_json(source_dir / "budget-ledger.json")
    prior_day = str(prior_ledger.get("through_utc", ""))[:10]
    prior_day_sum = Decimal(0)
    for row in carry:
        stamp = re.search(r"(20\d{6})T", row["task_run_id"])
        if stamp:
            d = stamp.group(1)
            if f"{d[:4]}-{d[4:6]}-{d[6:8]}" == prior_day:
                prior_day_sum += decimal(row.get("spend_usd"), "prior carry day spend")
    if (prior_ledger.get("coverage_complete") is not True
            or decimal(prior_ledger.get("cumulative_settled_usd"), "prior aggregate carry") != carry_sum
            or decimal(prior_ledger.get("today_settled_usd"), "prior day carry") != prior_day_sum):
        raise ValueError("UNKNOWN: trusted aggregate carry does not equal locally preserved carry rows")
    source_proof = prior_ledger.get("source_journal", {})
    if not isinstance(source_proof.get("path"), str) or not HASH_RE.fullmatch("0x" + str(source_proof.get("sha256", ""))):
        raise ValueError("UNKNOWN: aggregate carry source proof path/SHA malformed")
    manifest = load_json(source_dir / "budget-source-manifest.json")
    if not isinstance(manifest, list) or not manifest or any(
            not isinstance(x, dict) or not isinstance(x.get("path"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", str(x.get("sha256", ""))) for x in manifest):
        raise ValueError("UNKNOWN: historical source manifest malformed")

    journal = jsonl(source_dir / "journal-r041-live.jsonl")
    results = load_json(source_dir / "results-r041.json").get("results")
    canonical = load_json(source_dir / "canonical-evidence.json")
    summary = load_json(source_dir / "r041-summary.json")
    config = load_json(source_dir / "r028-live-config.json")
    if not isinstance(results, list) or not isinstance(canonical.get("receipts"), dict):
        raise ValueError("UNKNOWN: results or canonical receipts missing")
    run_ids = {r.get("task_run_id") for r in journal if r.get("status") == "SETTLED"}
    if len(run_ids) != 1 or not all(isinstance(x, str) for x in run_ids):
        raise ValueError("UNKNOWN: R041 settled run identity missing or conflicting")
    run_id = next(iter(run_ids))
    settled_by_nonce = {}
    receipt_rows = {}
    for row in journal:
        nonce = row.get("nonce")
        if type(nonce) is not int or row.get("task_run_id") != run_id:
            continue
        if row.get("status") == "SETTLED":
            settled_by_nonce.setdefault(nonce, []).append(row)
        elif row.get("status") == "RECEIPT":
            receipt_rows.setdefault(nonce, []).append(row)
    result_by_nonce = {}
    for row in results:
        nonce = row.get("nonce")
        if type(nonce) is not int or nonce in result_by_nonce:
            raise ValueError("UNKNOWN: result nonce missing or duplicated")
        result_by_nonce[nonce] = row
    nonces = list(range(236, 256))
    if set(settled_by_nonce) != set(nonces) or set(result_by_nonce) != set(nonces):
        raise ValueError("UNKNOWN: R041 SETTLED/results do not cover each nonce 236..255 exactly")

    eth_upper = decimal(config.get("eth_usd_upper_bound"), "configured ETH/USD upper bound")
    if eth_upper <= 0:
        raise ValueError("UNKNOWN: configured ETH/USD upper bound is zero")
    eoa = str(config.get("eoa", "")).lower()
    closure = load_json(source_dir / "prior-canonical-budget-closure.json")
    derived = closure.get("derived_settlements")
    if not isinstance(derived, list):
        raise ValueError("UNKNOWN: prior canonical closure missing settlement list")
    new_closure = []
    new_journal_rows = []
    checked = []
    total = Decimal(0)
    for nonce in nonces:
        settled = settled_by_nonce[nonce]
        recs = receipt_rows.get(nonce, [])
        result = result_by_nonce[nonce]
        if len(settled) != 1 or len(recs) != 1:
            raise ValueError(f"UNKNOWN: nonce {nonce} lacks unique SETTLED/RECEIPT rows")
        settlement, rrow = settled[0], recs[0]
        tx_hash = result.get("tx_hash")
        if not isinstance(tx_hash, str) or not HASH_RE.fullmatch(tx_hash):
            raise ValueError(f"UNKNOWN: nonce {nonce} result tx hash malformed")
        if tx_hash.lower() in seen_hashes:
            raise ValueError(f"UNKNOWN: nonce {nonce} transaction hash was already counted")
        seen_hashes.add(tx_hash.lower())
        if str(settlement.get("result", "")).lower() != tx_hash.lower() or str(rrow.get("result", "")).lower() != tx_hash.lower():
            raise ValueError(f"UNKNOWN: nonce {nonce} journal/result hash conflict")
        receipt = canonical["receipts"].get(tx_hash.lower()) or canonical["receipts"].get(tx_hash)
        if not isinstance(receipt, dict):
            raise ValueError(f"UNKNOWN: nonce {nonce} canonical receipt absent")
        if (str(receipt.get("transactionHash", "")).lower() != tx_hash.lower()
                or str(receipt.get("from", "")).lower() != eoa
                or str(receipt.get("to", "")).lower() != eoa
                or hexint(receipt.get("status"), "receipt status") != 1
                or not isinstance(receipt.get("blockHash"), str) or not HASH_RE.fullmatch(receipt["blockHash"])):
            raise ValueError(f"UNKNOWN: nonce {nonce} receipt status/hash/identity invalid")
        block_number = hexint(receipt.get("blockNumber"), "receipt block number")
        tx_index = hexint(receipt.get("transactionIndex"), "receipt transaction index")
        gas = hexint(receipt.get("gasUsed"), "receipt gasUsed")
        gas_l1 = hexint(receipt.get("gasUsedForL1"), "receipt gasUsedForL1")
        effective = hexint(receipt.get("effectiveGasPrice"), "receipt effectiveGasPrice")
        if (hexint(receipt.get("gasUsed"), "receipt gasUsed") != rrow.get("gas_used")
                or gas_l1 != rrow.get("gas_used_for_l1") or effective != rrow.get("effective_gas_price")):
            raise ValueError(f"UNKNOWN: nonce {nonce} receipt gas fields conflict with journal")
        block = next((b for b in canonical.get("canonical_blocks", [])
                      if isinstance(b, dict) and hexint(b.get("number"), "canonical block number") == block_number), None)
        if not block or str(block.get("hash", "")).lower() != receipt["blockHash"].lower():
            raise ValueError(f"UNKNOWN: nonce {nonce} receipt block hash is not in canonical evidence")
        if not isinstance(block.get("transactions"), list) or tx_index >= len(block["transactions"]):
            raise ValueError(f"UNKNOWN: nonce {nonce} tx index absent from canonical block")
        tx_item = block["transactions"][tx_index]
        listed_hash = tx_item.get("hash") if isinstance(tx_item, dict) else tx_item
        if not isinstance(listed_hash, str) or listed_hash.lower() != tx_hash.lower():
            raise ValueError(f"UNKNOWN: nonce {nonce} transaction not at canonical receipt index")
        if isinstance(tx_item, dict) and (
                hexint(tx_item.get("nonce"), "transaction nonce") != nonce
                or str(tx_item.get("blockHash", "")).lower() != receipt["blockHash"].lower()
                or hexint(tx_item.get("transactionIndex"), "transaction index") != tx_index
                or hexint(tx_item.get("value"), "transaction value") != 0
                or str(tx_item.get("input", "")).lower() != "0x"):
            raise ValueError(f"UNKNOWN: nonce {nonce} canonical transaction nonce/hash/index/value/input mismatch")
        spend = Decimal(gas * effective) / Decimal(10**18) * eth_upper
        journal_spend = decimal(settlement.get("spend_usd"), f"nonce {nonce} settled spend")
        result_spend = decimal(result.get("settled_spend_usd"), f"nonce {nonce} result spend")
        if spend != journal_spend or spend != result_spend:
            raise ValueError(f"UNKNOWN: nonce {nonce} calculated spend differs from journal/results")
        total += spend
        settlement_row = {"task_run_id": run_id, "nonce": nonce, "status": "SETTLED",
                          "spend_usd": str(spend), "transaction_hash": tx_hash.lower(),
                          "budget_record_kind": "canonical_receipt_settlement",
                          "original_journal_status": "SETTLED", "receipt": receipt,
                          "canonical_block_hash": receipt["blockHash"], "derived_utc": rrow["timestamp_utc"]}
        new_closure.append(settlement_row)
        new_journal_rows.append({"task_run_id": run_id, "nonce": nonce, "status": "SETTLED",
                                 "spend_usd": str(spend), "result": tx_hash.lower()})
        checked.append({"nonce": nonce, "transaction_hash": tx_hash.lower(),
                        "block_hash": receipt["blockHash"], "gas_used": gas,
                        "gas_used_for_l1": gas_l1, "effective_gas_price": effective,
                        "spend_usd": str(spend)})

    expected_sum = decimal(summary.get("gas_usd_upper"), "R041 summary gas upper")
    if total != expected_sum:
        raise ValueError("UNKNOWN: recomputed R041 receipt spend differs from summary gas upper")
    full_closure = {"purpose": "carry-forward with source canonical closure and R041 receipt closure; journal sources preserved",
                    "derived_settlements": derived + new_closure,
                    "source_proofs": {"prior_closure_sha256": sha256(source_dir / "prior-canonical-budget-closure.json"),
                                      "prior_carry_sha256": sha256(carry_path),
                                      "prior_aggregate_ledger_sha256": sha256(source_dir / "budget-ledger.json"),
                                      "prior_source_manifest_sha256": sha256(source_dir / "budget-source-manifest.json"),
                                      "r041_journal_sha256": sha256(source_dir / "journal-r041-live.jsonl"),
                                      "r041_canonical_evidence_sha256": sha256(source_dir / "canonical-evidence.json")}}
    combined = carry_raw.rstrip(b"\n") + b"\n" + b"\n".join(json.dumps(x, sort_keys=True, separators=(",", ":")).encode() for x in new_journal_rows) + b"\n"
    out.mkdir(parents=True, exist_ok=True)
    combined_path = out / "budget-carry-cumulative.jsonl"
    closure_path = out / "canonical-closure-cumulative.json"
    combined_path.write_bytes(combined)
    closure_path.write_text(json.dumps(full_closure, sort_keys=True, indent=2) + "\n")
    sources = {name: sha256(source_dir / name) for name in REQUIRED}
    proof = {"schema": "r046-budget-source-proof-v1", "date_utc": dated_utc,
             "prior_aggregate_source": source_proof, "prior_aggregate_cumulative_usd": str(carry_sum),
             "prior_aggregate_today_usd": str(carry_today), "prior_source_manifest": manifest,
             "prior_source_manifest_sha256": sha256(source_dir / "budget-source-manifest.json"),
             "input_sha256": sources, "carry_sha256": sha256(combined_path),
             "closure_sha256": sha256(closure_path), "r041_settled_count": len(checked),
             "r041_receipt_checks": checked, "r041_settled_usd": str(total)}
    (out / "budget-source-proof.json").write_text(json.dumps(proof, sort_keys=True, indent=2) + "\n")
    return {"carry": combined_path, "closure": closure_path, "proof": out / "budget-source-proof.json",
            "prior_cumulative": carry_sum, "r041_spend": total}


def run(source_dir: Path, out: Path, dated_utc: str) -> dict:
    prepared = prepare(source_dir, out, dated_utc)
    validation_journal = out / "empty-validation-journal.jsonl"
    validation_journal.write_text("")
    stage_output = out / "stage-budget-cli.json"
    ledger_path = out / "budget-ledger-cumulative.json"
    cmd = [sys.executable, "-m", "scripts.liq_wsnet.r046_runpack", "stage-budget",
           "--dated-utc", dated_utc, "--carry-journal", str(prepared["carry"]),
           "--closure", str(prepared["closure"]), "--output-journal", str(prepared["carry"]),
           "--output-ledger", str(ledger_path), "--validation-journal", str(validation_journal),
           "--output", str(stage_output)]
    # stage_budget_ledger requires independent source/output paths. Keep staged source as a distinct copy.
    staged_source = out / "budget-carry-validator-input.jsonl"
    staged_source.write_bytes(prepared["carry"].read_bytes())
    cmd[cmd.index("--carry-journal") + 1] = str(staged_source)
    cmd[cmd.index("--output-journal") + 1] = str(out / "budget-carry-cli-output.jsonl")
    proc = subprocess.run(cmd, text=True, capture_output=True, check=False)
    (out / "stage-budget-cli.stdout").write_text(proc.stdout)
    (out / "stage-budget-cli.stderr").write_text(proc.stderr)
    if proc.returncode != 0:
        raise ValueError(f"UNKNOWN: stage-budget CLI exit={proc.returncode}: {proc.stdout.strip()} {proc.stderr.strip()}")
    from scripts.liq_wsnet.r028_trigger_runner import validate_budget_ledger
    checked = validate_budget_ledger(ledger_path, validation_journal, utc_today=dated_utc)
    computed = prepared["prior_cumulative"] + prepared["r041_spend"]
    if checked["cumulative_spent"] != computed:
        raise ValueError("UNKNOWN: original runner budget validator cumulative differs from receipt recomputation")
    if Decimal(str(checked["today_spent"])) != Decimal(0):
        raise ValueError("UNKNOWN: dated ledger expected zero new-day spend, validator returned nonzero")
    proof = load_json(prepared["proof"])
    proof["stage_budget_cli"] = {"returncode": proc.returncode, "stdout": proc.stdout.strip(),
                                 "ledger_sha256": sha256(ledger_path), "source_journal_sha256": sha256(out / "budget-carry-cli-output.jsonl")}
    proof["original_budget_validator"] = {"status": "PASS", "cumulative_spent_usd": str(checked["cumulative_spent"]),
                                          "today_spent_usd": str(checked["today_spent"]),
                                          "settled_rows": checked["settled_rows"]}
    (out / "budget-source-proof.json").write_text(json.dumps(proof, sort_keys=True, indent=2) + "\n")
    (out / "budget-crosscheck-proof.json").write_text(json.dumps({
        "computed_cumulative_usd": str(computed), "stage_cli_cumulative_usd": proof["original_budget_validator"]["cumulative_spent_usd"],
        "difference_usd": str(checked["cumulative_spent"] - computed),
        "computed_today_usd": "0", "validator_today_usd": str(checked["today_spent"]),
        "settled_rows": checked["settled_rows"], "status": "PASS"}, sort_keys=True, indent=2) + "\n")
    return {"status": "PASS", "out": str(out), "cumulative_usd": str(checked["cumulative_spent"]),
            "today_usd": str(checked["today_spent"]), "settled_rows": checked["settled_rows"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dated-utc", required=True)
    args = parser.parse_args(argv)
    try:
        result = run(args.source_dir, args.out, args.dated_utc)
    except Exception as exc:
        result = {"status": "UNKNOWN", "reason": f"{type(exc).__name__}: {exc}"}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "budget-result.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("status") == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
