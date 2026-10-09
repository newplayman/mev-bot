import hashlib
import json
import os
import threading
import uuid
from pathlib import Path

import pytest

from tools.onchain_research.gen_g002b_collect_all import (
    ALL_SCOPE_BASE_SPAN, MAX_ALL_SCOPE_BASE_SPAN, SCOPE_KIND, freeze_new_run, verify_frozen_inputs,
)
import tools.onchain_research.gen_g002b_collect_all as collect_all
from tools.onchain_research.gen_g002b_collect import CheckpointScan, ScanIncompleteError
from tools.onchain_research import gen_g002b_collect as collect


def test_all_transfer_run_freezes_exact_source_window_and_scope_mode():
    root = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs')
    source = root / f'all_window_{os.getpid()}.json'
    run = root / f'all_scope_{os.getpid()}'
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(json.dumps({"chain_id": 4663, "start_block": 10, "head_block": 20}, indent=2) + "\n")

    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    window = freeze_new_run(run, source)
    assert hashlib.sha256((run / "window.json").read_bytes()).hexdigest() == original_hash
    assert window == json.loads(source.read_text())
    assert json.loads((run / "tokens.json").read_text()) == {
        "scope_kind": SCOPE_KIND,
        "addresses": [],
        "query_semantics": "all logs matching the standard ERC20 Transfer topic; eth_getLogs address filter omitted",
    }
    assert verify_frozen_inputs(run, json.loads(source.read_text())) == window
    with pytest.raises(RuntimeError, match="source window differs"):
        verify_frozen_inputs(run, {"chain_id": 4663, "start_block": 11, "head_block": 20})
    with pytest.raises(RuntimeError, match="scope mode"):
        (run / "tokens.json").write_text(json.dumps({"scope_kind": "fixed_token_addresses", "addresses": []}))
        verify_frozen_inputs(run, window)


def test_all_transfer_uses_500_block_initial_chunks_and_keeps_coverage_union():
    scan = CheckpointScan(Path("/tmp/not-used"), {"start_block": 1, "head_block": 1000},
                          None, base_span=ALL_SCOPE_BASE_SPAN)
    assert scan.base_span == 500
    # A resumed scan with different chunking still recognizes successful coverage.
    scan.covered = [(1, 500), (501, 1000)]
    from tools.onchain_research.gen_g002b_collect import _covered
    assert _covered(scan.covered, 1, 500)
    assert _covered(scan.covered, 501, 1000)
    assert _covered(scan.covered, 1, 1000)
    optimized = CheckpointScan(Path("/tmp/not-used"), {"start_block": 1, "head_block": 1000},
                               None, resume=True, base_span=800)
    assert optimized.base_span == 800
    maximum = CheckpointScan(Path("/tmp/not-used"), {"start_block": 1, "head_block": 1000},
                             None, resume=True, base_span=MAX_ALL_SCOPE_BASE_SPAN)
    assert maximum.base_span == 5000
    with pytest.raises(ValueError, match="between 64 and 5000"):
        CheckpointScan(Path("/tmp/not-used"), {"start_block": 1, "head_block": 1000},
                       None, base_span=63)
    with pytest.raises(ValueError, match="between 64 and 5000"):
        CheckpointScan(Path("/tmp/not-used"), {"start_block": 1, "head_block": 1000},
                       None, base_span=5001)


