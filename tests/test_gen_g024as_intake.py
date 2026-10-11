"""Offline frozen evidence integrity and adverse-case checks for G024AS."""
import json
import pytest

from tools.onchain_research.gen_g024as_intake import (
    DEFAULT_AB, DEFAULT_AK, DEFAULT_AI, build_roster, request_ledger, sha,
)


def _fixture(tmp_path, rows):
    root = tmp_path / "ak"
    (root / "raw").mkdir(parents=True)
    (root / "ledger.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return root


def _pair(rid=1, status=200, body_obj=None, utc="2026-10-11T01:00:00+00:00"):
    pre = {"id":rid,"state":"dispatch","method":"eth_call","block":"0x123","utc":utc}
    post = {"id":rid,"state":"post","method":"eth_call","block":"0x123","utc":utc,
            "http_status":status,"jsonrpc_id":rid,"rpc_error":None}
    if body_obj is not None:
        return pre, post, body_obj
    return pre, post, {"jsonrpc":"2.0","id":rid,"result":"0x"}


def test_real_accepted_inputs_recompute_roster_and_equal_index():
    roster, comparisons, stats = build_roster(DEFAULT_AB, DEFAULT_AK)
    assert len(roster) == 12
    assert stats["sample_receipts"] == 50
    assert stats["supported_swap_denominator"] == 166
    assert stats["emitter_denominator"] == 107
    assert all(row["result"] == "EQUAL" for row in comparisons)
    assert all(len(row["anchor"]["receipt_sha256"]) == 64 for row in roster)
    ai = json.loads(DEFAULT_AI.joinpath("out/provenance_manifest.json").read_text())
    ai_inputs = {x["path"]:x["sha256"] for x in ai["inputs"]}
    for row in roster[:2]:
        assert ai_inputs[row["anchor"]["receipt_path"]] == row["anchor"]["receipt_sha256"]


def test_real_ak_ledger_keeps_all_attempts_and_params_unknown():
    result = request_ledger(DEFAULT_AK)
    assert result["attempt_count"] == 108
    assert result["dispatch_count"] == result["post_count"] == 108
    assert result["body_id_sha_matches"] == 108
    assert result["params_missing_dispatches"] == 108
    assert result["one_rps_satisfied"] is True
    assert result["minimum_dispatch_interval_seconds"] >= 1
    assert result["budget_within_cap"] is True
    assert DEFAULT_AI.joinpath("out/provenance_manifest.json").is_file()


def test_missing_raw_body_and_bad_sha_are_retained_as_failure(tmp_path):
    pre, post, payload = _pair()
    root = _fixture(tmp_path, [pre, post])
    result = request_ledger(root)
    assert result["rows"][0]["raw_binding"] == "MISSING_BODY"
    body = root / "raw/one.body"
    body.write_text(json.dumps(payload))
    post["raw_path"] = str(body)
    post["body_sha256"] = "f" * 64
    root.joinpath("ledger.jsonl").write_text(json.dumps(pre)+"\n"+json.dumps(post)+"\n")
    assert request_ledger(root)["rows"][0]["raw_binding"] == "BAD_ID_OR_SHA"


def test_bad_jsonrpc_id_fails_binding(tmp_path):
    pre, post, payload = _pair()
    payload["id"] = "wrong"
    root = _fixture(tmp_path, [pre, post])
    body = root / "raw/one.body"; body.write_text(json.dumps(payload))
    post.update(raw_path=str(body), body_sha256=sha(body))
    root.joinpath("ledger.jsonl").write_text(json.dumps(pre)+"\n"+json.dumps(post)+"\n")
    assert request_ledger(root)["rows"][0]["raw_binding"] == "BAD_ID_OR_SHA"


def test_duplicate_request_ids_and_prepost_missing_do_not_pass(tmp_path):
    pre1, post1, _ = _pair(1)
    pre2, _, _ = _pair(1)
    pre3, _, _ = _pair(2)
    root = _fixture(tmp_path, [pre1, post1, pre2, pre3])
    result = request_ledger(root)
    assert result["duplicate_request_ids"] == [1]
    assert result["rows"][-1]["status"] == "PREPOST_MISSING"


def test_429_is_visible_and_3xx_not_accepted(tmp_path):
    p1, q1, _ = _pair(1, status=429)
    p2, q2, _ = _pair(2, status=302)
    root = _fixture(tmp_path, [p1,q1,p2,q2])
    result = request_ledger(root)
    by_id = {x["request_id"]:x for x in result["rows"]}
    assert by_id[1]["status"] == "HTTP_429_STOP_BOUNDARY"
    assert by_id[2]["status"] == "HTTP_ERROR_OR_3XX_NOT_ACCEPTED"
    assert result["http_429_count"] == 1
    assert result["http_status_counts"]["HTTP_ERROR_OR_3XX_NOT_ACCEPTED"] == 1
    assert result["stop_at_first_429"] is False


def test_429_last_attempt_is_reported_as_stop_boundary(tmp_path):
    p1, q1, _ = _pair(1, status=429)
    root = _fixture(tmp_path, [p1, q1])
    result = request_ledger(root)
    assert result["stop_at_first_429"] is True
    assert result["dispatches_after_first_429"] == 0


def test_total_attempt_budget_counts_failed_unique_ids(tmp_path):
    rows = []
    for rid in range(1, 302):
        pre, _, _ = _pair(rid)
        rows.append(pre)
    root = _fixture(tmp_path, rows)
    result = request_ledger(root)
    assert result["attempt_count"] == 301
    assert result["budget_within_cap"] is False
    assert result["budget_remaining"] == 0


def test_missing_or_naive_dispatch_utc_is_unknown(tmp_path):
    pre, post, _ = _pair()
    pre.pop("utc")
    root = _fixture(tmp_path, [pre, post])
    result = request_ledger(root)
    assert result["dispatch_utc_complete"] is False
    assert result["minimum_dispatch_interval_seconds"] is None
    assert result["one_rps_satisfied"] == "UNKNOWN"


def test_mixed_valid_and_missing_dispatch_utc_is_unknown_without_sort_crash(tmp_path):
    p1, q1, _ = _pair(1)
    p2, q2, _ = _pair(2)
    p2.pop("utc")
    result = request_ledger(_fixture(tmp_path, [p1,q1,p2,q2]))
    assert result["dispatch_utc_complete"] is False
    assert result["minimum_dispatch_interval_seconds"] is None
    assert result["one_rps_satisfied"] == "UNKNOWN"


def test_raw_post_id_cannot_override_the_dispatch_request_identity(tmp_path):
    pre, post, payload = _pair(1)
    root = _fixture(tmp_path, [pre, post])
    payload["id"] = 999
    body = root / "raw/one.body"
    body.write_text(json.dumps(payload))
    post.update(raw_path=str(body), body_sha256=sha(body), jsonrpc_id=999)
    root.joinpath("ledger.jsonl").write_text(json.dumps(pre)+"\n"+json.dumps(post)+"\n")
    result = request_ledger(root)
    assert result["rows"][0]["raw_binding"] == "BAD_ID_OR_SHA"
    assert result["body_id_sha_matches"] == 0
