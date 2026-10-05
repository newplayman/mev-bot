"""R20-LIVE-RUN tests for tools/live/deploy_executor.py and the shared tools/live/admin_tx.py plumbing.
Offline only: fake nodes / fake sequencer, throw-away keys."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import stat
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from eth_account import Account
from eth_account.typed_transactions import TypedTransaction
from hexbytes import HexBytes

from tools.live import admin_tx as at
from tools.live import deploy_executor as de
from tools.live import live_submitter as ls
from tools.live._live_run_test_support import FakeNode, FakeSend
from tools.live._live_test_support import write_key_file
from tools.live.build_pins import BuildPinError, load_build_pins

ROOT = Path(__file__).resolve().parent.parent.parent
ARMED = {"RH_LIVE_ARMED": "1"}
KEYHEX_RE = None


class Dep:
    """A deploy scenario on disk."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.keyfile = Path(write_key_file(str(tmp / "keys")))
        self.acct = Account.from_key(bytes.fromhex(self.keyfile.read_text().strip()))
        self.out = tmp / "out"
        self.pins = load_build_pins()
        self.node = FakeNode(balance=10**17, nonce=3, gas_price=20_000_000)
        self.node.estimate_creation = 3_000_000
        self.predicted = at.predict_contract_address(self.acct.address, 3)
        self.node.executor = self.predicted
        self.node.runtime_code = self.pins.runtime
        self.node.owner = self.acct.address
        self.node.deploy_address = self.predicted
        self.node.auto_receipt = True
        self.send = FakeSend(self.node)
        self.kill = tmp / "killdir" / "LIVE_STOP"
        self.kill.parent.mkdir(parents=True, exist_ok=True)

    def run(self, *, send: bool = False, i_understand: bool = True, env: Optional[Dict[str, str]] = None, **kw: Any) -> Dict[str, Any]:
        from tools.live.live_submitter import SimClock

        kw.setdefault("kill_file", str(self.kill))
        kw.setdefault("expect_creation_sha256", self.pins.creation_sha256)
        return de.run_deploy(
            key_file=self.keyfile, out_dir=self.out, send=send, i_understand=i_understand, read_transport=self.node,
            send_transport=self.send, clock=SimClock(), env=ARMED if env is None else env, **kw,
        )


@pytest.fixture
def dep(tmp_path):
    return Dep(tmp_path)


# ---------------------------------------------------------------------------
# dry-run
# ---------------------------------------------------------------------------
def test_dry_run_prints_the_plan_and_sends_nothing(dep):
    res = dep.run(send=False)
    assert res["mode"] == "dry_run" and res["sent"] is False
    assert res["from"] == dep.acct.address and res["nonce"] == 3
    assert res["predicted_contract_address"] == dep.predicted
    assert res["gas_estimate"] == 3_000_000 and res["gas_limit"] == 3_600_000  # x1.2
    assert res["max_fee_per_gas_wei"] == 40_000_000 and res["worst_case_fee_wei"] == 3_600_000 * 40_000_000
    assert res["creation_sha256"] == dep.pins.creation_sha256
    assert dep.send.payloads == []  # nothing broadcast
    assert not (dep.out / "deploy_record.json").exists()
    assert stat.S_IMODE(os.stat(dep.out / "deploy_dryrun.json").st_mode) == 0o600
    est = next(c for c in dep.node.calls if c["method"] == "eth_estimateGas")
    assert "to" not in est["params"][0] and est["params"][0]["data"] == "0x" + dep.pins.creation.hex()


def test_dry_run_never_sends_even_with_every_key_present(dep):
    dep.run(send=False, i_understand=True, env=ARMED)
    assert dep.send.payloads == []


def test_predicted_address_known_vectors():
    s = "0x6ac7ea33f8831ea9dcc53393aaa88b25a785dbf0"
    assert at.predict_contract_address(s, 0) == "0xcd234A471b72ba2F1Ccf0A70FCABA648a5eeCD8d"
    assert at.predict_contract_address(s, 1) == "0x343c43A37D37dfF08AE8C4A11544c718AbB4fCF8"


