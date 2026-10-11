#!/usr/bin/env python3
"""Offline, ledger-bound decoder for frozen JSON-RPC eth_call responses."""

import argparse
import csv
import hashlib
import json
import pathlib
import re
from collections import defaultdict

UNKNOWN = "UNKNOWN"
TERMINAL = {"OK", "SUCCESS", "HTTP_ERROR", "ERROR", "FAILED", "STOPPED_429", "TIMEOUT"}
CANDIDATE_SIGNATURES = (
    "quoteExactInputSingle(address,address,uint24,uint256,uint160)",
    "liquidity()",
    "convertToAssets(uint256)",
)
REQUEST_ID_FIELDS = ("jsonrpc_request_id", "request_id", "rpc_id")


def keccak256(data):
    from Crypto.Hash import keccak

    h = keccak.new(digest_bits=256)
    h.update(data)
    return h.digest()


def selector(signature):
    return keccak256(signature.encode("ascii"))[:4].hex()


def parse_calldata(value):
    """Validate JSON-RPC Data and retain packed/non-word tails without guessing ABI."""
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", value):
        raise ValueError("calldata_not_even_jsonrpc_data")
    raw = value[2:].lower()
    has_selector = len(raw) >= 8
    selector_hex = "0x" + raw[:8] if has_selector else UNKNOWN
    params_hex = raw[8:] if has_selector else raw
    words = ["0x" + params_hex[i : i + 64] for i in range(0, len(params_hex) // 64 * 64, 64)]
    tail = params_hex[len(words) * 64 :]
    return {
        "calldata": value,
        "selector": selector_hex,
        "selector_status": "PRESENT" if has_selector else "NO_SELECTOR",
        "parameter_words": words,
        "parameter_tail_hex": "0x" + tail if tail else "",
        "parameter_decode_status": "ABI_UNKNOWN_WITH_TAIL" if tail else ("ABI_UNKNOWN" if has_selector else "NO_SELECTOR"),
    }


def decode_words(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", value):
        raise ValueError("return_not_even_0x_hex")
    raw = value[2:]
    if len(raw) % 64:
        raise ValueError("malformed_return_word_length")
    return [int(raw[i : i + 64], 16) for i in range(0, len(raw), 64)]


def decode_dynamic_string_candidate(value):
    """Return a structural string candidate without assigning an ABI type."""
    words = decode_words(value)
    if len(words) < 2:
        return None
    raw = value[2:]
    offset = words[0]
    if offset % 32 or offset + 32 > len(raw) // 2:
        return None
    n = int(raw[offset * 2 : (offset + 32) * 2], 16)
    start, end = (offset + 32) * 2, (offset + 32) * 2 + n * 2
    if end > len(raw):
        return None
    try:
        text = bytes.fromhex(raw[start:end]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    return {"text_candidate": text, "abi_type": UNKNOWN, "status": "STRUCTURALLY_VALID_CANDIDATE"}


def _request_id(row):
    for field in REQUEST_ID_FIELDS:
        if field in row and row[field] is not None:
            return row[field]
    return None


def _json_load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(root, out, max_files=600):
    root, out = pathlib.Path(root), pathlib.Path(out)
    if max_files < 1:
        raise ValueError("max_files must include at least ledger.jsonl")
    out.mkdir(parents=True, exist_ok=True)
    ledger = root / "ledger.jsonl"
    ledger_bytes = ledger.read_bytes()
    rows, malformed = [], []
    for n, line in enumerate(ledger_bytes.decode("utf-8", "replace").splitlines(), 1):
        try:
            rows.append((n, json.loads(line)))
        except Exception:
            malformed.append(n)

    # The budget counts the ledger and original raw inputs. No launch/dispatch/summary samples.
    candidates = sorted((p for p in (root / "raw").rglob("*") if p.is_file()), key=lambda p: str(p))
    selected_raw = candidates[: max(0, max_files - 1)]
    selected = [ledger, *selected_raw]
    selected_set = {p.resolve() for p in selected}
    digests = {p.resolve(): hashlib.sha256(p.read_bytes()).hexdigest() for p in selected}

    groups = defaultdict(list)
    for n, row in rows:
        key = (str(row.get("caller")), str(row.get("call_id")), str(row.get("started_at_utc")))
        groups[key].append((n, row))
    body_users = defaultdict(int)
    for key, entries in groups.items():
        for _, row in entries:
            if row.get("raw_path"):
                body_users[str(pathlib.Path(row["raw_path"]).resolve())] += 1

    attempts, exclusions = [], []
    for key, entries in sorted(groups.items()):
        pre = [(n, r) for n, r in entries if r.get("status") == "PENDING"]
        post = [(n, r) for n, r in entries if r.get("status") in TERMINAL]
        reasons = []
        if len(pre) != 1:
            reasons.append("pre_count_not_one")
        if len(post) != 1:
            reasons.append("post_count_not_one")
        q = pre[0][1] if len(pre) == 1 else {}
        p = post[0][1] if len(post) == 1 else {}
        if pre and post and any(q.get(field) != p.get(field) for field in ("method", "url", "params")):
            reasons.append("request_binding_conflict")
        if p.get("method") != "eth_call" or p.get("is_rpc") is not True:
            reasons.append("request_not_eth_call")
        params = p.get("params") if isinstance(p.get("params"), dict) else {}
        if not isinstance(p.get("params"), dict):
            reasons.append("params_missing_or_malformed")
        code = p.get("status_code")
        if code is not None and (not isinstance(code, int) or isinstance(code, bool) or not 200 <= code < 300):
            reasons.append("http_status_code_not_success")
        if p.get("status") not in {"SUCCESS", "OK"}:
            reasons.append("http_or_transport_status_not_success")

        pre_id, post_id = _request_id(q), _request_id(p)
        request_id_status = UNKNOWN
        if pre_id is not None and post_id is not None:
            request_id_status = "PRE_POST_REQUEST_ID_EQUAL" if pre_id == post_id else "PRE_POST_REQUEST_ID_CONFLICT"
            if pre_id != post_id:
                reasons.append("request_id_binding_conflict")

        body = p.get("raw_path")
        body_path = pathlib.Path(body) if body else None
        if not body_path or not body_path.is_file():
            reasons.append("body_missing")
        elif body_path.resolve() not in selected_set:
            reasons.append("NOT_SCANNED_budget")
        if body_path and body_users[str(body_path.resolve())] != 1:
            reasons.append("body_link_not_unique")
        body_sha = digests.get(body_path.resolve()) if body_path and body_path.resolve() in digests else None
        expected_sha = p.get("response_sha256")
        sha_ok = bool(body_sha and expected_sha and body_sha.lower() == str(expected_sha).lower())
        if not sha_ok:
            reasons.append("body_sha_mismatch_or_unbound")

        response = None
        if sha_ok:
            try:
                response = _json_load(body_path)
            except Exception:
                reasons.append("body_json_malformed")
        if isinstance(response, dict) and response.get("error") is not None:
            reasons.append("jsonrpc_error")
        result = response.get("result") if isinstance(response, dict) else None
        if not isinstance(result, str):
            reasons.append("result_not_jsonrpc_hex")
        response_id = response.get("id") if isinstance(response, dict) else None
        response_id_status = UNKNOWN
        if post_id is not None and isinstance(response, dict) and "id" in response:
            response_id_status = "MATCH" if response_id == post_id else "MISMATCH"
            if response_id_status == "MISMATCH":
                reasons.append("response_request_id_mismatch")

        calldata = params.get("data", params.get("input"))
        calldata_info = None
        try:
            calldata_info = parse_calldata(calldata)
        except ValueError as e:
            reasons.append(str(e))
        candidate_matches = []
        if calldata_info and calldata_info["selector_status"] == "PRESENT":
            candidate_matches = [
                sig for sig in CANDIDATE_SIGNATURES if selector(sig) == calldata_info["selector"][2:]
            ]

        result_words, return_status = [], "EXCLUDED"
        if not reasons:
            try:
                decoded = decode_words(result)
                if result == "0x":
                    return_status = "EMPTY_RETURN"
                else:
                    return_status = "INTEGER_WORDS"
                    result_words = [
                        {"index": i, "hex": "0x" + f"{value:064x}", "uint256_decimal": str(value), "unit": UNKNOWN}
                        for i, value in enumerate(decoded)
                    ]
            except ValueError as e:
                reasons.append(str(e))
                return_status = "MALFORMED_RETURN"

        record = {
            "attempt_key": {"caller": key[0], "call_id": key[1], "request_started_at_utc": key[2]},
            "ledger_locators": {
                "pre": f"ledger.jsonl:{pre[0][0]}" if len(pre) == 1 else UNKNOWN,
                "post": f"ledger.jsonl:{post[0][0]}" if len(post) == 1 else UNKNOWN,
            },
            "body_locator": {
                "path": str(body_path) if body_path else UNKNOWN,
                "sha256_observed": body_sha or UNKNOWN,
                "json_pointer": "/result",
            },
            "http_status": p.get("status_code", UNKNOWN),
            "pair_status": "OBSERVED" if not reasons and return_status == "INTEGER_WORDS" else (
                "OBSERVED_EMPTY_RETURN" if not reasons and return_status == "EMPTY_RETURN" else "EXCLUDED"
            ),
            "return_status": return_status,
            "exclusions": sorted(set(reasons)),
            "request_binding": {
                "method": p.get("method", UNKNOWN),
                "to": params.get("to", UNKNOWN),
                **(calldata_info or {"calldata": calldata if isinstance(calldata, str) else UNKNOWN,
                                     "selector": UNKNOWN, "selector_status": UNKNOWN,
                                     "parameter_words": [], "parameter_tail_hex": UNKNOWN,
                                     "parameter_decode_status": UNKNOWN}),
                "block_rawscope": params.get("block", UNKNOWN),
                "requesthash_status": "PRE_POST_PARAMS_EQUAL" if pre and post and q.get("params") == p.get("params") else UNKNOWN,
                "ledger_request_id_status": request_id_status,
                "response_id_status": response_id_status,
            },
            "abi_binding": {
                "status": UNKNOWN,
                "unit": UNKNOWN,
                "candidate_signatures": candidate_matches,
                "candidate_evidence": "research-script hypotheses only; no official ABI/HTML proof bound",
            },
            "return_words": result_words,
        }
        if not reasons and result and return_status == "INTEGER_WORDS":
            record["dynamic_string_candidate"] = decode_dynamic_string_candidate(result) or UNKNOWN
        attempts.append(record)
        if reasons:
            exclusions.append({"attempt_key": record["attempt_key"], "ledger_locators": record["ledger_locators"],
                               "http_status": record["http_status"], "reasons": record["exclusions"]})

    manifest = {
        "input_root": str(root),
        "file_budget_including_ledger": max_files,
        "scanned_file_count_including_ledger": len(selected),
        "raw_files_available": len(candidates),
        "raw_files_not_scanned": max(0, len(candidates) - len(selected_raw)),
        "abi_search_scope": "scanned original files only; no claim about inputs outside this budget",
        "inputs": [{"path": str(path), "sha256": digests[path.resolve()]} for path in selected],
        "outputs": {},
    }
    index = {"attempts": attempts, "abi_source_search": "No official ABI/HTML evidence bound in scanned inputs; ABI_BINDING UNKNOWN"}
    (out / "rpc_word_index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "exclusions.json").write_text(json.dumps({"exclusions": exclusions, "malformed_ledger_lines": malformed}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fields = ["caller", "call_id", "pre_locator", "post_locator", "body_locator", "body_sha256", "http_status",
              "to", "block_rawscope", "selector", "parameter_tail_hex", "word_index", "uint256_decimal", "unit", "status"]
    with (out / "rpc_word_index.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for attempt in attempts:
            for word in attempt["return_words"]:
                binding = attempt["request_binding"]
                writer.writerow({"caller": attempt["attempt_key"]["caller"], "call_id": attempt["attempt_key"]["call_id"],
                                 "pre_locator": attempt["ledger_locators"]["pre"], "post_locator": attempt["ledger_locators"]["post"],
                                 "body_locator": attempt["body_locator"]["path"] + "#/result",
                                 "body_sha256": attempt["body_locator"]["sha256_observed"], "http_status": attempt["http_status"],
                                 "to": binding["to"], "block_rawscope": binding["block_rawscope"],
                                 "selector": binding["selector"], "parameter_tail_hex": binding["parameter_tail_hex"],
                                 "word_index": word["index"], "uint256_decimal": word["uint256_decimal"],
                                 "unit": word["unit"], "status": attempt["pair_status"]})
    summary = {"attempts": len(attempts), "observed": sum(a["pair_status"] == "OBSERVED" for a in attempts),
               "observed_empty_return": sum(a["pair_status"] == "OBSERVED_EMPTY_RETURN" for a in attempts),
               "excluded": len(exclusions), "scanned_files_including_ledger": len(selected),
               "raw_files_not_scanned": manifest["raw_files_not_scanned"]}
    summary["accepted_total_including_empty"] = summary["observed"] + summary["observed_empty_return"]
    (out / "stdout.txt").write_text(json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    for name in ("rpc_word_index.json", "rpc_word_index.csv", "exclusions.json", "stdout.txt"):
        manifest["outputs"][name] = hashlib.sha256((out / name).read_bytes()).hexdigest()
    (out / "sha256_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-files", type=int, default=600)
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.out, args.max_files), sort_keys=True))


if __name__ == "__main__":
    main()
