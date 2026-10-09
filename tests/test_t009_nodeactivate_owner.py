import json
import os
from argparse import Namespace
from pathlib import Path
import subprocess
import sys
import pytest

from tools.chain_census import t009_nodeactivate_owner as owner_module
from tools.chain_census.t009_nodeactivate_owner import fresh_readiness


def test_startup_budget_reserves_collector_prep_and_stop_time(monkeypatch):
    assert owner_module.COLLECTOR_SECONDS == 11100
    assert owner_module.GATE_SECONDS == 11280
    assert owner_module.PREP_MARGIN_SECONDS == 120
    latest_start = owner_module.HARD_DEADLINE - owner_module.GATE_SECONDS - owner_module.PREP_MARGIN_SECONDS
    monkeypatch.setattr(owner_module, "HARD_DEADLINE", latest_start + owner_module.GATE_SECONDS + owner_module.PREP_MARGIN_SECONDS)
    assert not owner_module.startup_budget_available(latest_start)
    assert owner_module.startup_budget_available(latest_start - 0.001)
    assert owner_module.GATE_SECONDS - owner_module.COLLECTOR_SECONDS - owner_module.PREP_MARGIN_SECONDS == 60


def test_owner_rejects_zero_start_budget_and_p4_without_authorization(tmp_path, monkeypatch):
    package = tmp_path / "package"
    scripts = package / "tools" / "chain_census"
    scripts.mkdir(parents=True)
    (scripts / "nodeonly_supervisor.py").write_text("pass\n")
    (scripts / "t009_shadowfiller.py").write_text("pass\n")
    (package / "feed_source_proof.json").write_text("{}\n")
    run = tmp_path / "run"
    run.mkdir()
    args = Namespace(work_dir=str(run), package_root=str(package), deps=str(tmp_path),
                     p4_marker=str(tmp_path / "P4_WINDOW"), docker_container="nitro", ss_use_sudo=False)

    monkeypatch.setattr(owner_module, "HARD_DEADLINE", 0.0)
    with pytest.raises(RuntimeError, match="INSUFFICIENT_TIME_TO_HARD_DEADLINE"):
        owner_module.owner(args)
    assert not (run / owner_module.AUTH_SENTINEL).exists()

    monkeypatch.setattr(owner_module, "current_time", lambda: 1791490000.0)
    monkeypatch.setattr(owner_module, "HARD_DEADLINE", 1791505800.0)
    Path(args.p4_marker).touch()
    with pytest.raises(RuntimeError, match="P4_WINDOW_EXISTS"):
        owner_module.owner(args)
    assert not (run / owner_module.AUTH_SENTINEL).exists()


def test_owner_hard_deadline_terminates_only_started_children(tmp_path, monkeypatch):
    package = tmp_path / "package"
    scripts = package / "tools" / "chain_census"
    scripts.mkdir(parents=True)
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
    collector.write_text(
        "import json,time,sys,os\n"
        "from pathlib import Path\n"
        "args=sys.argv; health=Path(args[args.index('--health-file')+1])\n"
        "tmp=health.with_name(health.name + '.tmp')\n"
        "while True:\n"
        " tmp.write_text(json.dumps({'healthy':True,'timestamp_wall':time.time(),'raw_metrics':{'disk_avail_ratio':0.5},'mode':'NODE_ONLY_WITH_LOG_GUARD','feed_relative_lag':None}))\n"
        " os.replace(tmp, health)\n"
        " time.sleep(.05)\n"
    )
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setattr(owner_module, "COLLECTOR_SECONDS", 1)
    monkeypatch.setattr(owner_module, "GATE_SECONDS", 1)
    monkeypatch.setattr(owner_module, "PREP_MARGIN_SECONDS", 0)
    monkeypatch.setattr(owner_module, "HARD_DEADLINE", __import__("time").time() + 2.5)
    args = Namespace(work_dir=str(run), package_root=str(package), deps=str(tmp_path),
                     p4_marker=str(tmp_path / "P4_WINDOW"), docker_container="nitro", ss_use_sudo=False)

    assert owner_module.owner(args) == 0
    state = json.loads((run / "owner_state.json").read_text())
    assert state["exit_reason"] == "HARD_DEADLINE_REACHED"
    assert state["collector_exit_code"] is not None
    assert state["gate_supervisor_exit_code"] is not None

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