@pytest.mark.parametrize("est,ok", [(4_166_666, True), (4_166_667, False), (5_000_000, False), (1, True)])
def test_gas_limit_is_estimate_times_1_2_and_refused_above_5m(dep, est, ok):
    dep.node.estimate_creation = est
    if ok:
        r = dep.run()
        assert r["gas_limit"] == -(-est * 12 // 10) and r["gas_limit"] <= de.GAS_HARD_CAP
    else:
        with pytest.raises(at.AdminTxError, match="hard cap"):
            dep.run()


def test_fee_ceiling_refuses_an_absurd_gas_price(dep):
    dep.node.gas_price = 10**9  # x2 = 2 gwei > 1 gwei ceiling
    with pytest.raises(at.AdminTxError, match="ceiling"):
        dep.run()


def test_refuses_when_balance_does_not_cover_the_worst_case(dep):
    dep.node.balance = 10**12
    with pytest.raises(de.DeployRefused, match="balance"):
        dep.run()


def test_refuses_when_a_tx_is_stuck(dep):
    dep.node.pending_nonce = 4
    with pytest.raises(de.DeployRefused, match="stuck"):
        dep.run()


def test_chain_id_mismatch_is_refused_before_anything_else(dep):
    dep.node.chain_id = 1
    with pytest.raises(de.DeployRefused, match="4663"):
        dep.run(send=True)
    assert [c["method"] for c in dep.node.calls] == ["eth_chainId"]
    assert dep.send.payloads == []


# ---------------------------------------------------------------------------
# pinned bytecode
# ---------------------------------------------------------------------------
def _copy_build(tmp: Path) -> Path:
    bd = tmp / "build_copy"
    shutil.copytree(ROOT / "contracts" / "build", bd)
    return bd


def test_creation_bytecode_hash_mismatch_is_refused_before_any_rpc(dep, tmp_path):
    bd = _copy_build(tmp_path)
    f = bd / "ArbExecutorV1.creation.hex"
    f.write_text(f.read_text().replace("60", "61", 1))  # tampered bytes, BUILD_INFO unchanged
    with pytest.raises(de.DeployRefused, match="sha256 mismatch"):
        dep.run(send=True, build_dir=bd)
    assert dep.node.calls == [] and dep.send.payloads == []


def test_bytes_hash_mismatch_with_matching_file_hash_is_refused(dep, tmp_path):
    bd = _copy_build(tmp_path)
    info = json.loads((bd / "BUILD_INFO.json").read_text())
    info["creation"]["sha256_of_bytes"] = "0" * 64  # file hash still right, decoded-bytes hash wrong
    (bd / "BUILD_INFO.json").write_text(json.dumps(info))
    with pytest.raises(de.DeployRefused, match="bytecode sha256 mismatch"):
        dep.run(build_dir=bd)
    assert dep.node.calls == []


def test_build_pins_failure_modes(tmp_path):
    for mutate, msg in (
        (lambda i: i["creation"].update(bytes=1), "length"),
        (lambda i: i["creation"].pop("file"), "incomplete"),
        (lambda i: i.pop("runtime"), "no 'runtime'"),
        (lambda i: i["runtime"].update(file="../x.hex"), "bare file name"),
    ):
        bd = tmp_path / f"b{abs(hash(msg))}"
        shutil.copytree(ROOT / "contracts" / "build", bd)
        info = json.loads((bd / "BUILD_INFO.json").read_text())
        mutate(info)
        (bd / "BUILD_INFO.json").write_text(json.dumps(info))
        with pytest.raises(BuildPinError, match=msg):
            load_build_pins(bd)
    with pytest.raises(BuildPinError):
        load_build_pins(tmp_path / "missing")


def test_pins_come_from_build_info_not_from_code(tmp_path):
    # a rebuilt contract (new BUILD_INFO + hex files) is picked up without any code change
    bd = _copy_build(tmp_path)
    new = bytes.fromhex("6001600055")
    (bd / "ArbExecutorV1.creation.hex").write_text("0x" + new.hex() + "\n")
    info = json.loads((bd / "BUILD_INFO.json").read_text())
    info["creation"].update(bytes=len(new), sha256_of_bytes=hashlib.sha256(new).hexdigest(),
                            sha256_of_file=hashlib.sha256((bd / "ArbExecutorV1.creation.hex").read_bytes()).hexdigest())
    (bd / "BUILD_INFO.json").write_text(json.dumps(info))
    assert load_build_pins(bd).creation == new
    src = (ROOT / "tools" / "live" / "deploy_executor.py").read_text() + (ROOT / "tools" / "live" / "live_runner.py").read_text()
    for pin in (load_build_pins().creation_sha256, load_build_pins().runtime_sha256):
        assert pin not in src and pin[:12] not in src


# ---------------------------------------------------------------------------
# keys (send)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("which", ["send_flag", "armed", "understand"])
def test_send_without_a_key_is_refused_before_signing_or_reading(dep, which):
    kw: Dict[str, Any] = dict(send=True, i_understand=True, env=ARMED)
    if which == "send_flag":
        kw["send"] = False
        res = dep.run(**kw)  # no --send => dry run, never a send
        assert res["mode"] == "dry_run" and dep.send.payloads == []
        return
    if which == "armed":
        kw["env"] = {}
    if which == "understand":
        kw["i_understand"] = False
    with pytest.raises(at.AdminTxError, match="broadcast refused"):
        dep.run(**kw)
    assert dep.send.payloads == [] and dep.node.calls == []


def test_key_file_rules_are_those_of_the_executor_signer(dep):
    os.chmod(dep.keyfile, 0o644)
    with pytest.raises(de.DeployRefused, match="0600"):
        dep.run()
    os.chmod(dep.keyfile, 0o600)
    link = dep.tmp / "keys" / "link"
    os.symlink(dep.keyfile, link)
    with pytest.raises(de.DeployRefused, match="symlink"):
        de.run_deploy(key_file=link, out_dir=dep.out, send=False, i_understand=False, read_transport=dep.node, env={})


# ---------------------------------------------------------------------------
# send
# ---------------------------------------------------------------------------
def test_send_deploys_polls_and_verifies(dep):
    res = dep.run(send=True)
    assert res["sent"] is True and res["verified"] is True and res["state"] == "verified"
    assert len(dep.send.payloads) == 1 and dep.send.payloads[0]["method"] == "eth_sendRawTransaction"
    raw = bytes.fromhex(dep.send.payloads[0]["params"][0][2:])
    d = TypedTransaction.from_bytes(HexBytes(raw)).as_dict()
    assert bytes(d["to"]) == b"" and bytes(d["data"]) == dep.pins.creation and d["value"] == 0 and d["chainId"] == 4663
    assert d["nonce"] == 3 and d["gas"] == 3_600_000 and Account.recover_transaction(raw) == dep.acct.address
    rec = json.loads((dep.out / "deploy_record.json").read_text())
    assert rec["contract_address"] == dep.predicted and rec["tx_hash"] == res["tx_hash"]
    assert rec["gas_used"] == dep.node.receipt_gas_used and rec["actual_fee_wei"] == dep.node.receipt_gas_used * 20_000_000
    assert rec["block_number"] and set(rec["checks"]) >= {
        "receipt_status_1", "address_matches_prediction", "runtime_code_hash", "owner_is_deployer", "not_paused"}
    assert all(rec["checks"].values()) and rec["runtime_sha256_onchain"] == dep.pins.runtime_sha256
    assert stat.S_IMODE(os.stat(dep.out / "deploy_record.json").st_mode) == 0o600
    # the key never reaches the record / dry-run files
    keyhex = dep.keyfile.read_text().strip()
    for f in dep.out.iterdir():
        assert keyhex not in f.read_text()


@pytest.mark.parametrize(
    "tweak,failed_check",
    [
        (lambda n, d: setattr(n, "runtime_code", b"\x60\x00"), "runtime_code_hash"),
        (lambda n, d: setattr(n, "owner", Account.create().address), "owner_is_deployer"),
        (lambda n, d: setattr(n, "paused", True), "not_paused"),
        (lambda n, d: setattr(n, "deploy_address", Account.create().address), "address_matches_prediction"),
        (lambda n, d: setattr(n, "receipt_status", 0), "receipt_status_1"),
    ],
)
def test_post_deploy_verification_failures_are_recorded(dep, tweak, failed_check):
    tweak(dep.node, dep)
    if failed_check == "address_matches_prediction":
        dep.node.executor = dep.node.deploy_address  # code/owner reads follow the (wrong) address
    res = dep.run(send=True)
    assert res["verified"] is False and res["state"] == "verification_failed"
    assert res["checks"][failed_check] is False
    rec = json.loads((dep.out / "deploy_record.json").read_text())
    assert rec["verified"] is False


def test_no_receipt_is_recorded_not_verified(dep):
    dep.node.auto_receipt = False
    res = dep.run(send=True, receipt_timeout_s=3.0)
    assert res["verified"] is False and res["state"] == "no_receipt" and res["sent"] is True


def test_a_second_send_is_blocked_by_the_record(dep):
    dep.run(send=True)
    reads = len(dep.node.calls)
    with pytest.raises(de.DeployRefused, match="already exists"):
        dep.run(send=True)
    assert len(dep.send.payloads) == 1
    assert len(dep.node.calls) == reads  # refused up front: before the key is read, before ANY chain read or signing


def test_send_failure_is_uncertain_and_leaves_evidence(dep):
    dep.send.error = {"code": -32000, "message": "boom"}
    with pytest.raises(at.SendFailed, match="may or may not"):
        dep.run(send=True)
    rec = json.loads((dep.out / "deploy_record.json").read_text())
    assert rec["state"] == "send_uncertain" and rec["tx_hash"].startswith("0x")


def test_hash_mismatch_from_the_node_is_uncertain(dep):
    dep.send.reply_hash = "0x" + "11" * 32
    with pytest.raises(at.SendFailed):
        dep.run(send=True)
    assert json.loads((dep.out / "deploy_record.json").read_text())["state"] == "send_uncertain"


# ---------------------------------------------------------------------------
# DeploySigner: one tx shape only
# ---------------------------------------------------------------------------
def _signer(dep):
    from tools.live.executor_signer import load_key_file

    return de.DeploySigner(load_key_file(str(dep.keyfile)), dep.pins.creation)


def test_deploy_signer_refuses_everything_but_the_pinned_creation(dep):
    s = _signer(dep)
    good = dict(nonce=3, gas_limit=3_000_000, max_fee_per_gas=40_000_000)
    assert s.sign_creation(**good)["raw"]
    for over, msg in (
        (dict(gas_limit=5_000_001), "gas"),
        (dict(gas_limit=0), "gas"),
        (dict(max_fee_per_gas=at.MAX_FEE_PER_GAS_WEI + 1), "maxFeePerGas"),
        (dict(max_fee_per_gas=0), "maxFeePerGas"),
        (dict(nonce=-1), "nonce"),
        (dict(max_priority_fee_per_gas=10**18), "maxPriorityFeePerGas"),
    ):
        with pytest.raises(de.DeployRefused, match=msg):
            s.sign_creation(**{**good, **over})
    tx = {"type": 2, "chainId": 4663, "nonce": 0, "value": 0, "gas": 100000, "maxFeePerGas": 1, "maxPriorityFeePerGas": 0,
          "data": "0x" + dep.pins.creation.hex()}
    s._assert_tx(tx)
    for k, v, msg in (("data", "0x6000", "pinned creation"), ("value", 1, "value"), ("chainId", 1, "chainId"), ("type", 0, "type")):
        with pytest.raises(de.DeployRefused, match=msg):
            s._assert_tx({**tx, k: v})
    with pytest.raises(de.DeployRefused, match="unexpected fields"):
        s._assert_tx({**tx, "to": "0x" + "11" * 20})
    with pytest.raises(de.DeployRefused, match="unexpected fields"):
        s._assert_tx({**tx, "accessList": []})
    # no generic signing surface, secret never printed
    assert not [a for a in dir(s) if a in ("sign", "sign_transaction", "sign_message", "sign_tx")]
    assert "Redacted" not in repr(s) and dep.keyfile.read_text().strip() not in repr(s)
    with pytest.raises(TypeError):
        import pickle

        pickle.dumps(s)


# ---------------------------------------------------------------------------
# structure: single broadcast function, no leaks
# ---------------------------------------------------------------------------
def _literal_hits(path: Path, targets) -> list:
    src = path.read_text()
    tree = ast.parse(src)
    hits = []

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in targets:
            hits.append(fn or "<module>")
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    return hits


def test_broadcast_method_name_only_inside__send_raw():
    targets = {"eth_sendRawTransaction", "eth_sendRawTransactionConditional"}
    path = ROOT / "tools" / "live" / "admin_tx.py"
    assert _literal_hits(path, targets) == ["_send_raw"]
    src = path.read_text()
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "_send_raw")
    for i, line in enumerate(src.splitlines(), 1):
        if "eth_sendRawTransaction" in line:
            assert fn.lineno <= i <= fn.end_lineno, f"broadcast literal outside _send_raw at line {i}"
    assert "Conditional" not in src
    for other in ("deploy_executor.py", "executor_admin.py", "live_runner.py", "live_rpc.py", "live_submit_adapter.py",
                  "build_pins.py", "executor_signer.py", "governor.py", "arbplan.py"):
        assert "eth_sendRawTransaction" not in (ROOT / "tools" / "live" / other).read_text(), other
    for banned in ("eth_sendTransaction", "eth_sign", "personal_sign", "os.environ.get(\"PRIVATE", "argv_key"):
        for name in ("admin_tx.py", "deploy_executor.py", "executor_admin.py"):
            assert banned not in (ROOT / "tools" / "live" / name).read_text()


