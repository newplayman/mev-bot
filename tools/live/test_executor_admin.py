"""R20-LIVE-RUN tests for tools/live/executor_admin.py (setPaused / withdraw). Offline only."""
from __future__ import annotations

import inspect
import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from eth_account import Account
from eth_account.typed_transactions import TypedTransaction
from hexbytes import HexBytes

from tools.live import admin_tx as at
from tools.live import executor_admin as ea
from tools.live import live_submitter as ls
from tools.live._live_run_test_support import EXECUTOR, FakeNode, FakeSend
from tools.live._live_test_support import write_key_file
from tools.live.build_pins import load_build_pins
from tools.live.executor_signer import load_key_file

ARMED = {"RH_LIVE_ARMED": "1"}
TOKEN = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"


class Adm:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.keyfile = Path(write_key_file(str(tmp / "keys")))
        self.acct = Account.from_key(bytes.fromhex(self.keyfile.read_text().strip()))
        self.out = tmp / "out"
        self.node = FakeNode(executor=EXECUTOR, runtime_code=load_build_pins().runtime, owner=self.acct.address,
                             balance=10**17, nonce=9, estimate=60_000)
        self.node.balances[EXECUTOR.lower()] = 5 * 10**15
        self.node.token_balances[TOKEN] = 1_234_567
        self.node.auto_receipt = True
        self.send = FakeSend(self.node)

    def run(self, command: str, *, send: bool = False, i_understand: bool = True, env: Optional[Dict[str, str]] = None, **kw: Any):
        from tools.live.live_submitter import SimClock

        return ea.run_admin(
            command=command, executor_address=EXECUTOR, key_file=self.keyfile, out_dir=self.out, send=send,
            i_understand=i_understand, read_transport=self.node, send_transport=self.send, clock=SimClock(),
            env=ARMED if env is None else env, **kw,
        )


@pytest.fixture
def adm(tmp_path):
    return Adm(tmp_path)


def decode(raw: bytes) -> Dict[str, Any]:
    return TypedTransaction.from_bytes(HexBytes(raw)).as_dict()


# ---------------------------------------------------------------------------
# set-paused
# ---------------------------------------------------------------------------
def test_set_paused_dry_run_previews_and_sends_nothing(adm):
    r = adm.run("set-paused", paused_value=True)
    assert r["mode"] == "dry_run" and r["sent"] is False and r["paused_before"] is False and r["paused_target"] is True
    assert r["calldata"] == "0x16c38b3c" + "00" * 31 + "01" and r["preview_eth_call"] == "ok"
    assert r["gas_limit"] == 72_000 and r["from"] == adm.acct.address
    assert adm.send.payloads == []
    prev = next(c for c in adm.node.calls if c["method"] == "eth_call" and c["params"][0].get("data", "").startswith("0x16c38b3c"))
    assert prev["params"][0]["from"] == adm.acct.address and prev["params"][0]["to"] == EXECUTOR
    assert stat.S_IMODE(os.stat(adm.out / "admin_dryrun.json").st_mode) == 0o600


def test_set_paused_send_verifies_the_new_state(adm):
    adm.send.on_send = lambda raw: setattr(adm.node, "paused", True)
    r = adm.run("set-paused", send=True, paused_value=True)
    assert r["verified"] is True and r["paused_after"] is True and r["state"] == "verified"
    raw = bytes.fromhex(adm.send.payloads[0]["params"][0][2:])
    d = decode(raw)
    assert "0x" + bytes(d["to"]).hex() == EXECUTOR.lower() and d["value"] == 0 and d["nonce"] == 9
    assert bytes(d["data"]).hex() == "16c38b3c" + "00" * 31 + "01" and Account.recover_transaction(raw) == adm.acct.address
    assert len(adm.send.payloads) == 1 and adm.send.payloads[0]["method"] == "eth_sendRawTransaction"


def test_set_paused_that_did_not_take_effect_is_not_verified(adm):
    r = adm.run("set-paused", send=True, paused_value=True)  # node never flips `paused`
    assert r["verified"] is False and r["state"] == "verification_failed"


def test_set_paused_is_a_noop_when_already_in_that_state(adm):
    adm.node.paused = True
    r = adm.run("set-paused", send=True, paused_value=True)
    assert r["noop"] is True and adm.send.payloads == []


def test_resume_false(adm):
    adm.node.paused = True
    adm.send.on_send = lambda raw: setattr(adm.node, "paused", False)
    r = adm.run("set-paused", send=True, paused_value=False)
    assert r["verified"] is True and r["calldata"].endswith("00" * 32)


# ---------------------------------------------------------------------------
# withdraw
# ---------------------------------------------------------------------------
def test_withdraw_max_erc20_dry_run_shows_balance_and_recipient(adm):
    r = adm.run("withdraw", token=TOKEN, amount="max")
    assert r["amount_requested"] == "max" and r["amount_to_send"] == 1_234_567 and r["executor_balance_before"] == 1_234_567
    assert r["recipient"].lower() == adm.acct.address.lower()  # only the owner can be paid
    assert r["calldata"] == "0xf3fef3a3" + TOKEN[2:].rjust(64, "0") + "ff" * 32
    assert adm.send.payloads == []
    methods = [c["method"] for c in adm.node.calls]
    assert methods.index("eth_call") < methods.index("eth_estimateGas")  # the eth_call preview comes before the estimate


