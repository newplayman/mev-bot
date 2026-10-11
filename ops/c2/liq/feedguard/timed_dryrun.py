#!/usr/bin/env python3
"""c2-liq: offline UNARMED dry run of the timed runner @13aa21f9 (rotate, single EIRA route, 2 future rows).
Fake adapter/clock from the accepted tests: no network, no key, no signing, no broadcast. Run from src/."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
from scripts.liq_wsnet import r028_trigger_runner as runner
from tests.test_r028_probe_params import FakeTime, TimedAdapter, make_source
from tests.test_r028_trigger_runner import POOL, FakeJournal, full_config
ft = FakeTime()
rows = [{"pred_id": "dry-A", "market": "wsNET", "borrower": "0xa1", "block_target": None, "ts_target": ft.wall0 + 40.0,
         "predicted_at_utc": "2026-10-11T18:45:00Z", "status": "NEW", "lead_s": 40},
        {"pred_id": "dry-B", "market": "wsNET", "borrower": "0xb2", "block_target": None, "ts_target": ft.wall0 + 80.0,
         "predicted_at_utc": "2026-10-11T18:45:00Z", "status": "NEW", "lead_s": 80}]
src = make_source(Path(tempfile.mkdtemp()), ft, rows, [0, 50, 100, 200], lead_mode="rotate", min_lead_s=3.0)
config = {**full_config(), "run_timeout_seconds": 200, "trigger_source": "timed", "timed_lead_mode": "rotate",
          "route_arms": ["eira_az3"]}
print("probe_params:", json.dumps(runner.validate_probe_params(config) if hasattr(runner, "validate_probe_params") else "n/a", default=str))
journal = FakeJournal()
got = runner.R028TriggerRunner(config, POOL, TimedAdapter(ft), src, journal, clock=ft.clock, sleep=ft.sleep,
                               monotonic_ns=ft.monotonic_ns, max_triggers=2, observation_timeout_seconds=0).run()
summary = [{k: r.get(k) for k in ("pred_id", "lead_ms", "ts_target", "block_target", "trigger_kind", "routes_attempted", "nonce")} for r in got]
print(json.dumps({"mode": "OFFLINE_UNARMED_FAKE_ADAPTER", "network": False, "key_read": False, "results": summary,
                  "journal_statuses": [r["status"] for r in journal.rows],
                  "send_start_routes": sorted({r.get("route") for r in journal.rows if r["status"] == "SEND_START"})}, indent=1, default=str))