def test_send_transport_only_touched_in_init_and_send_raw():
    tree = ast.parse((ROOT / "tools" / "live" / "admin_tx.py").read_text())
    users = set()

    def walk(node: ast.AST, fn: Optional[str]) -> None:
        if isinstance(node, ast.FunctionDef):
            fn = node.name
        if isinstance(node, ast.Attribute) and node.attr == "_transport":
            users.add(fn)
        for c in ast.iter_child_nodes(node):
            walk(c, fn)

    walk(tree, None)
    assert users == {"__init__", "_send_raw"}


def test_send_raw_rechecks_all_keys_and_validates_the_host():
    node = FakeNode()
    send = FakeSend(node)
    for kw, env in (
        (dict(send=False, i_understand=True), ARMED), (dict(send=True, i_understand=False), ARMED),
        (dict(send=True, i_understand=True), {}), (dict(send=True, i_understand=True), {"RH_LIVE_ARMED": "0"}),
    ):
        s = at.RawSender(send, env=env, **kw)
        with pytest.raises(at.AdminTxError, match="broadcast refused"):
            s._send_raw(b"\x01")
    assert send.payloads == []
    with pytest.raises(ls.SendRefused):
        at.RawSender(send, send=True, i_understand=True, env=ARMED, sequencer_url="https://example.com")
    with pytest.raises(ls.SendRefused):
        at.build_read_chain(None, "https://example-chainstack.invalid", 5)
    ok = at.RawSender(send, send=True, i_understand=True, env=ARMED)
    assert ok._send_raw(b"\x01\x02").startswith("0x") and len(send.payloads) == 1


