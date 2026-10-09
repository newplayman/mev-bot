import hashlib
import json
import os
from pathlib import Path

import pytest

from tools.onchain_research.gen_g002b_collect_all import (
    ALL_SCOPE_BASE_SPAN, MAX_ALL_SCOPE_BASE_SPAN, SCOPE_KIND, freeze_new_run, verify_frozen_inputs,
)
from tools.onchain_research.gen_g002b_collect import CheckpointScan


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