def test_drpc_worker_is_opt_in_and_capability_failure_uses_shared_pool_fallback(monkeypatch):
    calls = []

    class FakePoolClient:
        def __init__(self, alias):
            self.alias = alias

        def request(self, method, params, span_blocks=None):
            calls.append((self.alias, method, params, span_blocks))
            if self.alias == "rh_drpc":
                raise collect.poolmod.NoCapableEndpointError("dRPC capability unavailable")
            return {"result": []}

    clients = {}

    def make_client(alias, pacing_db):
        assert Path(pacing_db) == collect.POOL_DB
        clients[alias] = FakePoolClient(alias)
        return clients[alias]

    monkeypatch.setattr(collect, "_make_client", make_client)
    base = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs')
    disabled = CheckpointScan(base / f'drpc_off_{uuid.uuid4().hex}',
                              {"start_block": 1000, "head_block": 1499}, None)
    assert disabled.include_drpc is False
    assert disabled.drpc_workers == 0
    assert set(disabled.clients) == {"rh_pocket", "rh_official"}
    with pytest.raises(ValueError, match="requires include_drpc"):
        CheckpointScan(base / f'drpc_off_invalid_{uuid.uuid4().hex}',
                       {"start_block": 1000, "head_block": 1499}, None, drpc_workers=2)
    with pytest.raises(ValueError, match="between 1 and 4"):
        CheckpointScan(base / f'drpc_invalid_{uuid.uuid4().hex}',
                       {"start_block": 1000, "head_block": 1499}, None,
                       include_drpc=True, drpc_workers=5)

    run = base / f'drpc_fallback_{uuid.uuid4().hex}'
    run.mkdir(parents=True)
    scan = CheckpointScan(run, {"start_block": 1000, "head_block": 1499}, None,
                          base_span=500, include_drpc=True)
    assert set(scan.clients) == {"rh_pocket", "rh_official", "rh_drpc"}
    worker = threading.Thread(target=scan.fetch, args=("rh_drpc", 1000, 1099),
                               name="worker-rh_drpc-1")
    worker.start()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert [c[0] for c in calls] == ["rh_drpc", "rh_official"]
    manifest = [json.loads(x) for x in (run / 'manifest.jsonl').read_text().splitlines()]
    assert manifest[0]['worker_thread'] == 'worker-rh_drpc-1'
    assert manifest[0]['endpoint_attempts'][0]['error'].startswith('NoCapableEndpointError:')
    assert manifest[0]['endpoint_attempts'][1]['ok'] is True
    assert manifest[0]['leaf_success'] is True


def test_three_worker_run_assigns_disjoint_500_base_ranges_and_drpc_leaves(monkeypatch):
    monkeypatch.setattr(collect, "_make_client", lambda alias, db: object())
    scan = CheckpointScan(Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs/no_io'),
                          {"start_block": 1000, "head_block": 2499}, None,
                          base_span=500, include_drpc=True)
    barrier = threading.Barrier(3)
    first_call = set()
    first_call_lock = threading.Lock()
    assigned = []
    assigned_lock = threading.Lock()

    def fake_fetch(alias, lo, hi):
        with first_call_lock:
            first = alias not in first_call
            first_call.add(alias)
        if first:
            barrier.wait(timeout=3)
        with assigned_lock:
            assigned.append((alias, lo, hi))

    scan.fetch = fake_fetch
    scan.run()
    assert len(assigned) == 7  # two 500-block bases plus five dRPC leaves
    assert all(hi - lo + 1 <= 100 for alias, lo, hi in assigned if alias == "rh_drpc")
    owner_by_base = {}
    ranges_by_base = {}
    for alias, lo, hi in assigned:
        base_id = (lo - 1000) // 500
        assert (hi - 1000) // 500 == base_id
        assert owner_by_base.setdefault(base_id, alias) == alias
        ranges_by_base.setdefault(base_id, []).append((lo, hi))
    assert set(owner_by_base) == {0, 1, 2}
    for base_id, owner in owner_by_base.items():
        expected_lo = 1000 + base_id * 500
        expected_hi = expected_lo + 499
        ranges = sorted(ranges_by_base[base_id])
        assert ranges[0][0] == expected_lo and ranges[-1][1] == expected_hi
        assert all(ranges[i][1] + 1 == ranges[i + 1][0] for i in range(len(ranges) - 1))
        assert len(ranges) == (5 if owner == "rh_drpc" else 1)