def test_main_cli_is_dry_run_by_default_and_refuses_send_without_keys(dep, capsys, monkeypatch):
    monkeypatch.delenv("RH_LIVE_ARMED", raising=False)
    monkeypatch.setattr(ls.HttpTransport, "post", lambda self, payload: (_ for _ in ()).throw(AssertionError("network!")))
    assert de.main(["--key-file", str(dep.keyfile), "--out-dir", str(dep.tmp / "o2"), "--send"]) == de.EXIT_REFUSED
    assert "broadcast refused" in capsys.readouterr().err
    p = de.build_arg_parser().parse_args(["--key-file", "k", "--out-dir", "o"])
    assert p.send is False and p.i_understand is False


def test_evidence_is_on_disk_before_the_broadcast(dep):
    seen = {}

    def on_send(raw):
        seen.update(json.loads((dep.out / "deploy_record.json").read_text()))

    dep.send.on_send = on_send
    dep.run(send=True)
    assert seen["state"] == "signed_about_to_send" and seen["tx_hash"].startswith("0x")


@pytest.mark.parametrize("tamper", [lambda t: t + "\n\n", lambda t: t.upper().replace("0X", "0x")])
def test_file_hash_is_checked_even_when_the_decoded_bytes_are_identical(tmp_path, tamper):
    bd = _copy_build(tmp_path)
    f = bd / "ArbExecutorV1.creation.hex"
    f.write_text(tamper(f.read_text()))  # same bytecode, different file bytes
    with pytest.raises(BuildPinError, match="file sha256 mismatch"):
        load_build_pins(bd)


