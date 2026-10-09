import importlib.util
import json
import os
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location(
    "t004_r017_quotes", Path(__file__).resolve().parents[1] / "tools/t004_r017_quotes.py"
)
quotes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quotes)


def _external_tmpdir():
    root = Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/base-research-data/tmp"))
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="r017-quote-test-", dir=root))


def test_quote_success_and_error_checkpoint_are_durable():
    out = _external_tmpdir() / "checkpoints.jsonl"
    quotes.append_checkpoint(out, {"label": "event:ok", "status": "success", "request_id": "r1"})
    quotes.append_checkpoint(out, {"label": "event:bad", "status": "error", "safe_error_type": "RpcCallError"})
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [(r["label"], r["status"]) for r in rows] == [("event:ok", "success"), ("event:bad", "error")]


def test_budget_guard_stops_before_next_request_at_cap():
    ledger = _external_tmpdir() / "events.jsonl"
    ledger.write_text("".join(json.dumps({"outcome": "begin", "request_id": f"r{i}", "utc": "2026-10-09T01:00:00Z"}) + "\n" for i in range(2)))
    quotes.budget_guard(ledger, "2026-10-09T00:00:00Z", 3)
    try:
        quotes.budget_guard(ledger, "2026-10-09T00:00:00Z", 2)
    except quotes.BudgetReached:
        pass
    else:
        raise AssertionError("budget guard must stop before another RPC begin")
