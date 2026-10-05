"""Tests for ArbExecutorV2 deployment using deploy_executor.py."""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from eth_account import Account

from tools.live import admin_tx as at
from tools.live import deploy_executor as de
from tools.live._live_run_test_support import FakeNode, FakeSend
from tools.live._live_test_support import write_key_file
from tools.live.build_pins import BuildPinError, load_build_pins

ARMED = {"RH_LIVE_ARMED": "1"}


class DepV2:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.keyfile = Path(write_key_file(str(tmp / "keys")))
        self.acct = Account.from_key(bytes.fromhex(self.keyfile.read_text().strip()))
        self.out = tmp / "out"
        self.pins_v2 = load_build_pins(version="v2")
        self.pins_v1 = load_build_pins(version="v1")
        self.node = FakeNode(balance=10**17, nonce=3, gas_price=20_000_000)
        self.node.estimate_creation = 3_000_000
        self.predicted = at.predict_contract_address(self.acct.address, 3)
        self.node.executor = self.predicted
        self.node.runtime_code = self.pins_v2.runtime
        self.node.owner = self.acct.address
        self.node.deploy_address = self.predicted
        self.node.auto_receipt = True
        self.send = FakeSend(self.node)
        self.kill = tmp / "killdir" / "LIVE_STOP"
        self.kill.parent.mkdir(parents=True, exist_ok=True)

    def run(self, *, send: bool = False, i_understand: bool = True, env: Optional[Dict[str, str]] = None, **kw: Any) -> Dict[str, Any]:
        from tools.live.live_submitter import SimClock

        kw.setdefault("kill_file", str(self.kill))
        kw.setdefault("executor_version", "v2")
        kw.setdefault("expect_creation_sha256", self.pins_v2.creation_sha256)
        return de.run_deploy(
            key_file=self.keyfile,
            out_dir=self.out,
            send=send,
            i_understand=i_understand,
            read_transport=self.node,
            send_transport=self.send,
            clock=SimClock(),
            env=ARMED if env is None else env,
            **kw,
        )


@pytest.fixture
def dep_v2(tmp_path):
    return DepV2(tmp_path)


def test_dry_run_v2_success(dep_v2):
    res = dep_v2.run(send=False)
    assert res["mode"] == "dry_run"
    assert res["sent"] is False
    assert res["creation_sha256"] == dep_v2.pins_v2.creation_sha256
    assert res["creation_sha256"] != dep_v2.pins_v1.creation_sha256
    assert dep_v2.send.payloads == []
    assert not (dep_v2.out / "deploy_record.json").exists()
    assert (dep_v2.out / "deploy_dryrun.json").exists()
    est = next(c for c in dep_v2.node.calls if c["method"] == "eth_estimateGas")
    assert est["params"][0]["data"] == "0x" + dep_v2.pins_v2.creation.hex()


def test_v2_sha_mismatch_refused(dep_v2):
    # Pass v1 sha256 to v2 deploy with send=True
    with pytest.raises(de.DeployRefused, match="!= BUILD_INFO creation sha256"):
        dep_v2.run(send=True, expect_creation_sha256=dep_v2.pins_v1.creation_sha256)


def test_v2_already_recorded_refused(dep_v2):
    # Ensure dir exists with 0700
    dep_v2.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dep_v2.out, 0o700)
    rec = dep_v2.out / "deploy_record.json"
    rec.write_text("{}")
    with pytest.raises(de.DeployRefused, match="already exists"):
        dep_v2.run(send=True)


def test_v2_send_success(dep_v2):
    res = dep_v2.run(send=True)
    assert res["sent"] is True
    assert (dep_v2.out / "deploy_record.json").exists()
    assert res["runtime_sha256_expected"] == dep_v2.pins_v2.runtime_sha256
    assert res["runtime_sha256_onchain"] == dep_v2.pins_v2.runtime_sha256
    assert res["verified"] is True

