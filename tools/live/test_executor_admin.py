"""R20-LIVE-RUN tests for tools/live/executor_admin.py (setPaused / withdraw). Offline only."""
from __future__ import annotations

import inspect
import json
import shutil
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
        self.kill = tmp / "killdir" / "LIVE_STOP"
        self.kill.parent.mkdir(parents=True, exist_ok=True)

    def run(self, command: str, *, send: bool = False, i_understand: bool = True, env: Optional[Dict[str, str]] = None, **kw: Any):
        from tools.live.live_submitter import SimClock

        kw.setdefault("kill_file", str(self.kill))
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


def test_set_paused_ignores_the_kill_file_the_emergency_brake_must_work(adm):
    adm.kill.write_text("stop")
    adm.send.on_send = lambda raw: setattr(adm.node, "paused", True)
    r = adm.run("set-paused", send=True, paused_value=True)
    assert r["verified"] is True and len(adm.send.payloads) == 1
    # ... even when the kill file's directory is gone (fail-closed applies to withdraw only)
    shutil.rmtree(adm.kill.parent)
    adm.node.paused = False
    adm.out.joinpath("admin_last.json").unlink()
    adm.run("set-paused", send=True, paused_value=True)


@pytest.mark.parametrize("how", ["present", "dangling_symlink", "parent_missing", "empty_path"])
def test_withdraw_honours_the_kill_file_fail_closed_before_anything_is_signed(adm, how):
    kf = str(adm.kill)
    if how == "present":
        adm.kill.write_text("stop")
    elif how == "dangling_symlink":
        os.symlink(adm.tmp / "nowhere", adm.kill)
    elif how == "parent_missing":
        kf = str(adm.tmp / "no_such_dir" / "LIVE_STOP")
    else:
        kf = ""
    with pytest.raises(at.AdminTxError, match="kill file"):
        adm.run("withdraw", send=True, token="ETH", amount="1000", kill_file=kf)
    assert adm.send.payloads == [] and not (adm.out / "admin_last.json").exists()


def test_withdraw_sends_when_the_kill_file_is_absent_under_a_reachable_parent(adm):
    r = adm.run("withdraw", send=True, token="ETH", amount="1000")
    assert len(adm.send.payloads) == 1 and r["sent"] is True


def test_a_kill_file_refusal_inside_send_raw_is_recorded_as_not_sent(adm):
    """The kill file appears AFTER the up-front check: _send_raw refuses; nothing was broadcast and it says so."""
    real = at.RawSender.check_kill
    calls = {"n": 0}

    def late(self):
        calls["n"] += 1
        if calls["n"] == 2:  # 1st = up-front, 2nd = inside _send_raw
            raise at.AdminTxError("kill file present or unreadable (test)")
        return real(self)

    at.RawSender.check_kill = late
    try:
        with pytest.raises(at.AdminTxError, match="kill file"):
            adm.run("withdraw", send=True, token="ETH", amount="1000")
    finally:
        at.RawSender.check_kill = real
    assert adm.send.payloads == []
    assert json.loads((adm.out / "admin_last.json").read_text())["state"] == "not_sent"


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


# ---------------------------------------------------------------------------
# BLOCKER-1 (final review): main() reaches the sequencer through the real transport constructor
# ---------------------------------------------------------------------------
def _patch_http(monkeypatch, adm):
    built = []

    def factory(url, allowed):
        built.append(url)
        return adm.send if url == ls.SEQUENCER_URL else adm.node

    monkeypatch.setattr(ls, "HttpTransport", factory)
    return built


def _main_args(adm, *tail):
    return [
        "--executor-address", EXECUTOR, "--key-file", str(adm.keyfile), "--out-dir", str(adm.out), "--send", at.CLI_FLAG,
        "--kill-file", str(adm.kill), "--receipt-timeout-s", "5", *tail,
    ]


def test_main_set_paused_send_delivers_the_payload(adm, monkeypatch, capsys):
    built = _patch_http(monkeypatch, adm)
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    adm.send.on_send = lambda raw: setattr(adm.node, "paused", True)
    code = ea.main(_main_args(adm, "set-paused", "--value", "true"))
    assert code == ea.EXIT_OK, capsys.readouterr().err
    assert ls.SEQUENCER_URL in built and len(adm.send.payloads) == 1
    assert adm.send.payloads[0]["method"] == "eth_sendRawTransaction"
    assert json.loads((adm.out / "admin_last.json").read_text())["state"] == "verified"


