import copy
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
STAGING = Path("/Volumes/My Passport/Local-Migrations/codex-t2/liq/C020-R3-root-staging")
TEMPLATE = STAGING / "r028-live-config.template.json"
REGISTRY = STAGING / "registry.json"
EVIDENCE = STAGING / "target-pool-evidence.json"
FIXTURE = ROOT / "ops/c2/liq/tests/fixtures-c024-golden-event.json"
GENERATOR = ROOT / "ops/c2/liq/feedguard/make_c020_batch1_config.py"
ACCEPTED_RUNNER = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/"
    "wt-t1-probe-params/scripts/liq_wsnet/r028_trigger_runner.py")

spec = importlib.util.spec_from_file_location("make_c020_batch1_config", GENERATOR)
g = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = g
spec.loader.exec_module(g)


def quote_file(tmp_path):
    raw = b'{"data":{"amount":"2540.12","base":"ETH","currency":"USD"}}\n'
    path = tmp_path / "quote.raw.json"
    path.write_bytes(raw)
    return path


def valid_config(tmp_path):
    now = datetime.now(timezone.utc)
    return g.build_config(
        template_path=TEMPLATE, registry_path=REGISTRY,
        evidence_path=EVIDENCE, quote_raw_path=quote_file(tmp_path),
        quote_asof_utc=now.isoformat(), starting_nonce=256,
        # Path is a reference only; the generator must not open this file.
        canonical_auth={"type": "bearer_file", "path": "/ref-only/alchemy-key3.bearer"},
        now=now,
    )


def test_positive_uses_real_recorded_golden_event_and_emits_authorized_policy(tmp_path):
    fixture_bytes = FIXTURE.read_bytes()
    assert hashlib.sha256(fixture_bytes).hexdigest() == g.GOLDEN_EVENT_SHA256
    fixture = json.loads(fixture_bytes)
    controller_spec = importlib.util.spec_from_file_location(
        "c020_config_fixture_controller", ROOT / "ops/c2/liq/c020_controller.py")
    controller = importlib.util.module_from_spec(controller_spec)
    sys.modules[controller_spec.name] = controller
    controller_spec.loader.exec_module(controller)
    _, modules = controller.load_approved_runtime()
    provider = modules["r028_feed_provider"]
    to, calldata, tx_type = provider.signed_tx_fields(bytes.fromhex(fixture["raw_tx"][2:]))
    assert fixture["kind"] == "event"
    assert to.lower() == fixture["to"].lower()
    assert calldata[:10].lower() == fixture["selector"].lower()
    assert tx_type == "2"

    cfg = valid_config(tmp_path)
    assert cfg["chain_id"] == 4663
    assert cfg["eoa"] == g.EOA and cfg["key_file"] == g.KEY_FILE_REF
    assert cfg["trigger_source"] == "feed"
    assert cfg["route_arms"] == ["rh_official"] and cfg["delay_arms_ms"] == [0]
    assert cfg["max_triggers"] == 20 and cfg["run_timeout_seconds"] == 1800
    assert cfg["budget_usd"] == "1"
    assert cfg["c020_batch_policy"] == g.AUTHORIZED_POLICY
    assert cfg["canonical_rpc"]["auth"] == {
        "type": "bearer_file", "path": "/ref-only/alchemy-key3.bearer"}
    assert cfg["eth_usd_sha256"] == hashlib.sha256(quote_file(tmp_path).read_bytes()).hexdigest()
    assert "2540.12" in cfg["eth_usd"]

    # Validate the generated object with the immutable accepted runner schema;
    # this call is offline and only examines configuration/reference fields.
    controller_spec = importlib.util.spec_from_file_location(
        "c020_config_runner_controller", ROOT / "ops/c2/liq/c020_controller.py")
    controller = importlib.util.module_from_spec(controller_spec)
    sys.modules[controller_spec.name] = controller
    controller_spec.loader.exec_module(controller)
    assert controller.verify_accepted_runner(ACCEPTED_RUNNER) == g.RUNNER_SHA256
    sys.path.insert(0, str(ACCEPTED_RUNNER.parents[2]))
    runner_spec = importlib.util.spec_from_file_location("c020_config_accepted_runner", ACCEPTED_RUNNER)
    runner = importlib.util.module_from_spec(runner_spec)
    sys.modules[runner_spec.name] = runner
    runner_spec.loader.exec_module(runner)
    assert runner.validate_live_config(cfg)["_ready_validated"] is True


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("trigger_source", "timed"),
        ("route_arms", ["eira_az3"]),
        ("delay_arms_ms", [8]),
        ("max_triggers", 19),
        ("eoa", "0x0000000000000000000000000000000000000001"),
        ("recipient", "0x0000000000000000000000000000000000000001"),
        ("value_wei", 1),
        ("daily_gas_cap_usd", "1.01"),
        ("cumulative_gas_cap_usd", "3.01"),
        ("window_seconds", 1801),
    ],
)
def test_rejects_policy_mismatch(tmp_path, field, replacement):
    policy = copy.deepcopy(g.AUTHORIZED_POLICY)
    policy[field] = replacement
    now = datetime.now(timezone.utc)
    with pytest.raises(g.ConfigError, match="differs from the authorized"):
        g.build_config(
            template_path=TEMPLATE, registry_path=REGISTRY,
            evidence_path=EVIDENCE, quote_raw_path=quote_file(tmp_path),
            quote_asof_utc=now.isoformat(), starting_nonce=256,
            canonical_auth={"type": "bearer_file", "path": "/ref-only/alchemy-key3.bearer"},
            policy=policy, now=now,
        )


def test_rejects_template_evidence_or_quote_input_drift(tmp_path):
    now = datetime.now(timezone.utc)
    bad_template = tmp_path / "mutated-template.json"
    template = json.loads(TEMPLATE.read_text())
    template["routes"]["rh_official"]["endpoint"] = "https://wrong.example"
    bad_template.write_text(json.dumps(template))
    with pytest.raises(g.ConfigError, match="template SHA"):
        g.build_config(template_path=bad_template, registry_path=REGISTRY,
                       evidence_path=EVIDENCE, quote_raw_path=quote_file(tmp_path),
                       quote_asof_utc=now.isoformat(), starting_nonce=256,
                       canonical_auth={"type": "bearer_file", "path": "/ref-only/alchemy-key3.bearer"}, now=now)
    with pytest.raises(g.ConfigError, match="older than 3600"):
        g.build_config(template_path=TEMPLATE, registry_path=REGISTRY,
                       evidence_path=EVIDENCE, quote_raw_path=quote_file(tmp_path),
                       quote_asof_utc="2026-01-01T00:00:00+00:00", starting_nonce=256,
                       canonical_auth={"type": "bearer_file", "path": "/ref-only/alchemy-key3.bearer"}, now=now)


def test_write_is_exclusive_and_never_overwrites(tmp_path):
    target = tmp_path / "fund-config.json"
    g.write_new_config(target, {"activation_mode": "LIVE_ROOT_ONLY"})
    original = target.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(g.ConfigError, match="overwrite"):
        g.write_new_config(target, {"activation_mode": "changed"})
    assert target.read_bytes() == original
