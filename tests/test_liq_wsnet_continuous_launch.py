import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
    path.chmod(0o755)


def test_mac_launcher_uses_only_fake_rsync_ssh_and_covers_runner_window(tmp_path):
    source = tmp_path / "t8"
    source.mkdir()
    for name in ("predictions.jsonl", "events.jsonl", "heartbeat.json"):
        (source / name).write_text("{}\n")
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    log = tmp_path / "calls.log"
    _exe(fakebin / "rsync", 'printf "rsync\\n" >> "$FAKE_LOG"; /bin/sleep 0.02\n')
    _exe(fakebin / "ssh", 'printf "ssh:%s\\n" "$*" >> "$FAKE_LOG"; exit 0\n')
    _exe(fakebin / "sleep", '/bin/sleep 0.01\n')
    identity = tmp_path / "identity.ref"
    identity.write_text("fake-reference-only\n")
    env = dict(os.environ, PATH=f"{fakebin}:{os.environ['PATH']}", FAKE_LOG=str(log),
        LIQ_SSH_IDENTITY=str(identity), LIQ_T8_SOURCE_DIR=str(source), LIQ_OHIO_TARGET="fake-ohio", LIQ_OHIO_APP_DIR="/opt/fake app",
        LIQ_OHIO_RUNTIME_ENV_FILE="/secure/runtime.env", LIQ_OHIO_INPUT_DIR="/opt/data/input",
        LIQ_RUNNER_DURATION_SECONDS="1", LIQ_MIRROR_DURATION_SECONDS="301")
    result = subprocess.run(["bash", str(ROOT / "scripts/liq_wsnet/start_continuous.sh")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=8)
    assert result.returncode == 0, result.stderr
    rows = log.read_text().splitlines()
    assert any(row == "rsync" for row in rows)
    ssh = next(row for row in rows if row.startswith("ssh:"))
    assert "fake-ohio" in ssh and "start_continuous_ohio.sh" in ssh
    assert "start_continuous_ohio.sh" in ssh


def test_mac_launcher_rejects_mirror_shorter_than_runner_before_io(tmp_path):
    source = tmp_path / "t8"
    source.mkdir()
    for name in ("predictions.jsonl", "events.jsonl", "heartbeat.json"):
        (source / name).write_text("{}\n")
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    log = tmp_path / "calls.log"
    _exe(fakebin / "ssh", 'printf "ssh\\n" >> "$FAKE_LOG"\n')
    identity = tmp_path / "identity.ref"
    identity.write_text("fake-reference-only\n")
    env = dict(os.environ, PATH=f"{fakebin}:{os.environ['PATH']}", FAKE_LOG=str(log),
        LIQ_SSH_IDENTITY=str(identity), LIQ_T8_SOURCE_DIR=str(source), LIQ_OHIO_TARGET="fake-ohio", LIQ_OHIO_APP_DIR="/opt/bot",
        LIQ_OHIO_RUNTIME_ENV_FILE="/secure/runtime.env", LIQ_OHIO_INPUT_DIR="/opt/data/input",
        LIQ_RUNNER_DURATION_SECONDS="20", LIQ_MIRROR_DURATION_SECONDS="19")
    result = subprocess.run(["bash", str(ROOT / "scripts/liq_wsnet/start_continuous.sh")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert not log.exists()
    assert "mirror duration must cover" in result.stderr


def test_ohio_launcher_passes_only_key_file_references_to_fake_python(tmp_path):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    capture = tmp_path / "args.json"
    _exe(fakebin / "python3", 'printf "%s\\n" "$@" > "$ARG_CAPTURE"\n')
    envfile = tmp_path / "runtime.env"
    envfile.write_text("\n".join([
        "LIQ_OHIO_INPUT_DIR=/opt/data/input",
        "LIQ_APPROVAL_OFFICIAL=/secure/official.json",
        "LIQ_LEVEL1_RECORD_OFFICIAL=/secure/official-l1.json",
        "LIQ_LEVEL1_SHA256_OFFICIAL=" + "a" * 64,
        "LIQ_RPC_POOL=/secure/pool.json", "LIQ_RPC_POOL_SHA256=" + "b" * 64,
        "LIQ_RPC_MEASUREMENT_FILE=/secure/raw-probe.json", "LIQ_RPC_MEASUREMENT_SHA256=" + "c" * 64,
        "LIQ_CLOCK_CALIBRATION=/secure/calibration.json", "LIQ_CLOCK_OBSERVATIONS=/secure/observations.jsonl",
        "LIQ_OPERATOR_JOURNAL=/secure/operator.jsonl", "LIQ_RUNNER_DURATION_SECONDS=21600",
        "LIQ_EXECUTOR_1_ADDRESS=0x" + "11" * 20, "LIQ_EXECUTOR_1_KEY_FILE=/secure/eoa1.keyref",
        "LIQ_READ_RPC_URL=https://rpc.invalid/opaque", "LIQ_BLOCKRAZOR_TOKEN=never-log-this-token",
    ]) + "\n")
    env = dict(os.environ, PATH=f"{fakebin}:{os.environ['PATH']}", ARG_CAPTURE=str(capture),
               LIQ_OHIO_RUNTIME_ENV_FILE=str(envfile))
    result = subprocess.run(["bash", str(ROOT / "scripts/liq_wsnet/start_continuous_ohio.sh")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    captured = capture.read_text()
    assert "-m\n" in captured and "bot.liq_wsnet.operator_cli\n" in captured
    assert "continuous-start\n" in captured
    assert "--source-dir\n/opt/data/input\n" in captured
    assert "--signer-ref\n0x" + "11" * 20 + "=/secure/eoa1.keyref\n" in captured
    assert "never-log-this-token" not in result.stdout + result.stderr
    assert "never-log-this-token" not in captured


def test_clock_observer_uses_pinned_official_pool_with_5_37s_manifest_period(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import bot.liq_wsnet.clock_calibration as calibration
    from bot.liq_wsnet.operator_continuous import _clock_observer_worker
    observed = {}
    class FakeObserver:
        def __init__(self, observations, calibration_path, **kwargs):
            observed["paths"] = (observations, calibration_path)
            observed["kwargs"] = kwargs
        def observe(self, snapshot):
            observed["snapshot"] = snapshot
    monkeypatch.setattr(calibration, "ClockCalibrationObserver", FakeObserver)
    stop = __import__("threading").Event()
    class FakeRpc:
        def read_pinned_endpoint(self, alias, method, params):
            observed["read"] = (alias, method, params)
            stop.set()
            return {"number":"0x10", "timestamp":"0x69000000", "hash":"0x" + "ab" * 32}
    calibration_path = tmp_path / "calibration.json"
    observations_path = tmp_path / "observations.jsonl"
    source = {"calibration_path":str(calibration_path), "observations_path":str(observations_path),
        "rpc_endpoint_alias":"rh_official", "sample_interval_s":5.37}
    op = SimpleNamespace(approval=SimpleNamespace(document={"clock_source":source,
        "max_clock_uncertainty_ms":200}), rpc=SimpleNamespace(read_rpc=FakeRpc()))
    _clock_observer_worker(op, stop)
    assert observed["read"] == ("rh_official", "eth_getBlockByNumber", ["latest", False])
    assert observed["kwargs"]["initial_offset_bytes"] == 0
    assert observed["snapshot"]["block_number"] == 16
    assert observed["snapshot"]["request_started_ns"] <= observed["snapshot"]["response_received_ns"]


def test_adapter_command_pins_contract_threshold_pool_and_startup_margin(tmp_path):
    from argparse import Namespace
    from types import SimpleNamespace
    from bot.liq_wsnet.operator_continuous import _adapter_command
    inputs = tmp_path / "input"
    inputs.mkdir()
    calls = tmp_path / "calls.jsonl"
    policy = SimpleNamespace(predictions_path=inputs / "predictions.jsonl", calls_path=calls,
        source_heartbeat_path=tmp_path / "source-heartbeat.json",
        adapter_heartbeat_path=tmp_path / "adapter-heartbeat.jsonl",
        contract_address="0x" + "12" * 20, min_profit_usdg=765,
        expected_source_pid=1234, heartbeat_max_age_s=30, prediction_max_age_s=30,
        call_max_age_s=30, position_max_age_s=30)
    approval = SimpleNamespace(document={"clock_source":{"rpc_endpoint_alias":"rh_official"},
        "C1":{"status":"PASS"}, "contract_address":policy.contract_address,
        "min_profit_usdg":765, "rpc_limiter_state_path":str(tmp_path/"limiter"),
        "limits":{"gas_limit":1_200_000}})
    args = Namespace(source_dir=inputs, duration_seconds=20, pool=tmp_path/"pool.json",
        pool_sha256="0x"+"aa"*32, measurement_evidence=tmp_path/"measurement.json",
        measurement_sha256="0x"+"bb"*32)
    command = _adapter_command(args, policy, approval)
    assert "--rpc-rps" in command and command[command.index("--rpc-rps") + 1] == "1.5"
    assert "--rpc-endpoint-alias" in command and command[command.index("--rpc-endpoint-alias") + 1] == "rh_official"
    assert command[command.index("--rpc-pool") + 1] == str(args.pool)
    assert command[command.index("--duration-seconds") + 1] == "320.0"
    assert command[command.index("--contract-address") + 1] == policy.contract_address
    assert command[command.index("--min-profit-usdg") + 1] == "765"


def test_pinned_adapter_rpc_enforces_1_5_rps_without_separate_network_gate():
    from bot.liq_wsnet.adapter import PinnedPoolReadOnlyRpc
    now = [0.0]
    calls = []
    class FakePool:
        def read_pinned_endpoint(self, alias, method, params):
            calls.append((alias, method, params, now[0]))
            return "0x1"
    def sleep(seconds):
        now[0] += seconds
    rpc = PinnedPoolReadOnlyRpc(FakePool(), "rh_official", 1.5, sleeper=sleep, clock=lambda:now[0])
    for _ in range(3):
        rpc.request("eth_gasPrice", [])
    assert [call[0] for call in calls] == ["rh_official"] * 3
    assert all(right[3] - left[3] >= (1 / 1.5) - 1e-9 for left, right in zip(calls, calls[1:]))


def test_continuous_start_orchestrates_fake_adapter_clock_and_bounded_runner(tmp_path, monkeypatch):
    from argparse import Namespace
    from types import SimpleNamespace
    import bot.liq_wsnet.operator_continuous as continuous
    source_dir = tmp_path / "input"
    source_dir.mkdir()
    prediction = source_dir / "predictions.jsonl"
    calls = tmp_path / "calls.jsonl"
    source_hb = tmp_path / "source-heartbeat.json"
    adapter_hb = tmp_path / "adapter-heartbeat.jsonl"
    journal = tmp_path / "journal.jsonl"
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(json.dumps({"schema":"rh-rpc-pool-v1","endpoints":[
        {"name":"rh_official","url_env":"LIQ_RPC_URL_RH_OFFICIAL"}]}))
    clock = {"calibration_path":str((tmp_path/"cal.json").resolve()),
        "observations_path":str((tmp_path/"obs.jsonl").resolve()),
        "rpc_endpoint_alias":"rh_official","sample_interval_s":5.37}
    doc = {"clock_source":clock,"candidate_source":{"predictions_path":str(prediction),
        "calls_path":str(calls),"source_heartbeat_path":str(source_hb),
        "adapter_heartbeat_path":str(adapter_hb),"expected_source_pid":99,
        "heartbeat_max_age_s":30,"prediction_max_age_s":30,"call_max_age_s":30,
        "position_max_age_s":30},"contract_address":"0x"+"12"*20,
        "attempt_plan":[{"executor":"0x"+"34"*20,"route":"official_rpc","offset_ms":0}],
        "min_profit_usdg":432,
        "rpc_limiter_state_path":str((tmp_path/"limiter").resolve()),
        "operator_journal_path":str(journal.resolve()),"live_stop_path":str(tmp_path/"LIVE_STOP"),
        "eth_usd_quote_source":{"provider":"coinbase_app_spot","source_id":"coinbase_app_spot:ETH-USD",
            "pair":"ETH-USD","url":"https://api.coinbase.com/v2/prices/ETH-USD/spot",
            "quote_path":str((tmp_path/"quote.json").resolve()),"max_age_s":60,
            "refresh_interval_s":35,"max_deviation_pct":5},
        "eth_usd_quote":{"price":"3000","timestamp":1_800_000_000,"max_age_s":60,
            "basis":"USD_REFERENCE"},
        "C1":{"status":"PASS"},"limits":{"gas_limit":1_200_000}}
    class FakeRunner:
        def __init__(self, **kwargs):
            captured["runner_kwargs"] = kwargs
        def run(self):
            return {"status":"STOPPED","reason":"bounded_duration_complete","pending":0,
                "confirmed_submissions":0,"unknown_send_outcomes":0,"skipped_receipts":0,"unknown_receipts":0}
        def close(self):
            captured["runner_closed"] = True
    class FakeChild:
        def poll(self): return None
        def terminate(self): captured["child_terminated"] = True
        def wait(self, timeout): return 0
    class FakeThread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
            self.name = kwargs.get("name")
        def start(self): captured.setdefault("thread_names", []).append(self.name)
        def join(self, timeout): captured.setdefault("joined_threads", []).append(self.name)
    captured = {}
    endpoint = SimpleNamespace(name="rh_official", url="https://rpc.mainnet.chain.robinhood.com")
    rpc = SimpleNamespace(endpoints=[endpoint])
    approval = SimpleNamespace(route="official_rpc",document=doc,
        read_fresh_quote=lambda *_a,**_k:{"price":"3000"})
    op = SimpleNamespace(approval=approval,
        rpc=rpc,journal=object(),chain_clock_proof_reader=lambda:{"status":"LEARNED",
            "latest_valid_observation_ns":__import__("time").time_ns()})
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    monkeypatch.setattr(continuous,"_load_operator",lambda *args,**kwargs:op)
    monkeypatch.setattr(continuous,"_source_policy",lambda _approval, _max_due_offset_ms=0:SimpleNamespace(
        predictions_path=prediction,calls_path=calls,source_heartbeat_path=source_hb,
        adapter_heartbeat_path=adapter_hb,contract_address=doc["contract_address"],
        min_profit_usdg=432,expected_source_pid=99,heartbeat_max_age_s=30,
        prediction_max_age_s=30,call_max_age_s=30,position_max_age_s=30,
        max_due_offset_ms=0,approval_binding=lambda:doc["candidate_source"]))
    monkeypatch.setattr(continuous,"_adapter_ready",lambda _policy:True)
    monkeypatch.setattr(continuous,"_fresh_clock_proof",lambda _op:True)
    monkeypatch.setattr(continuous,"_fresh_usd_quote",lambda _approval:True)
    monkeypatch.setattr(continuous.threading,"Thread",FakeThread)
    monkeypatch.setattr("bot.liq_wsnet.continuous_runner.ContinuousRunner",FakeRunner)
    monkeypatch.setattr("bot.liq_wsnet.continuous_runner.T8JsonlCandidateSource",lambda _policy:object())
    monkeypatch.setattr("bot.liq_wsnet.continuous_runner.RunnerPolicy",lambda **kwargs:kwargs)
    def fake_popen(command, **kwargs):
        captured["command"], captured["child_env"] = command, kwargs["env"]
        captured["network_requests"] = 0
        return FakeChild()
    args = Namespace(official_approval=tmp_path/"approval.json",official_level1_record=tmp_path/"l1.json",
        official_level1_sha256="0x"+"aa"*32,blockrazor_approval=None,blockrazor_level1_record=None,
        blockrazor_level1_sha256=None,pool=pool_path,pool_sha256="0x"+"bb"*32,
        measurement_evidence=tmp_path/"measurement.json",measurement_sha256="0x"+"cc"*32,
        clock_calibration=Path(clock["calibration_path"]),clock_observations=Path(clock["observations_path"]),
        journal=journal,source_dir=source_dir,duration_seconds=60,signer_ref=["0x"+"34"*20+"=/secure/key.ref"])
    result=continuous.run_continuous_start(args,popen=fake_popen,sleeper=lambda _seconds:None)
    assert result["status"]=="STOPPED" and result["confirmed_submissions"]==0
    assert set(captured["thread_names"]) == {"liq-f09-clock-observer", "liq-usd-quote-refresher"}
    assert set(captured["joined_threads"]) == {"liq-f09-clock-observer", "liq-usd-quote-refresher"}
    assert captured["runner_closed"] and captured["child_terminated"]
    assert captured["network_requests"]==0
    command=captured["command"]
    assert command[command.index("--contract-address")+1]==doc["contract_address"]
    assert command[command.index("--min-profit-usdg")+1]=="432"
    assert command[command.index("--rpc-endpoint-alias")+1]=="rh_official"
    assert command[command.index("--duration-seconds")+1]=="360.0"
    assert captured["child_env"]["LIQ_RPC_URL_RH_OFFICIAL"]==endpoint.url
    assert "LIQ_READ_RPC_URL" not in captured["child_env"]


def test_quote_refresher_keeps_runtime_cache_current_across_90_seconds():
    import threading
    from types import SimpleNamespace
    from bot.liq_wsnet.operator_continuous import _quote_refresher_worker
    refreshes=[]
    approval=SimpleNamespace(document={"eth_usd_quote_source":{"refresh_interval_s":35}},
        read_fresh_quote=lambda _now,refresh: refreshes.append(refresh))
    class ThreeIntervals:
        def __init__(self): self.waits=[]
        def is_set(self): return False
        def wait(self,seconds):
            self.waits.append(seconds)
            return len(self.waits)>=3
    stop=ThreeIntervals()
    _quote_refresher_worker(approval,stop)
    assert refreshes == [True,True,True]
    assert stop.waits == [35.0,35.0,35.0]
    assert sum(stop.waits) >= 90