# ---------------------------------------------------------------------------
# BLOCKER-1 (final review): the CLI never injects a send transport -- --send must build the real one, and a send that
# cannot broadcast must fail BEFORE anything is signed or recorded
# ---------------------------------------------------------------------------
def patch_http(monkeypatch, node, send):
    built = []

    def factory(url, allowed):
        built.append(url)
        return send if url == ls.SEQUENCER_URL else node

    monkeypatch.setattr(ls, "HttpTransport", factory)
    return built


def test_main_send_builds_the_sequencer_transport_and_the_payload_arrives(dep, monkeypatch, capsys):
    built = patch_http(monkeypatch, dep.node, dep.send)
    monkeypatch.setenv("RH_LIVE_ARMED", "1")
    code = de.main([
        "--key-file", str(dep.keyfile), "--out-dir", str(dep.out), "--send", at.CLI_FLAG, "--kill-file", str(dep.kill),
        "--expect-creation-sha256", dep.pins.creation_sha256, "--receipt-timeout-s", "5",
    ])
    assert code == de.EXIT_OK, capsys.readouterr().err
    assert ls.SEQUENCER_URL in built  # the sequencer host went through the allow-list validation in HttpTransport(...)
    assert len(dep.send.payloads) == 1 and dep.send.payloads[0]["method"] == "eth_sendRawTransaction"
    assert json.loads((dep.out / "deploy_record.json").read_text())["state"] == "verified"


