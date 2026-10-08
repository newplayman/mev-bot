"""Offline tests; fixture output is retained on the external research disk."""
import json
import uuid
from pathlib import Path

from tools.t006_uniswapx_sampler import persist_poll, run_sampler

BASE = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-006/test-fixtures")


def fresh_root() -> Path:
    path = BASE / f"run-{uuid.uuid4().hex}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def sample_response():
    return {
        "body": {"orders": [{
            "type": "Dutch_V3", "orderHash": "0x" + "11" * 32,
            "orderStatus": "open", "chainId": 8453,
            "cosignerData": {"exclusiveFiller": "0x" + "22" * 20, "decayStartBlock": 100},
            "input": {"token": "0x" + "33" * 20, "startAmount": "1000", "curve": {"relativeBlocks": [0, 2], "relativeAmounts": ["0", "10"]}},
            "outputs": [],
        }]},
        "provider": "uniswapx_public", "request_id": "req-1", "attempt_id": "attempt-1",
    }


def test_persist_poll_deduplicates_identical_cached_payload_and_keeps_fields():
    root = fresh_root()
    first = persist_poll(root, sample_response(), observed_at="2026-10-08T18:20:00Z")
    second_response = sample_response()
    second_response["request_id"] = "req-2"
    second_response["attempt_id"] = "attempt-2"
    second = persist_poll(root, second_response, observed_at="2026-10-08T18:20:30Z")

    assert first["orders_count"] == 1
    assert second["same_as_previous_response"] is True
    assert len(list((root / "raw").glob("*.json"))) == 1
    polls = [json.loads(line) for line in (root / "meta" / "polls.jsonl").read_text().splitlines()]
    assert [poll["request_id"] for poll in polls] == ["req-1", "req-2"]
    observations = [json.loads(line) for line in (root / "meta" / "orders.jsonl").read_text().splitlines()]
    assert len(observations) == 1
    assert observations[0]["observation"]["exclusive_filler"] == "0x" + "22" * 20
    assert observations[0]["observation"]["decay_start_block"] == 100


def test_poll_delta_marks_disappearance_unknown_and_not_as_a_fill():
    root = fresh_root()
    persist_poll(root, sample_response(), observed_at="2026-10-08T18:20:00Z")
    second = sample_response()
    second["request_id"] = "req-2"
    second["attempt_id"] = "attempt-2"
    second["body"]["orders"] = []
    poll = persist_poll(root, second, observed_at="2026-10-08T18:20:30Z")
    assert poll["missing_from_open_page_unknown"] == ["0x" + "11" * 32]
    gaps = [json.loads(line) for line in (root / "gaps" / "observations.jsonl").read_text().splitlines()]
    assert gaps[0]["kind"] == "previously_open_order_missing_or_terminal_unknown"


def test_sampler_stops_after_three_failures_and_records_gaps():
    root = fresh_root()
    attempts = []

    def fail():
        attempts.append(1)
        raise OSError("transport details intentionally not persisted")

    result = run_sampler(
        fetch=fail, data_root=root,
        deadline_utc="2099-01-01T00:00:00Z", max_gets=10,
        sleep=lambda _: None,
    )
    assert result["gets"] == 3
    assert result["consecutive_failures"] == 3
    assert len(attempts) == 3
    failures = [json.loads(line) for line in (root / "gaps" / "observations.jsonl").read_text().splitlines()]
    assert [row["consecutive_failures"] for row in failures] == [1, 2, 3]


def test_get_budget_persists_across_sampler_restarts():
    root = fresh_root()
    persist_poll(root, sample_response(), observed_at="2026-10-08T18:20:00Z")
    calls = []
    result = run_sampler(fetch=lambda: calls.append(1), data_root=root,
                         deadline_utc="2099-01-01T00:00:00Z", max_gets=1,
                         sleep=lambda _: None)
    assert result["gets"] == 1
    assert calls == []