def test_six_worker_run_shares_one_drpc_pool_client_and_records_unique_base_ownership(monkeypatch):
    created = []
    monkeypatch.setattr(collect, "_make_client",
                        lambda alias, db: created.append((alias, Path(db))) or object())
    scan = CheckpointScan(Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs/no_io'),
                          {"start_block": 3000, "head_block": 5999}, None,
                          base_span=500, include_drpc=True, drpc_workers=4)
    assert scan.drpc_workers == 4
    assert sum(alias == "rh_drpc" for alias, _ in created) == 1
    assert all(db == collect.POOL_DB for _, db in created)
    barrier = threading.Barrier(6)
    first_threads = set()
    first_lock = threading.Lock()
    assignments = []
    assignments_lock = threading.Lock()

    def fake_fetch(alias, lo, hi):
        thread = threading.current_thread().name
        with first_lock:
            first = thread not in first_threads
            first_threads.add(thread)
        if first:
            barrier.wait(timeout=3)
        with assignments_lock:
            assignments.append((alias, thread, lo, hi))

    scan.fetch = fake_fetch
    scan.run()
    assert len(assignments) == 22
    drpc_threads = {thread for alias, thread, _, _ in assignments if alias == "rh_drpc"}
    assert drpc_threads == {f"worker-rh_drpc-{idx}" for idx in range(1, 5)}
    assert all(hi - lo + 1 <= 100 for alias, _, lo, hi in assignments if alias == "rh_drpc")
    by_base = {}
    for alias, thread, lo, hi in assignments:
        base_id = (lo - 3000) // 500
        assert (hi - 3000) // 500 == base_id
        owner, ranges = by_base.setdefault(base_id, (thread, []))
        assert owner == thread
        ranges.append((lo, hi))
    assert set(by_base) == set(range(6))
    for base_id, (owner, ranges) in by_base.items():
        start = 3000 + base_id * 500
        ordered = sorted(ranges)
        assert ordered[0][0] == start and ordered[-1][1] == start + 499
        assert all(ordered[i][1] + 1 == ordered[i + 1][0] for i in range(len(ordered) - 1))
        assert len(ordered) == (5 if owner.startswith("worker-rh_drpc-") else 1)


def test_parallel_drpc_http_attempts_are_counted_from_threadlocal_context(monkeypatch):
    barrier = threading.Barrier(4)
    class FakePoolClient:
        def request(self, method, params, span_blocks=None):
            barrier.wait(timeout=3)
            context = collect.RPC_CAPTURE.context
            context['http_attempts'].append({'alias': 'rh_drpc', 'status': 200,
                                             'worker': threading.current_thread().name})
            return {'result': []}

    pool_client = FakePoolClient()
    monkeypatch.setattr(collect, "_make_client", lambda alias, db: pool_client)
    run = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs') / f'drpc_http_{uuid.uuid4().hex}'
    run.mkdir(parents=True)
    scan = CheckpointScan(run, {"start_block": 1000, "head_block": 1499}, None,
                          include_drpc=True, drpc_workers=4)
    threads = [threading.Thread(target=scan.fetch, args=("rh_drpc", lo, lo + 49),
                                name=f"worker-rh_drpc-{idx}")
               for idx, lo in enumerate((1000, 1050, 1100, 1150), start=1)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=3)
    assert all(not thread.is_alive() for thread in threads)
    rows = [json.loads(x) for x in (run / 'manifest.jsonl').read_text().splitlines()]
    assert {row['worker_thread'] for row in rows} == {f"worker-rh_drpc-{i}" for i in range(1, 5)}
    assert all(len(row['endpoint_attempts'][0]['http_attempts']) == 1 for row in rows)
    assert all(row['endpoint_attempts'][0]['http_attempts'][0]['worker'] == row['worker_thread']
               for row in rows)
    assert scan.counts['rpc_http_attempts'] == 4
    assert scan.counts['successes'] == 4


def test_strict_scan_propagates_worker_thread_exceptions(monkeypatch, tmp_path):
    monkeypatch.setattr(collect, "_make_client", lambda alias, db: object())
    scan = CheckpointScan(tmp_path / "run", {"start_block": 1, "head_block": 500}, None,
                          base_span=500, require_full_coverage=True)

    def fail_fetch(alias, lo, hi):
        raise OSError("worker fixture failure")

    monkeypatch.setattr(scan, "fetch", fail_fetch)
    with pytest.raises(ScanIncompleteError, match="worker exceptions: 1") as exc:
        scan.run()
    assert exc.value.summary["readiness"] == "PARTIAL"
    assert exc.value.summary["full_window_complete"] is False
    assert len(exc.value.summary["worker_errors"]) == 1
    assert exc.value.summary["worker_errors"][0]["thread"].startswith("worker-")
    assert exc.value.summary["worker_errors"][0]["exception_type"] == "OSError"
    assert exc.value.summary["incomplete_reasons"]


