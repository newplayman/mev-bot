import json
from pathlib import Path

import pytest
from eth_abi import decode

from bot.liq_wsnet.plan import build_plan

ARTIFACT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract/liq-foundry/build/LiqWsNet.sol/LiqWsNet.json")


FIXTURE = Path(__file__).parent / "fixtures" / "liq_c3_synthetic_plan.json"


def test_synthetic_plan_is_unsigned_and_encodes_known_fixture_values():
    plan = build_plan(json.loads(FIXTURE.read_text()), ARTIFACT)
    assert plan["status"] == "OFFLINE_REVIEW_ONLY"
    assert plan["chain_id"] == 4663
    assert plan["launch"]["max_event_attempts_K"] == 3
    assert plan["launch"]["daily_gas_budget_usd"] == 2.0
    assert plan["unsigned_only"] and plan["network_access"] is False
    assert plan["deployment"]["broadcast"] is False
    assert plan["funding_intents"][0]["calldata"].startswith("0xa9059cbb")
    assert plan["deployment"]["unsigned_initcode"].startswith("0x6080604052346102")
    assert plan["deployment"]["gas_estimate_status"] == "USER_CONFIGURED_CAP_NOT_SIMULATED"
    assert plan["deployment"]["broadcast"] is False
    artifact = json.loads(ARTIFACT.read_text())
    creation = bytes.fromhex(artifact["bytecode"]["object"].removeprefix("0x"))
    initcode = bytes.fromhex(plan["deployment"]["unsigned_initcode"][2:])
    owner, executors = decode(["address", "address[]"], initcode[len(creation):])
    assert owner.lower() == plan["deployment"]["constructor_args"]["owner"]
    assert [value.lower() for value in executors] == plan["deployment"]["constructor_args"]["executors"]


def test_plan_requires_reviewed_chain_hashes_nonce_and_budget_basis():
    config = json.loads(FIXTURE.read_text())
    config["chain_id"] = 1
    with pytest.raises(ValueError, match="chain_id"):
        build_plan(config, ARTIFACT)
    config = json.loads(FIXTURE.read_text())
    config["runtime_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="hash"):
        build_plan(config, ARTIFACT)
    config = json.loads(FIXTURE.read_text())
    config["nonce_policy"] = "static_guess"
    with pytest.raises(ValueError, match="nonce_policy"):
        build_plan(config, ARTIFACT)
