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
from tools.onchain_research.gen_g002b_collect import CheckpointScan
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
    assert set(disabled.clients) == {"rh_pocket", "rh_official"}

    run = base / f'drpc_fallback_{uuid.uuid4().hex}'
    run.mkdir(parents=True)
    scan = CheckpointScan(run, {"start_block": 1000, "head_block": 1499}, None,
                          base_span=500, include_drpc=True)
    assert set(scan.clients) == {"rh_pocket", "rh_official", "rh_drpc"}
    scan.fetch("rh_drpc", 1000, 1099)
    assert [c[0] for c in calls] == ["rh_drpc", "rh_official"]
    manifest = [json.loads(x) for x in (run / 'manifest.jsonl').read_text().splitlines()]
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