def test_strict_scan_rejects_gaps_even_when_all_workers_return(monkeypatch, tmp_path):
    monkeypatch.setattr(collect, "_make_client", lambda alias, db: object())
    scan = CheckpointScan(tmp_path / "run", {"start_block": 1, "head_block": 500}, None,
                          base_span=500, require_full_coverage=True)
    monkeypatch.setattr(scan, "fetch", lambda alias, lo, hi: None)
    with pytest.raises(ScanIncompleteError, match="coverage partial: 0/500 blocks; 1 gaps") as exc:
        scan.run()
    summary = exc.value.summary
    assert summary["completed_base"] == summary["completed_this_run"] == 1
    assert summary["full_window_complete"] is False
    assert summary["ready_for_analysis"] is False
    assert summary["worker_errors"] == []


def test_partial_coverage_is_saved_and_cli_exits_nonzero(monkeypatch, tmp_path, capsys):
    source = tmp_path / "window.json"
    source.write_text(json.dumps({"chain_id": 4663, "start_block": 10, "head_block": 20}))
    run = tmp_path / "run"

    class FakeLock:
        def __init__(self, run_dir): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False

    partial = {"start_block": 10, "head_block": 20, "total_blocks": 11,
               "covered_blocks": 0, "gap_ranges": [[10, 20]], "completed_base": 1,
               "completed_this_run": 1, "worker_errors": [], "full_window_complete": False,
               "ready_for_analysis": False, "readiness": "PARTIAL",
               "incomplete_reasons": ["coverage partial: 0/11 blocks; 1 gaps"]}

    class FakeScan:
        def __init__(self, *args, **kwargs):
            assert kwargs["require_full_coverage"] is True
        def run(self): raise ScanIncompleteError(partial)

    monkeypatch.setattr(collect_all, "RunLock", FakeLock)
    monkeypatch.setattr(collect_all, "CheckpointScan", FakeScan)
    monkeypatch.setattr("sys.argv", ["collector", "--run-dir", str(run),
                                    "--source-window-file", str(source), "--include-drpc",
                                    "--drpc-workers", "4"])
    with pytest.raises(SystemExit) as exc:
        collect_all.main()
    assert exc.value.code == 2
    saved = json.loads((run / "summary.json").read_text())
    assert saved["readiness"] == "PARTIAL"
    assert saved["ready_for_analysis"] is False
    assert saved["incomplete_reasons"] == partial["incomplete_reasons"]
    assert '"readiness": "PARTIAL"' in capsys.readouterr().out


def test_cli_accepts_four_drpc_workers_and_rejects_out_of_range(monkeypatch, tmp_path, capsys):
    source = tmp_path / "window.json"
    source.write_text(json.dumps({"chain_id": 4663, "start_block": 10, "head_block": 20}))
    run = tmp_path / "run"
    seen = {}

    class FakeLock:
        def __init__(self, run_dir): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False

    class FakeScan:
        def __init__(self, *args, **kwargs): seen.update(kwargs)
        def run(self): return {"covered_blocks": 11, "total_blocks": 11, "gap_ranges": [],
                              "completed_base": 1, "completed_this_run": 1, "worker_errors": [],
                              "full_window_complete": True, "ready_for_analysis": True,
                              "readiness": "READY", "incomplete_reasons": []}

    monkeypatch.setattr(collect_all, "RunLock", FakeLock)
    monkeypatch.setattr(collect_all, "CheckpointScan", FakeScan)
    monkeypatch.setattr("sys.argv", ["collector", "--run-dir", str(run),
                                    "--source-window-file", str(source), "--include-drpc",
                                    "--drpc-workers", "4"])
    collect_all.main()
    assert seen["drpc_workers"] == 4
    assert json.loads((run / "summary.json").read_text())["drpc_workers"] == 4

    monkeypatch.setattr("sys.argv", ["collector", "--run-dir", str(tmp_path / "invalid"),
                                    "--source-window-file", str(source), "--include-drpc",
                                    "--drpc-workers", "5"])
    with pytest.raises(SystemExit) as exc:
        collect_all.main()
    assert exc.value.code == 2
    assert "between 1 and 4" in capsys.readouterr().err