def test_main_withdraw_send_delivers_the_payload(adm, monkeypatch, capsys):
    built = _patch_http(monkeypatch, adm)
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    adm.send.on_send = lambda raw: adm.node.balances.__setitem__(EXECUTOR.lower(), 5 * 10**15 - 1000)
    code = ea.main(_main_args(adm, "withdraw", "--token", "ETH", "--amount", "1000"))
    assert code == ea.EXIT_OK, capsys.readouterr().err
    assert ls.SEQUENCER_URL in built and len(adm.send.payloads) == 1
    assert json.loads((adm.out / "admin_last.json").read_text())["state"] == "verified"


def test_main_send_without_the_keys_never_builds_a_transport_or_touches_the_chain(adm, monkeypatch, capsys):
    built = _patch_http(monkeypatch, adm)
    monkeypatch.delenv("RH_LIVE_ARMED", raising=False)
    assert ea.main(_main_args(adm, "set-paused", "--value", "true")) == ea.EXIT_REFUSED
    assert adm.send.payloads == [] and adm.node.calls == [] and not (adm.out / "admin_last.json").exists()


def test_set_paused_without_a_transport_is_refused_before_signing_and_recording(adm):
    orig = at.RawSender.__init__

    def no_transport(self, transport, **kw):
        orig(self, transport, **kw)
        self._has_transport = False
        self._transport = None

    at.RawSender.__init__ = no_transport
    try:
        with pytest.raises(at.AdminTxError, match="no send transport"):
            adm.run("set-paused", send=True, paused_value=True)
    finally:
        at.RawSender.__init__ = orig
    assert adm.node.calls == [] and not (adm.out / "admin_last.json").exists()


def test_evidence_is_on_disk_before_the_broadcast(adm):
    seen = {}

    def on_send(raw):
        rec = json.loads((adm.out / "admin_last.json").read_text())  # must already exist
        seen.update(rec)
        adm.node.paused = True

    adm.send.on_send = on_send
    r = adm.run("set-paused", send=True, paused_value=True)
    assert seen["state"] == "signed_about_to_send" and seen["tx_hash"] == r["tx_hash"]


def test_two_admin_processes_on_one_out_dir_are_refused(adm):
    with at.InstanceLock(Path(ls._ensure_private_dir(str(adm.out)))):
        with pytest.raises(at.AdminTxError, match="another deploy/admin process"):
            adm.run("set-paused", paused_value=True)


def test_fee_multiplier_below_one_is_refused_by_the_admin_tool(adm):
    for bad in (0.99, float("nan")):
        with pytest.raises(at.AdminTxError, match="fee multiplier"):
            adm.run("set-paused", paused_value=True, fee_multiplier=bad)


_KEYHEX = "22" * 32


def _frames_text(exc):
    import traceback

    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    parts = [repr(exc), repr(exc.__cause__), repr(exc.__context__)]
    for fr in te.stack:
        if fr.filename != __file__:
            parts.append(fr.filename + str(fr.lineno) + str(fr.locals))
    return "\n".join(parts)


def test_admin_signer_failures_leak_nothing_and_carry_no_context(monkeypatch):
    from tools.live.executor_signer import Redacted

    s = ea.AdminSigner(Redacted(bytes.fromhex(_KEYHEX)), EXECUTOR)
    cls = type(s._acct)

    def boom(self, tx, *a, **k):
        pk = self.key
        raise RuntimeError("boom " + str(pk))

    monkeypatch.setattr(cls, "sign_transaction", boom)
    with pytest.raises(ea.AdminRefused, match="signing failed") as ei:
        s.sign_call(ea.encode_set_paused(True), nonce=1, gas_limit=100000, max_fee_per_gas=10**8)
    assert ei.value.__cause__ is None and ei.value.__context__ is None
    assert _KEYHEX not in _frames_text(ei.value) and "boom" not in _frames_text(ei.value)


