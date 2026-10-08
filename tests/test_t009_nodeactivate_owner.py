import json
import os
from pathlib import Path
import subprocess
import sys

from tools.chain_census.t009_nodeactivate_owner import fresh_readiness


def test_readiness_is_fresh_and_requires_both_health_and_bound_port(tmp_path):
    path = tmp_path / "gate_readiness.json"
    now = 100.0
    path.write_text(json.dumps({"verified_epoch": 99.5, "gate_bound": True,
                                "healthy_observed": True, "gate_port": 18600}))
    assert fresh_readiness(path, now) is not None
    path.write_text(json.dumps({"verified_epoch": 98.9, "gate_bound": True,
                                "healthy_observed": True, "gate_port": 18600}))
    assert fresh_readiness(path, now) is None
    path.write_text(json.dumps({"verified_epoch": 99.5, "gate_bound": False,
                                "healthy_observed": True, "gate_port": 18600}))
    assert fresh_readiness(path, now) is None
    path.write_text(json.dumps({"verified_epoch": 97.0, "gate_bound": True,
                                "healthy_observed": True, "gate_port": 18600}))
    assert fresh_readiness(path, now) is None


def test_packaged_owner_waits_for_gate_then_starts_and_stops_only_its_children(tmp_path):
    package = tmp_path / "package"
    scripts = package / "tools" / "chain_census"
    scripts.mkdir(parents=True)
    (package / "config").mkdir()
    (package / "config" / "primary_explicit_standard_v3_catalog.json").write_text("{}\n")
    (package / "feed_source_proof.json").write_text("{}\n")
    gate = scripts / "nodeonly_supervisor.py"
    gate.write_text(
        "import argparse,json,time\n"
        "from pathlib import Path\n"
        "p=argparse.ArgumentParser();p.add_argument('--work-dir');a,_=p.parse_known_args()\n"
        "d=Path(a.work_dir);(d/'gate_readiness.json').write_text(json.dumps({'verified_epoch':time.time(),'gate_bound':True,'healthy_observed':True,'gate_port':18600}))\n"
        "while True: time.sleep(.1)\n"
    )
    collector = scripts / "t009_shadowfiller.py"
    collector.write_text("import json,sys;print(json.dumps(sys.argv[1:]))\n")
    run = tmp_path / "run"
    run.mkdir()
    p4 = tmp_path / "P4_WINDOW"
    command = [sys.executable, str(Path(__file__).parents[1] / "tools/chain_census/t009_nodeactivate_owner.py"),
               "run", "--work-dir", str(run), "--package-root", str(package), "--deps", str(tmp_path),
               "--p4-marker", str(p4), "--docker-container", "nitro"]
    result = subprocess.run(command, cwd=tmp_path, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr + result.stdout
    state = json.loads((run / "owner_state.json").read_text())
    assert state["exit_reason"] == "COLLECTOR_EXIT_0"
    assert state["collector_pid"] is not None
    assert "T009_SHADOWFILL_START_AUTHORIZED" in (run / "T009_SHADOWFILL_START_AUTHORIZED").read_text()
    argv = json.loads((run / "collector_owner.stdout.log").read_text().splitlines()[0])
    assert "http://127.0.0.1:18600" in argv
    assert "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50" in argv
    assert "feed.mainnet.chain.robinhood.com" not in " ".join(argv)