def test_raw_sender_constructs_the_real_transport_only_with_send(monkeypatch):
    built = []
    monkeypatch.setattr(ls, "HttpTransport", lambda url, allowed: built.append((url, allowed)) or object())
    at.RawSender(None, send=False, i_understand=True, env=ARMED)
    assert built == []  # dry run: no transport at all
    s = at.RawSender(None, send=True, i_understand=True, env=ARMED)
    assert built == [(ls.SEQUENCER_URL, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)]
    s.require_transport()  # no exception


def test_send_without_any_transport_is_refused_before_signing_and_before_any_record(dep):
    sender = at.RawSender(None, send=False, i_understand=True, env=ARMED)  # a sender that cannot broadcast
    with pytest.raises(at.AdminTxError, match="no send transport"):
        sender.require_transport()
    # run_deploy: simulate a sender with no transport by making the real constructor give none
    orig = at.RawSender.__init__

    def no_transport(self, transport, **kw):
        orig(self, transport, **kw)
        self._has_transport = False
        self._transport = None

    at.RawSender.__init__ = no_transport
    try:
        with pytest.raises(at.AdminTxError, match="no send transport"):
            dep.run(send=True)
    finally:
        at.RawSender.__init__ = orig
    assert not (dep.out / "deploy_record.json").exists() and dep.send.payloads == []
    assert not [c for c in dep.node.calls if c["method"] == "eth_estimateGas"]  # refused before even reading the chain


def test_a_refusal_inside_send_raw_leaves_no_deploy_record_that_blocks_the_retry(dep):
    """Keys refuse at the broadcast point (nothing sent): the retry must not be blocked by a 'send_uncertain' record."""
    real = at.RawSender.check_kill
    state = {"n": 0}

    def late(self):
        state["n"] += 1
        if state["n"] == 2:
            raise at.AdminTxError("kill file present or unreadable (test)")
        return real(self)

    at.RawSender.check_kill = late
    try:
        with pytest.raises(at.AdminTxError, match="kill file"):
            dep.run(send=True)
    finally:
        at.RawSender.check_kill = real
    assert dep.send.payloads == [] and not (dep.out / "deploy_record.json").exists()
    assert json.loads((dep.out / "deploy_not_sent.json").read_text())["state"] == "not_sent"
    assert dep.run(send=True)["verified"] is True  # the retry is not blocked


def test_send_requires_expect_creation_sha256_equal_to_build_info(dep):
    with pytest.raises(de.DeployRefused, match="needs --expect-creation-sha256"):
        dep.run(send=True, expect_creation_sha256=None)
    with pytest.raises(de.DeployRefused, match="needs --expect-creation-sha256"):
        dep.run(send=True, expect_creation_sha256="")
    with pytest.raises(de.DeployRefused, match="!= BUILD_INFO"):
        dep.run(send=True, expect_creation_sha256="00" * 32)
    assert dep.send.payloads == [] and not (dep.out / "deploy_record.json").exists()
    # case / 0x prefix are accepted, the dry run does not need it
    assert dep.run(send=True, expect_creation_sha256="0x" + dep.pins.creation_sha256.upper())["verified"] is True


def test_deploy_honours_the_kill_file_fail_closed(dep):
    dep.kill.write_text("x")
    with pytest.raises(at.AdminTxError, match="kill file"):
        dep.run(send=True)
    assert dep.send.payloads == [] and not (dep.out / "deploy_record.json").exists()
    dep.kill.unlink()
    with pytest.raises(at.AdminTxError, match="kill file"):
        dep.run(send=True, kill_file=str(dep.tmp / "missing_dir" / "LIVE_STOP"))
    assert dep.send.payloads == []