def test_admin_signer_constructor_failure_has_no_context(monkeypatch):
    import eth_account
    from tools.live.executor_signer import KeyFileError, Redacted

    def bad(key):
        raise ValueError("parse failure with " + key.hex())

    monkeypatch.setattr(eth_account.Account, "from_key", staticmethod(bad))
    with pytest.raises(KeyFileError, match="invalid private key") as ei:
        ea.AdminSigner(Redacted(bytes.fromhex(_KEYHEX)), EXECUTOR)
    assert ei.value.__cause__ is None and ei.value.__context__ is None


def test_executor_admin_v2_dry_run_set_paused_and_withdraw(tmp_path):
    kf = Path(write_key_file(str(tmp_path / "keys")))
    acct = Account.from_key(bytes.fromhex(kf.read_text().strip()))
    node = FakeNode(
        executor=EXECUTOR,
        runtime_code=load_build_pins(version="v2").runtime,
        owner=acct.address,
        balance=10**17,
        nonce=9,
        estimate=60_000,
    )
    node.balances[EXECUTOR.lower()] = 5 * 10**15
    node.token_balances[TOKEN] = 1_234_567
    node.auto_receipt = True
    send = FakeSend(node)
    kill = tmp_path / "killdir" / "LIVE_STOP"
    kill.parent.mkdir(parents=True, exist_ok=True)

    from tools.live.live_submitter import SimClock

    # set-paused dry run
    r_pause = ea.run_admin(
        command="set-paused", executor_address=EXECUTOR, key_file=kf, out_dir=tmp_path / "out_p", send=False,
        i_understand=True, read_transport=node, send_transport=send, clock=SimClock(),
        env=ARMED, kill_file=str(kill), paused_value=True, executor_version="v2",
    )
    assert r_pause["mode"] == "dry_run"
    assert r_pause["executor_version"] == "v2"
    assert r_pause["calldata"] == "0x16c38b3c" + "00" * 31 + "01"

    # withdraw dry run
    r_with = ea.run_admin(
        command="withdraw", executor_address=EXECUTOR, key_file=kf, out_dir=tmp_path / "out_w", send=False,
        i_understand=True, read_transport=node, send_transport=send, clock=SimClock(),
        env=ARMED, kill_file=str(kill), token=TOKEN, amount="500000", executor_version="v2",
    )
    assert r_with["mode"] == "dry_run"
    assert r_with["executor_version"] == "v2"
    assert r_with["amount_to_send"] == 500000


def test_executor_admin_cross_version_pins_refused(tmp_path):
    kf = Path(write_key_file(str(tmp_path / "keys")))
    acct = Account.from_key(bytes.fromhex(kf.read_text().strip()))

    from tools.live.live_submitter import SimClock

    kill = tmp_path / "killdir" / "LIVE_STOP"
    kill.parent.mkdir(parents=True, exist_ok=True)

    # 1. On-chain is V2, admin uses v1 pins (default) -> refused
    node_v2 = FakeNode(
        executor=EXECUTOR,
        runtime_code=load_build_pins(version="v2").runtime,
        owner=acct.address,
        balance=10**17,
        nonce=9,
        estimate=60_000,
    )
    with pytest.raises(ea.AdminRefused, match="BUILD_INFO.json"):
        ea.run_admin(
            command="set-paused", executor_address=EXECUTOR, key_file=kf, out_dir=tmp_path / "out_1", send=False,
            i_understand=True, read_transport=node_v2, send_transport=FakeSend(node_v2), clock=SimClock(),
            env=ARMED, kill_file=str(kill), paused_value=True, executor_version="v1",
        )

    # 2. On-chain is V1, admin uses v2 pins -> refused
    node_v1 = FakeNode(
        executor=EXECUTOR,
        runtime_code=load_build_pins(version="v1").runtime,
        owner=acct.address,
        balance=10**17,
        nonce=9,
        estimate=60_000,
    )
    with pytest.raises(ea.AdminRefused, match="BUILD_INFO_V2.json"):
        ea.run_admin(
            command="set-paused", executor_address=EXECUTOR, key_file=kf, out_dir=tmp_path / "out_2", send=False,
            i_understand=True, read_transport=node_v1, send_transport=FakeSend(node_v1), clock=SimClock(),
            env=ARMED, kill_file=str(kill), paused_value=True, executor_version="v2",
        )

