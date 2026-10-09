import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bot.liq_wsnet.operator_cli import (copyable_commands, local_anvil_rehearsal,
    read_chrony_clock_proof)
from bot.liq_wsnet.plan import build_plan

ARTIFACT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract/liq-foundry/build/LiqWsNet.sol/LiqWsNet.json")
PLAN = Path(__file__).parent / "fixtures" / "liq_c3_synthetic_plan.json"


def test_copyable_lifecycle_commands_are_pinned_and_user_only():
    plan = build_plan(json.loads(PLAN.read_text()), ARTIFACT)
    commands = copyable_commands(plan, PLAN)
    assert "--chain 4663" in commands["deploy_one_line"]
    assert "--create" in commands["deploy_one_line"]
    assert "0x" + "60806040523461027d" in commands["deploy_one_line"]
    assert "--value 10000000000000000wei --data 0x" in commands["fund_each_executor_one_line"]
    assert "LIQ_LIVE_RUNTIME_ACK=AUTHORIZE_LIQ_WSNET_LIVE_SEND" in commands["start_one_line"]
    assert "LIQ_EXECUTOR_KEY_FILE" in commands["start_one_line"]
    assert "recover" in commands["recover_one_line"] and "--journal" in commands["recover_one_line"]


def test_chrony_reader_hashes_raw_output_and_rejects_bad_leap(monkeypatch):
    raw = "System time : 0.000125 seconds fast of NTP time\nLeap status : Normal\n"
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout=raw))
    result = read_chrony_clock_proof()
    assert result["clock_offset_ms"] == pytest.approx(0.125)
    import hashlib
    assert result["raw_output_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout=raw.replace("Normal", "Not synchronised")))
    with pytest.raises(Exception, match="leap status"):
        read_chrony_clock_proof()


def test_local_anvil_deployment_and_native_funding_rehearsal():
    result = local_anvil_rehearsal(ARTIFACT, 18549)
    assert result["status"] == "LOCAL_ANVIL_REHEARSAL_PASS"
    assert result["public_sends"] == 0
    assert result["runtime_sha256"] == "3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f"
    assert result["funding_receipt"]["balance_delta_wei"] == 10**16
    assert result["operator_started"] is False