def test_packaged_owner_waits_for_gate_then_starts_and_stops_only_its_children(tmp_path, monkeypatch):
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
        "p=argparse.ArgumentParser();p.add_argument('--work-dir');p.add_argument('--duration-s');p.add_argument('--prep-margin-s');a,_=p.parse_known_args()\n"
        "d=Path(a.work_dir);(d/'gate_args.json').write_text(json.dumps({'duration_s':int(a.duration_s),'prep_margin_s':int(a.prep_margin_s)}))\n"
        "t=1791490000.0\n"
        "(d/'gate_readiness.json').write_text(json.dumps({'verified_epoch':t,'gate_bound':True,'healthy_observed':True,'gate_port':18600}))\n"
        "while True: time.sleep(.1)\n"
    )
    collector = scripts / "t009_shadowfiller.py"
    collector.write_text("import json,sys;print(json.dumps(sys.argv[1:]))\n")
    run = tmp_path / "run"
    run.mkdir()
    p4 = tmp_path / "P4_WINDOW"
    args = Namespace(work_dir=str(run), package_root=str(package), deps=str(tmp_path),
                     p4_marker=str(p4), docker_container="nitro", ss_use_sudo=False)

    # Monkeypatch controlled clock only in tests fixture; production code has no env clock backdoor
    monkeypatch.setattr(owner_module, "current_time", lambda: 1791490000.0)
    ret = owner_module.owner(args)
    assert ret == 0
    state = json.loads((run / "owner_state.json").read_text())
    assert state["exit_reason"] == "COLLECTOR_EXIT_0"
    assert state["collector_pid"] is not None
    assert state["gate_supervisor_exit_code"] is not None
    assert state["collector_exit_code"] == 0
    assert state["collector_started_epoch"] is not None
    assert json.loads((run / "gate_args.json").read_text()) == {"duration_s": 11280, "prep_margin_s": 120}
    assert "T009_SHADOWFILL_START_AUTHORIZED" in (run / "T009_SHADOWFILL_START_AUTHORIZED").read_text()
    argv = json.loads((run / "collector_owner.stdout.log").read_text().splitlines()[0])
    assert "http://127.0.0.1:18600" in argv
    assert "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50" in argv
    assert "feed.mainnet.chain.robinhood.com" not in " ".join(argv)
    assert argv[argv.index("--duration") + 1] == "11100"
    assert argv[argv.index("--feed-regime") + 1] == "DELAYED_FEED_ONLY"
    assert argv[argv.index("--feed-evidence-event-utc") + 1] == "2026-10-09T00:16:00Z"
    assert argv[argv.index("--feed-evidence-lag-ms") + 1] == "500"
    assert argv[argv.index("--feed-evidence-note") + 1] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert state["feed_regime"] == "DELAYED_FEED_ONLY"
    assert state["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
    assert state["feed_lag_ms_user_reported"] == 500
    assert state["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert state["official_main_feed_restored"] is None


def test_malicious_env_clock_cannot_bypass_expired_deadline_cli(tmp_path):
    """Malicious attempt to set CENSUS_CONTROLLED_CLOCK_EPOCH in env must be completely ignored by production CLI."""
    package = tmp_path / "package"
    scripts = package / "tools" / "chain_census"
    scripts.mkdir(parents=True)
    (scripts / "nodeonly_supervisor.py").write_text("pass\n")
    (scripts / "t009_shadowfiller.py").write_text("pass\n")
    (package / "feed_source_proof.json").write_text("{}\n")
    run = tmp_path / "run"
    run.mkdir()
    p4 = tmp_path / "P4_WINDOW"
    cmd = [
        sys.executable,
        str(Path(__file__).parents[1] / "tools/chain_census/t009_nodeactivate_owner.py"),
        "run",
        "--work-dir", str(run),
        "--package-root", str(package),
        "--deps", str(tmp_path),
        "--p4-marker", str(p4),
        "--docker-container", "nitro",
    ]
    env = os.environ.copy()
    env["CENSUS_CONTROLLED_CLOCK_EPOCH"] = "1791490000.0"
    res = subprocess.run(cmd, cwd=tmp_path, text=True, capture_output=True, env=env)
    assert res.returncode != 0
    assert "INSUFFICIENT_TIME_TO_HARD_DEADLINE" in res.stderr
    assert not (run / owner_module.AUTH_SENTINEL).exists()


def test_production_real_clock_is_strictly_expired_stop(tmp_path):
    """Production fixed deadline 1791505800.0 is already in the past relative to actual real time; must STOP."""
    now_real = owner_module.current_time()
    assert abs(now_real - __import__("time").time()) < 1.0
    assert not owner_module.startup_budget_available(now_real)
    package = tmp_path / "package"
    scripts = package / "tools" / "chain_census"
    scripts.mkdir(parents=True)
    (scripts / "nodeonly_supervisor.py").write_text("pass\n")
    (scripts / "t009_shadowfiller.py").write_text("pass\n")
    (package / "feed_source_proof.json").write_text("{}\n")
    run = tmp_path / "run"
    run.mkdir()
    args = Namespace(work_dir=str(run), package_root=str(package), deps=str(tmp_path),
                     p4_marker=str(tmp_path / "P4_WINDOW"), docker_container="nitro", ss_use_sudo=False)
    with pytest.raises(RuntimeError, match="INSUFFICIENT_TIME_TO_HARD_DEADLINE"):
        owner_module.owner(args)
    assert not (run / owner_module.AUTH_SENTINEL).exists()