def test_withdraw_eth_uses_the_executors_native_balance(adm):
    r = adm.run("withdraw", token="ETH", amount="max")
    assert r["token"] == "0x" + "00" * 20 and r["executor_balance_before"] == 5 * 10**15


def test_withdraw_send_verifies_the_balance_delta(adm):
    def on_send(raw):
        adm.node.token_balances[TOKEN] -= 1000

    adm.send.on_send = on_send
    r = adm.run("withdraw", send=True, token=TOKEN, amount="1000")
    assert r["verified"] is True and r["executor_balance_after"] == 1_234_567 - 1000
    d = decode(bytes.fromhex(adm.send.payloads[0]["params"][0][2:]))
    assert bytes(d["data"])[:4].hex() == "f3fef3a3"


def test_withdraw_with_a_wrong_balance_delta_is_not_verified(adm):
    r = adm.run("withdraw", send=True, token=TOKEN, amount="1000")  # balance never changes
    assert r["verified"] is False


def test_withdraw_refusals(adm):
    with pytest.raises(ea.AdminRefused, match="exceeds the executor's balance"):
        adm.run("withdraw", token=TOKEN, amount=str(1_234_568))
    adm.node.token_balances[TOKEN] = 0
    with pytest.raises(ea.AdminRefused, match="nothing to withdraw"):
        adm.run("withdraw", token=TOKEN, amount="max")
    for bad_amount in ("0", "-5", "1.5", "abc", ""):
        with pytest.raises(ea.AdminRefused):
            adm.run("withdraw", token=TOKEN, amount=bad_amount)
    for bad_token in ("0x1234", "USDG", "0x" + "zz" * 20):
        with pytest.raises(ea.AdminRefused, match="token"):
            adm.run("withdraw", token=bad_token, amount="1")
    with pytest.raises(ea.AdminRefused, match="needs --token"):
        adm.run("withdraw")
    with pytest.raises(ea.AdminRefused, match="needs --value"):
        adm.run("set-paused")
    with pytest.raises(ea.AdminRefused, match="command"):
        adm.run("transfer-ownership")


def test_preview_revert_blocks_the_send(adm):
    adm.node.admin_call_error = {"code": 3, "message": "execution reverted: ONLY_OWNER"}
    with pytest.raises(ea.AdminRefused, match="preview"):
        adm.run("set-paused", send=True, paused_value=True)
    assert adm.send.payloads == []


# ---------------------------------------------------------------------------
# guards shared by both commands
# ---------------------------------------------------------------------------
def test_wrong_chain_wrong_code_wrong_owner_are_refused(adm):
    adm.node.chain_id = 1
    with pytest.raises(ea.AdminRefused, match="4663"):
        adm.run("set-paused", paused_value=True)
    adm.node.chain_id = 4663
    adm.node.runtime_code = b"\x60\x00"
    with pytest.raises(ea.AdminRefused, match="pinned runtime"):
        adm.run("set-paused", paused_value=True)
    adm.node.runtime_code = load_build_pins().runtime
    adm.node.owner = Account.create().address
    with pytest.raises(ea.AdminRefused, match="owner"):
        adm.run("withdraw", token=TOKEN, amount="1")
    assert adm.send.payloads == []


def test_stuck_tx_and_low_balance_are_refused(adm):
    adm.node.pending_nonce = 10
    with pytest.raises(ea.AdminRefused, match="stuck"):
        adm.run("set-paused", paused_value=True)
    adm.node.pending_nonce = None
    adm.node.balances[adm.acct.address.lower()] = 10
    with pytest.raises(ea.AdminRefused, match="EOA balance"):
        adm.run("set-paused", paused_value=True)


@pytest.mark.parametrize("which", ["armed", "understand"])
def test_send_without_keys_is_refused_before_any_rpc(adm, which):
    kw: Dict[str, Any] = dict(send=True)
    if which == "armed":
        kw["env"] = {}
    else:
        kw["i_understand"] = False
    with pytest.raises(at.AdminTxError, match="broadcast refused"):
        adm.run("set-paused", paused_value=True, **kw)
    assert adm.send.payloads == [] and adm.node.calls == []


def test_dry_run_with_all_keys_present_still_sends_nothing(adm):
    adm.run("set-paused", paused_value=True, send=False, i_understand=True)
    assert adm.send.payloads == []


def test_send_failure_is_uncertain_and_recorded(adm):
    adm.send.error = {"code": -32000, "message": "nope"}
    with pytest.raises(at.SendFailed):
        adm.run("set-paused", send=True, paused_value=True)
    assert json.loads((adm.out / "admin_last.json").read_text())["state"] == "send_uncertain"