def test_two_processes_on_one_out_dir_are_refused_by_the_instance_lock(dep):
    with at.InstanceLock(Path(ls._ensure_private_dir(str(dep.out)))):
        with pytest.raises(at.AdminTxError, match="another deploy/admin process"):
            dep.run(send=False)
    dep.run(send=False)  # released on exit


def test_the_first_record_is_created_exclusively_no_check_then_write_window(dep):
    out = Path(ls._ensure_private_dir(str(dep.out)))
    de._write_record(out, {"state": "x"}, first=True)
    with pytest.raises(de.DeployRefused, match="already exists"):
        de._write_record(out, {"state": "y"}, first=True)
    assert json.loads((out / "deploy_record.json").read_text())["state"] == "x"
    # a record planted as a symlink is not followed
    os.unlink(out / "deploy_record.json")
    os.symlink(dep.tmp / "elsewhere", out / "deploy_record.json")
    with pytest.raises(de.DeployRefused):
        de._write_record(out, {"state": "z"}, first=True)
    assert not (dep.tmp / "elsewhere").exists()


def test_fee_multiplier_below_one_is_refused(dep):
    for bad in (0.5, 0.0, float("nan"), float("inf"), True):
        with pytest.raises(at.AdminTxError, match="fee multiplier"):
            dep.run(fee_multiplier=bad)


# ---------------------------------------------------------------------------
# m2: signing failures carry no key material (capture_locals) and no context
# ---------------------------------------------------------------------------
def _frames_text(exc):
    """Everything capture_locals would show for the frames OUTSIDE this test file (the test's own frame legitimately
    holds the fake key's bytes while pytest.raises is active), plus the exception chain."""
    import traceback

    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    parts = [repr(exc), repr(exc.__cause__), repr(exc.__context__)]
    for fr in te.stack:
        if fr.filename != __file__:
            parts.append(fr.filename + str(fr.lineno) + str(fr.locals))
    return "\n".join(parts)


_KEYHEX = "11" * 32  # module level: a test-frame local would itself show up in capture_locals


def test_deploy_signer_failures_leak_nothing_and_carry_no_context(monkeypatch):
    from tools.live.executor_signer import Redacted

    s = de.DeploySigner(Redacted(bytes.fromhex(_KEYHEX)), b"\x60\x00")
    cls = type(s._acct)

    def boom(self, tx, *a, **k):
        pk = self.key  # a frame local holding the key, like the real eth-account internals
        raise RuntimeError("boom " + str(pk))

    monkeypatch.setattr(cls, "sign_transaction", boom)
    with pytest.raises(de.DeployRefused, match="signing failed") as ei:
        s.sign_creation(nonce=1, gas_limit=100000, max_fee_per_gas=10**8)
    e = ei.value
    assert e.__cause__ is None and e.__context__ is None
    txt = _frames_text(e)
    assert _KEYHEX not in txt and "boom" not in txt
    # KeyboardInterrupt is not swallowed
    monkeypatch.setattr(cls, "sign_transaction", lambda self, tx, *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        s.sign_creation(nonce=1, gas_limit=100000, max_fee_per_gas=10**8)


def test_deploy_signer_constructor_failure_has_no_context(monkeypatch):
    import eth_account
    from tools.live.executor_signer import KeyFileError, Redacted

    def bad(key):
        raise ValueError("parse failure with " + key.hex())

    monkeypatch.setattr(eth_account.Account, "from_key", staticmethod(bad))
    with pytest.raises(KeyFileError, match="invalid private key") as ei:
        de.DeploySigner(Redacted(bytes.fromhex("11" * 32)), b"\x60\x00")
    assert ei.value.__cause__ is None and ei.value.__context__ is None
    assert "11" * 32 not in _frames_text(ei.value)


def test_a_record_that_appears_after_the_up_front_check_still_blocks_the_send(dep, monkeypatch):
    """The race the O_EXCL creation closes: another process writes deploy_record.json between the 'does a record exist?'
    check and our own first write. Nothing may be broadcast."""
    real = de.DeploySigner.sign_creation

    def planted(self, **kw):
        out = real(self, **kw)
        (dep.out / "deploy_record.json").write_text(json.dumps({"state": "other_process"}))  # appears right before our write
        return out

    monkeypatch.setattr(de.DeploySigner, "sign_creation", planted)
    with pytest.raises(de.DeployRefused, match="already exists"):
        dep.run(send=True)
    assert dep.send.payloads == []
    assert json.loads((dep.out / "deploy_record.json").read_text())["state"] == "other_process"  # not overwritten