def test_kill_file_is_not_consulted():
    sig = inspect.signature(ea.run_admin)
    assert not [p for p in sig.parameters if "kill" in p]  # the emergency brake must work with the kill file present
    assert "kill_file" not in (Path(ea.__file__).read_text().split('"""', 2)[2])


# ---------------------------------------------------------------------------
# AdminSigner: exactly two call shapes to the pinned executor
# ---------------------------------------------------------------------------
def signer(adm):
    return ea.AdminSigner(load_key_file(str(adm.keyfile)), EXECUTOR)


def test_admin_signer_signs_only_set_paused_and_withdraw(adm):
    s = signer(adm)
    kw = dict(nonce=1, gas_limit=100_000, max_fee_per_gas=40_000_000)
    assert s.sign_call(ea.encode_set_paused(True), **kw)["raw"]
    assert s.sign_call(ea.encode_withdraw(TOKEN, 5), **kw)["raw"]
    transfer_ownership = "0xf2fde38b" + "00" * 12 + "11" * 20
    accept = "0x79ba5097"
    approve = "0x095ea7b3" + "00" * 12 + "11" * 20 + "ff" * 32
    for bad in (transfer_ownership, accept, approve, "0x", "0x16c38b3c", ea.encode_set_paused(True) + "00",
                "0x16c38b3c" + "00" * 31 + "02",  # bool word that is neither 0 nor 1
                "0xf3fef3a3" + "11" * 12 + "22" * 20 + "00" * 31 + "01",  # dirty token word
                "0xf3fef3a3" + "00" * 12 + "22" * 20 + "00" * 32,  # zero amount
                ea.encode_withdraw(TOKEN, 5).upper().replace("0X", "0x")):
        with pytest.raises(ea.AdminRefused):
            s.sign_call(bad, **kw)


def test_admin_signer_tx_shape_guards(adm):
    s = signer(adm)
    kw = dict(nonce=1, gas_limit=100_000, max_fee_per_gas=40_000_000)
    data = ea.encode_set_paused(False)
    for over, msg in ((dict(gas_limit=1_000_001), "gas"), (dict(gas_limit=0), "gas"), (dict(max_fee_per_gas=at.MAX_FEE_PER_GAS_WEI + 1), "maxFeePerGas"),
                      (dict(nonce=-1), "nonce"), (dict(max_priority_fee_per_gas=10**18), "maxPriorityFeePerGas")):
        with pytest.raises(ea.AdminRefused, match=msg):
            s.sign_call(data, **{**kw, **over})
    tx = {"type": 2, "chainId": 4663, "nonce": 0, "to": EXECUTOR, "value": 0, "gas": 100000, "maxFeePerGas": 1,
          "maxPriorityFeePerGas": 0, "data": data}
    s._assert_tx(tx)
    for k, v, msg in (("to", "0x" + "11" * 20, "pinned executor"), ("value", 1, "value"), ("chainId", 1, "chainId"), ("type", 0, "type")):
        with pytest.raises(ea.AdminRefused, match=msg):
            s._assert_tx({**tx, k: v})
    with pytest.raises(ea.AdminRefused, match="unexpected fields"):
        s._assert_tx({**tx, "accessList": []})
    assert not [a for a in dir(s) if a in ("sign", "sign_transaction", "sign_message", "sign_tx")]
    with pytest.raises(ValueError):
        ea.AdminSigner(load_key_file(str(adm.keyfile)), EXECUTOR.lower())  # not checksummed
    with pytest.raises(ValueError):
        ea.AdminSigner(load_key_file(str(adm.keyfile)), "0x" + "00" * 20)
    assert adm.keyfile.read_text().strip() not in repr(s)


def test_selectors_match_the_abi():
    abi = json.loads((Path(__file__).resolve().parent.parent.parent / "contracts" / "build" / "ArbExecutorV1.abi.json").read_text())
    names = {e["name"] for e in abi if e.get("type") == "function"}
    assert {"setPaused", "withdraw", "owner", "paused"} <= names
    assert ea.SET_PAUSED_SELECTOR == "0x16c38b3c" and ea.WITHDRAW_SELECTOR == "0xf3fef3a3"


def test_cli_defaults_and_refusal(adm, monkeypatch, capsys):
    monkeypatch.delenv("RH_LIVE_ARMED", raising=False)
    monkeypatch.setattr(ls.HttpTransport, "post", lambda self, payload: (_ for _ in ()).throw(AssertionError("network!")))
    p = ea.build_arg_parser().parse_args(["--executor-address", EXECUTOR, "--key-file", "k", "--out-dir", "o", "set-paused", "--value", "true"])
    assert p.send is False and p.i_understand is False and p.paused_value is True
    rc = ea.main(["--executor-address", EXECUTOR, "--key-file", str(adm.keyfile), "--out-dir", str(adm.tmp / "o"), "--send",
                  "withdraw", "--token", "ETH", "--amount", "max"])
    assert rc == ea.EXIT_REFUSED and "broadcast refused" in capsys.readouterr().err
