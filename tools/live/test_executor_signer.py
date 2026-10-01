"""R20-LIVE-SIGN: offline tests for tools/live/executor_signer.py. No network, no real/funded key:
every key here is a random throw-away generated in-process (or written to a tmp dir)."""
from __future__ import annotations

import copy
import inspect
import logging
import os
import pickle
import re
import socket
from pathlib import Path

import pytest
from eth_account import Account
from eth_keys.constants import SECPK1_N

from tools.live import executor_signer as es
from tools.live._live_test_support import (
    BLOCK, EXECUTOR, MAX_AMOUNT, NOW, OTHER_TOKEN, POOL_BAD, POOL_V2, POOL_V3, SIGN_KW, USDG, V4_KEY, V4_POOL_ID, WETH,
    calldata, make_signer, new_key, v2_leg, v3_leg, write_key_file,
)

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted in an offline test")

    monkeypatch.setattr(socket.socket, "connect", boom)


def sign(signer=None, data=None, **over):
    signer = signer or make_signer()
    kw = dict(SIGN_KW)
    kw.update(over)
    return signer.sign_execute_arb(data if data is not None else calldata(), **kw)


def base_tx(signer, data=None):
    return {
        "type": 2, "chainId": 4663, "nonce": 7, "to": signer.executor_address, "value": 0, "gas": 1_000_000,
        "maxFeePerGas": 10**8, "maxPriorityFeePerGas": 0, "data": data or calldata(),
    }


# ---------------------------------------------------------------------------
# happy path + offline recovery
# ---------------------------------------------------------------------------
def test_sign_recovers_signer_address_offline_and_pins_fields():
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes

    s = make_signer()
    out = sign(s)
    assert Account.recover_transaction(out.raw) == s.address
    d = TypedTransaction.from_bytes(HexBytes(out.raw)).as_dict()
    assert "0x" + bytes(d["to"]).hex() == EXECUTOR.lower()
    assert d["value"] == 0 and d["chainId"] == 4663 and d["type"] == 2 and d["nonce"] == 7
    assert tuple(d["accessList"]) == ()
    assert "0x" + bytes(d["data"]).hex() == calldata().lower()
    assert d["gas"] == 1_500_000 and d["maxFeePerGas"] == 10**8
    assert out.tx_hash.startswith("0x") and len(out.tx_hash) == 66
    assert out.plan["minProfit"] == 1000


def test_signer_does_not_increment_nonce():
    s = make_signer()
    a, b = sign(s, nonce=7), sign(s, nonce=7)
    assert a.nonce == b.nonce == 7 and a.tx_hash == b.tx_hash  # deterministic, nothing auto-advanced
    assert sign(s, nonce=9).nonce == 9


@pytest.mark.parametrize(
    "leg_a,leg_b",
    [
        (v3_leg(), v2_leg()),
        (v2_leg(), V4_KEY),
        (bytes(12) + v3_leg(), v3_leg(POOL_V2)),  # 32-byte left-padded V3 word
    ],
)
def test_all_leg_forms_accepted(leg_a, leg_b):
    pools = [POOL_V3, POOL_V2, V4_POOL_ID]
    s = make_signer(allowed_pools=pools)
    sign(s, calldata(leg_a_bytes=leg_a, leg_b_bytes=leg_b))


# ---------------------------------------------------------------------------
# guards: one test per rail
# ---------------------------------------------------------------------------
def test_guard_wrong_to():
    s = make_signer()
    tx = base_tx(s)
    tx["to"] = Account.create().address
    with pytest.raises(es.SignRefused, match="pinned"):
        s._assert_tx(tx, NOW, BLOCK)
    tx["to"] = s.executor_address
    s._assert_tx(tx, NOW, BLOCK)  # control: the pinned address passes
    tx["to"] = None
    with pytest.raises(es.SignRefused):
        s._assert_tx(tx, NOW, BLOCK)


def test_guard_executor_address_must_be_checksummed_and_nonzero():
    with pytest.raises(ValueError, match="checksum"):
        make_signer(executor=EXECUTOR.lower())
    bad = EXECUTOR[:-1] + ("A" if EXECUTOR[-1] != "A" else "b")  # break the mixed-case checksum
    if bad != EXECUTOR:
        with pytest.raises(ValueError, match="checksum"):
            make_signer(executor=bad)
    with pytest.raises(ValueError):
        make_signer(executor="0x" + "00" * 20)


def test_guard_wrong_selector():
    s = make_signer()
    data = "0xdeadbeef" + calldata()[10:]
    with pytest.raises(es.SignRefused, match=r"selector must be executeArb \(0x5e24f239\)"):
        sign(s, data)
    with pytest.raises(es.SignRefused):
        sign(s, "0x")
    with pytest.raises(es.SignRefused):
        sign(s, "0x5e24f2")  # truncated selector
    assert es.EXECUTE_ARB_SELECTOR_LITERAL == "0x5e24f239"


def test_guard_value_nonzero():
    s = make_signer()
    tx = base_tx(s)
    tx["value"] = 1
    with pytest.raises(es.SignRefused, match="value"):
        s._assert_tx(tx, NOW, BLOCK)
    tx["value"] = False  # bool is not an int here
    with pytest.raises(es.SignRefused, match="value"):
        s._assert_tx(tx, NOW, BLOCK)


@pytest.mark.parametrize("bad", [1, 4662, 42161, True])
def test_guard_wrong_chain_id(bad):
    s = make_signer()
    tx = base_tx(s)
    tx["chainId"] = bad
    with pytest.raises(es.SignRefused, match="chainId"):
        s._assert_tx(tx, NOW, BLOCK)


def test_guard_tx_type_and_extra_fields():
    s = make_signer()
    tx = base_tx(s)
    tx["type"] = 0
    with pytest.raises(es.SignRefused, match="type"):
        s._assert_tx(tx, NOW, BLOCK)
    tx = base_tx(s)
    tx["accessList"] = []
    with pytest.raises(es.SignRefused, match="unexpected fields"):
        s._assert_tx(tx, NOW, BLOCK)
    tx = base_tx(s)
    del tx["data"]
    with pytest.raises(es.SignRefused, match="unexpected fields"):
        s._assert_tx(tx, NOW, BLOCK)


def test_guard_min_profit_zero():
    with pytest.raises(es.SignRefused, match="minProfit"):
        sign(data=calldata(min_profit=0))
    sign(data=calldata(min_profit=1))  # control


def test_guard_deadline():
    with pytest.raises(es.SignRefused, match="deadline is not in the future"):
        sign(data=calldata(deadline=NOW))  # == now is already over
    with pytest.raises(es.SignRefused, match="deadline is not in the future"):
        sign(data=calldata(deadline=NOW - 1))
    with pytest.raises(es.SignRefused, match="deadline is too far"):
        sign(data=calldata(deadline=NOW + es.DEFAULT_MAX_DEADLINE_HORIZON_S + 1))
    sign(data=calldata(deadline=NOW + es.DEFAULT_MAX_DEADLINE_HORIZON_S))  # boundary ok


def test_guard_max_block_number():
    with pytest.raises(es.SignRefused, match="not after the current block"):
        sign(data=calldata(max_block_number=BLOCK))  # already expired
    with pytest.raises(es.SignRefused, match="not after the current block"):
        sign(data=calldata(max_block_number=BLOCK - 3))
    with pytest.raises(es.SignRefused, match="too far ahead"):
        sign(data=calldata(max_block_number=BLOCK + es.DEFAULT_MAX_BLOCK_HORIZON + 1))
    sign(data=calldata(max_block_number=BLOCK + es.DEFAULT_MAX_BLOCK_HORIZON))  # boundary ok
    # an L1-scale current block (26M) must not be accepted as "now"
    with pytest.raises(es.SignRefused, match="L2-scale"):
        sign(data=calldata(max_block_number=26_000_005), current_block=26_000_000)


def test_guard_gas_and_fee_caps():
    s = make_signer()
    with pytest.raises(es.SignRefused, match="gas out of bounds"):
        sign(s, gas_limit=es.DEFAULT_MAX_GAS_LIMIT + 1)
    with pytest.raises(es.SignRefused, match="gas out of bounds"):
        sign(s, gas_limit=0)
    with pytest.raises(es.SignRefused, match="maxFeePerGas"):
        sign(s, max_fee_per_gas=es.DEFAULT_MAX_FEE_PER_GAS_WEI + 1)
    with pytest.raises(es.SignRefused, match="maxFeePerGas"):
        sign(s, max_fee_per_gas=0)
    with pytest.raises(es.SignRefused, match="maxPriorityFeePerGas"):
        sign(s, max_fee_per_gas=10**8, max_priority_fee_per_gas=10**8 + 1)
    with pytest.raises(es.SignRefused, match="maxPriorityFeePerGas"):
        sign(s, max_priority_fee_per_gas=-1)
    sign(s, gas_limit=es.DEFAULT_MAX_GAS_LIMIT, max_fee_per_gas=es.DEFAULT_MAX_FEE_PER_GAS_WEI)  # boundary ok
    tight = make_signer(max_gas_limit=900_000, max_fee_per_gas=5 * 10**7)  # caller can lower the caps
    with pytest.raises(es.SignRefused, match="gas out of bounds"):
        sign(tight, gas_limit=1_000_000)
    with pytest.raises(es.SignRefused, match="maxFeePerGas"):
        sign(tight, gas_limit=800_000, max_fee_per_gas=10**8)


def test_constructor_refuses_limits_above_absolute_ceilings_and_empty_whitelists():
    with pytest.raises(ValueError):
        make_signer(max_gas_limit=es.ABSOLUTE_MAX_GAS_LIMIT + 1)
    with pytest.raises(ValueError):
        make_signer(max_fee_per_gas=es.ABSOLUTE_MAX_FEE_PER_GAS_WEI + 1)
    with pytest.raises(ValueError):
        make_signer(max_deadline_horizon_s=es.ABSOLUTE_MAX_DEADLINE_HORIZON_S + 1)
    with pytest.raises(ValueError):
        make_signer(max_block_horizon=es.ABSOLUTE_MAX_BLOCK_HORIZON + 1)
    with pytest.raises(ValueError):
        make_signer(allowed_tokens=[])
    with pytest.raises(ValueError):
        make_signer(allowed_pools=[])
    with pytest.raises(ValueError):
        make_signer(max_amount_in_by_token={})
    with pytest.raises(ValueError):
        make_signer(max_amount_in_by_token={USDG: 0})
    with pytest.raises(TypeError):
        es.ExecutorSigner(b"\x01" * 32, executor_address=EXECUTOR, allowed_tokens=[USDG], allowed_pools=[POOL_V3],
                          max_amount_in_by_token=MAX_AMOUNT)  # raw bytes key is not accepted


def test_guard_nonce_type():
    s = make_signer()
    for bad in (-1, True, 1.0, "7", None, 2**64, 2**64 + 1, 2**300):
        with pytest.raises(es.SignRefused, match="nonce"):
            sign(s, nonce=bad)
    sign(s, nonce=0)
    sign(s, nonce=2**64 - 1)  # EIP-2681 maximum


def test_guard_token_whitelist():
    with pytest.raises(es.SignRefused, match="tokenQuote is not whitelisted"):
        sign(data=calldata(token_quote=OTHER_TOKEN))
    with pytest.raises(es.SignRefused, match="tokenBase is not whitelisted"):
        sign(data=calldata(token_base=OTHER_TOKEN))
    with pytest.raises(es.SignRefused, match="must differ"):
        sign(data=calldata(token_base=USDG))


def test_guard_pool_whitelist():
    with pytest.raises(es.SignRefused, match="legA pool is not whitelisted"):
        sign(data=calldata(leg_a_bytes=v3_leg(POOL_BAD)))
    with pytest.raises(es.SignRefused, match="legB pool is not whitelisted"):
        sign(data=calldata(leg_b_bytes=v2_leg(POOL_BAD)))
    with pytest.raises(es.SignRefused, match="legB pool is not whitelisted"):
        sign(make_signer(allowed_pools=[POOL_V3, POOL_V2]), calldata(leg_b_bytes=V4_KEY))  # V4 pool id not whitelisted
    s = make_signer(allowed_pools=[POOL_V3, V4_POOL_ID])
    sign(s, calldata(leg_b_bytes=V4_KEY))  # control: whitelisting the pool id lets it through
    # a V4 key with a different fee is a different pool id
    other = bytearray(V4_KEY)
    other[95] = 0x01
    with pytest.raises(es.SignRefused, match="legB pool is not whitelisted"):
        sign(s, calldata(leg_b_bytes=bytes(other)))


def test_guard_malformed_legs():
    with pytest.raises(es.SignRefused, match="unsupported leg length"):
        sign(data=calldata(leg_a_bytes=b"\x01" * 21))
    with pytest.raises(es.SignRefused, match="unsupported leg length"):
        sign(make_signer(allowed_pools=[POOL_V3, V4_POOL_ID]), calldata(leg_b_bytes=V4_KEY + b"\x00" * 32))
    with pytest.raises(es.SignRefused, match="kind"):
        bad = (3).to_bytes(32, "big") + v2_leg()[32:]
        sign(data=calldata(leg_b_bytes=bad))
    with pytest.raises(es.SignRefused, match="fee"):
        sign(data=calldata(leg_b_bytes=v2_leg(fee=10_000)))
    with pytest.raises(es.SignRefused, match="dirty"):
        sign(data=calldata(leg_a_bytes=b"\x01" + bytes(11) + v3_leg()))


def test_guard_amount_in():
    with pytest.raises(es.SignRefused, match="amountIn"):
        sign(data=calldata(amount_in=0))
    with pytest.raises(es.SignRefused, match="amountIn"):
        sign(data=calldata(amount_in=MAX_AMOUNT[USDG] + 1))
    sign(data=calldata(amount_in=MAX_AMOUNT[USDG]))  # boundary ok
    s = make_signer(max_amount_in_by_token={WETH: 10**17})  # no cap for USDG => fail closed
    with pytest.raises(es.SignRefused, match="no amountIn cap"):
        sign(s)


def test_guard_direction():
    # R20-LIVE-RUN: ArbExecutorV1 runs legA->legB iff direction == 1, legB->legA for any other value; the plan
    # builders emit 1 or 2 (268/978 S4r orders are 2). Only those two are signed; 0, 3 and 255 are refused.
    for bad in (0, 3, 255):
        with pytest.raises(es.SignRefused, match="direction"):
            sign(data=calldata(direction=bad))
    sign(data=calldata(direction=1))
    sign(data=calldata(direction=2))
    # the contract semantics the whitelist relies on (read from the Solidity source when available)
    sol = ROOT / "contracts" / "ArbExecutorV1.sol"
    if sol.exists():
        text = sol.read_text()
        assert "1 => legA then legB; otherwise legB then legA" in text and "plan.direction == 1" in text


def test_guard_calldata_must_be_canonical():
    good = calldata()
    with pytest.raises(es.SignRefused, match="canonical"):
        sign(data=good + "00")  # trailing byte
    with pytest.raises(es.SignRefused, match="canonical"):
        sign(data=good + "00" * 32)
    # dirty upper bits of tokenQuote's address word (decoder would silently ignore them)
    body = bytearray(bytes.fromhex(good[2:]))
    body[4 + 32 + 2 * 32] = 0x01  # tuple head word 2 first byte (token quote word)
    with pytest.raises(es.SignRefused):
        sign(data="0x" + bytes(body).hex())
    # uint8 direction with dirty high bits that still "decodes" as 1 + 2^255
    body = bytearray(bytes.fromhex(good[2:]))
    body[4 + 32 + 4 * 32] = 0x80
    with pytest.raises(es.SignRefused):
        sign(data="0x" + bytes(body).hex())
    with pytest.raises(es.SignRefused):
        sign(data=good.upper().replace("0X", "0x")[:-1] + "zz")  # not hex
    with pytest.raises(es.SignRefused):
        sign(data=bytes.fromhex(good[2:]))  # non-str data


def test_nothing_signed_when_refused(monkeypatch):
    s = make_signer()
    called = []
    real = Account.sign_transaction
    monkeypatch.setattr(Account, "sign_transaction", lambda self, tx: called.append(1) or real(self, tx), raising=False)
    with pytest.raises(es.SignRefused):
        sign(s, data=calldata(min_profit=0))
    assert called == []


# ---------------------------------------------------------------------------
# key file handling
# ---------------------------------------------------------------------------
def test_key_file_ok_and_signs(tmp_path):
    p = write_key_file(str(tmp_path / "k"))
    assert es.check_key_file_perms(p) == []
    k = es.load_key_file(p)
    assert isinstance(k, es.Redacted) and len(k.reveal()) == 32
    s = es.ExecutorSigner.from_key_file(
        p, executor_address=EXECUTOR, allowed_tokens=[USDG, WETH], allowed_pools=[POOL_V3, POOL_V2],
        max_amount_in_by_token=MAX_AMOUNT, clock=lambda: NOW,
    )
    assert Account.recover_transaction(sign(s).raw) == s.address


def test_key_file_mode_0644_rejected(tmp_path):
    p = write_key_file(str(tmp_path / "k"), mode=0o644)
    with pytest.raises(es.KeyFileError, match="0600"):
        es.load_key_file(p)
    assert any("0600" in x for x in es.check_key_file_perms(p))


@pytest.mark.parametrize("mode", [0o640, 0o660, 0o400, 0o700, 0o666])
def test_key_file_any_mode_but_0600_rejected(tmp_path, mode):
    p = write_key_file(str(tmp_path / "k"), mode=mode)
    with pytest.raises(es.KeyFileError):
        es.load_key_file(p)


def test_key_file_parent_dir_must_be_0700(tmp_path):
    p = write_key_file(str(tmp_path / "k"), dir_mode=0o755)
    with pytest.raises(es.KeyFileError, match="0700"):
        es.load_key_file(p)


def test_key_file_symlink_rejected(tmp_path):
    real = write_key_file(str(tmp_path / "real"))
    d = tmp_path / "linkdir"
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    link = d / "key"
    os.symlink(real, link)
    with pytest.raises(es.KeyFileError, match="symlink"):
        es.load_key_file(str(link))


def test_key_file_missing_directory_and_garbage_rejected(tmp_path):
    with pytest.raises(es.KeyFileError):
        es.load_key_file(str(tmp_path / "nope"))
    d = tmp_path / "g"
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    f = d / "key"
    secret_looking = "SECRETGARBAGE-not-hex-" + "a" * 10
    f.write_text(secret_looking)
    os.chmod(f, 0o600)
    with pytest.raises(es.KeyFileError) as ei:
        es.load_key_file(str(f))
    assert "SECRETGARBAGE" not in str(ei.value) and "SECRETGARBAGE" not in repr(ei.value)
    os.chmod(d, 0o700)
    os.mkdir(d / "sub")
    with pytest.raises(es.KeyFileError):
        es.load_key_file(str(d / "sub"))  # directory, not a regular file


def test_out_of_range_key_rejected_without_leak():
    for bad in (b"\x00" * 32, SECPK1_N.to_bytes(32, "big"), b"\xff" * 32):
        with pytest.raises(es.KeyFileError) as ei:
            es.ExecutorSigner(es.Redacted(bad), executor_address=EXECUTOR, allowed_tokens=[USDG],
                              allowed_pools=[POOL_V3], max_amount_in_by_token=MAX_AMOUNT)
        assert bad.hex() not in str(ei.value)


# ---------------------------------------------------------------------------
# secrecy
# ---------------------------------------------------------------------------
def test_redacted_never_leaks(caplog):
    raw = bytes(Account.create().key)
    r = es.Redacted(raw)
    hexkey = raw.hex()
    for rendering in (repr(r), str(r), f"{r}", f"{r!s}", f"{r!r}", "%s" % r, "%r" % r, format(r, ">20")):
        assert hexkey not in rendering and "****" in rendering
    with pytest.raises(TypeError):
        pickle.dumps(r)
    with pytest.raises(TypeError):
        copy.deepcopy(r)
    with pytest.raises(AttributeError):
        r._v = b"x"
    with caplog.at_level(logging.DEBUG):
        logging.getLogger("t").info("key=%s %r", r, r)
    assert hexkey not in caplog.text


def test_signer_repr_and_errors_never_leak(caplog):
    raw = bytes(Account.create().key)
    s = es.ExecutorSigner(es.Redacted(raw), executor_address=EXECUTOR, allowed_tokens=[USDG, WETH],
                          allowed_pools=[POOL_V3, POOL_V2], max_amount_in_by_token=MAX_AMOUNT, clock=lambda: NOW)
    hexkey = raw.hex()
    for rendering in (repr(s), str(s), f"{s}"):
        assert hexkey not in rendering and rendering == "ExecutorSigner(****)"
    with pytest.raises(TypeError):
        pickle.dumps(s)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(es.SignRefused) as ei:
            s.sign_execute_arb(calldata(min_profit=0), **{k: v for k, v in SIGN_KW.items()})
    assert hexkey not in str(ei.value) and hexkey not in caplog.text
    out = s.sign_execute_arb(calldata(), **SIGN_KW)
    assert hexkey not in repr(out)


# ---------------------------------------------------------------------------
# structure: no generic signing surface, shadow isolation
# ---------------------------------------------------------------------------
def test_no_generic_sign_interface():
    public = {n for n in dir(es.ExecutorSigner) if not n.startswith("_")}
    assert public == {"address", "executor_address", "max_gas_limit", "max_fee_per_gas", "from_key_file", "sign_execute_arb"}
    s = make_signer()
    for name in ("sign", "sign_message", "sign_transaction", "sign_hash", "signTransaction", "sign_typed_data", "sign_bytes"):
        assert not hasattr(s, name)
    with pytest.raises(AttributeError):
        s.extra = 1  # __slots__: no ad-hoc attributes
    # the module exposes no free-standing signing function either
    free = [n for n, v in vars(es).items() if inspect.isfunction(v) and not n.startswith("_") and re.match(r"sign", n, re.I)]
    assert free == []


def test_shadow_package_never_imports_signer_or_submitter():
    pat = re.compile(r"executor_signer|live_submitter|_live_test_support")
    offenders = []
    for py in sorted((ROOT / "tools" / "shadow").rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        for i, line in enumerate(py.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pat.search(line):
                offenders.append(f"{py}:{i}: {line.strip()}")
    assert offenders == []
    from tools.shadow.safety import assert_no_signing_source

    assert_no_signing_source(ROOT / "tools" / "shadow")  # the existing shadow gate still passes


def test_signer_module_has_no_broadcast_literals():
    src = (ROOT / "tools" / "live" / "executor_signer.py").read_text()
    assert "eth_sendRawTransaction" not in src and "eth_sendTransaction" not in src and "requests" not in src


# ---------------------------------------------------------------------------
# R20 review hardening
# ---------------------------------------------------------------------------
def test_module_import_does_not_pull_in_tools_shadow_pipeline():
    import subprocess
    import sys

    code = (
        "import sys; import tools.live.executor_signer, tools.live.live_submitter; "
        "bad=[m for m in sys.modules if m.startswith('tools.shadow')]; "
        "print('BAD', bad) if bad else print('CLEAN')"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert out.stdout.strip() == "CLEAN", out.stdout + out.stderr
    assert "tools.shadow.pipeline" not in out.stdout


def test_minimal_decoder_matches_the_independent_original_on_a_corpus():
    from tools.live import arbplan_decode as mine
    from tools.live import verify_arbplan_calldata as orig

    corpus = [
        calldata(), calldata(direction=0), calldata(leg_a_bytes=v2_leg(), leg_b_bytes=V4_KEY), calldata(min_profit=0),
        calldata(amount_in=2**200), calldata(leg_a_bytes=b"\x01" * 33), calldata(leg_a_bytes=b""),
        "0x5e24f239", "0x", "0xdeadbeef" + calldata()[10:], calldata() + "00", calldata()[:-2], calldata()[:300],
        "0x" + "00" * 200, "0x5e24f239" + "ff" * 64, "nothex", "0xzz", "",
    ]
    for c in corpus:
        try:
            a = ("ok", orig.decode_execute_arb_calldata(c))
        except ValueError as e:
            a = ("err", str(e))
        try:
            b = ("ok", mine.decode_execute_arb_calldata(c))
        except ValueError as e:
            b = ("err", str(e))
        assert a == b, c[:40]


@pytest.mark.parametrize("bad_now", [float("nan"), float("inf"), float("-inf"), "1", None.__class__, True, 0, -5, [1]])
def test_now_must_be_a_finite_positive_number(bad_now):
    s = make_signer()
    with pytest.raises(es.SignRefused, match="now"):
        sign(s, now=bad_now)


def test_whitelists_and_caps_reject_zero_address_duplicates_and_trailing_newlines():
    zero = "0x" + "00" * 20
    with pytest.raises(ValueError, match="zero"):
        make_signer(allowed_tokens=[USDG, WETH, zero])
    with pytest.raises(ValueError, match="zero"):
        make_signer(allowed_pools=[POOL_V3, zero])
    with pytest.raises(ValueError, match="zero"):
        make_signer(allowed_pools=[POOL_V3, "0x" + "00" * 32])
    with pytest.raises(ValueError, match="zero"):
        make_signer(max_amount_in_by_token={zero: 5, USDG: 5})
    with pytest.raises(ValueError, match="duplicate"):
        make_signer(max_amount_in_by_token={USDG: 1, USDG.upper().replace("0X", "0x"): 10**30})
    for bad in (USDG + "\n", USDG + " ", "\n" + USDG, USDG[:-1] + "g"):
        with pytest.raises(ValueError):
            make_signer(allowed_tokens=[bad, WETH])
        with pytest.raises(ValueError):
            make_signer(allowed_pools=[POOL_V3 + "\n"])
    with pytest.raises(ValueError, match="checksum"):
        make_signer(executor=EXECUTOR + "\n")
    # the plan's own addresses are never matched with a trailing-newline-tolerant regex either
    with pytest.raises(es.SignRefused):
        sign(data=calldata(token_quote="0x" + "00" * 20))  # zero quote token is not whitelisted


def test_min_profit_floor_refuses_plans_below_the_callers_gas_cost_floor():
    s = make_signer()
    with pytest.raises(es.SignRefused, match="floor"):
        sign(s, min_profit_floor=1001)  # plan minProfit is 1000
    sign(s, min_profit_floor=1000)  # boundary ok
    sign(s)  # floor is optional
    for bad in (0, -1, True, 1.5, "5"):
        with pytest.raises(es.SignRefused, match="floor"):
            sign(s, min_profit_floor=bad)


def test_signer_settings_are_immutable_after_construction():
    s = make_signer()
    for name, val in (("_executor", "0x" + "11" * 20), ("_max_gas", 10**9), ("_tokens", frozenset()), ("_acct", None),
                      ("_pools", frozenset()), ("__class__", type("X", (es.ExecutorSigner,), {}))):
        with pytest.raises(AttributeError):
            setattr(s, name, val)
    assert s.executor_address == EXECUTOR and s.max_gas_limit == es.DEFAULT_MAX_GAS_LIMIT
    with pytest.raises(TypeError):
        es.Redacted(b"abc").__getstate__()


def test_signed_transaction_is_exactly_the_validated_one(monkeypatch):
    """Every field of the signed raw tx equals what was requested AND validated (kills sign-a-different-dict bugs)."""
    from eth_account.typed_transactions import TypedTransaction
    from eth_utils import keccak
    from hexbytes import HexBytes

    s = make_signer()
    seen = []
    cls = type(s._acct)
    real = cls.sign_transaction

    def spy(self, tx, *a, **k):
        seen.append(dict(tx))
        return real(self, tx, *a, **k)

    monkeypatch.setattr(cls, "sign_transaction", spy)
    data = calldata()
    out = s.sign_execute_arb(data, nonce=11, gas_limit=1_234_567, max_fee_per_gas=98_765_432, max_priority_fee_per_gas=123,
                             current_block=BLOCK, now=NOW)
    assert seen == [{"type": 2, "chainId": 4663, "nonce": 11, "to": EXECUTOR, "value": 0, "gas": 1_234_567,
                     "maxFeePerGas": 98_765_432, "maxPriorityFeePerGas": 123, "data": data}]
    d = TypedTransaction.from_bytes(HexBytes(out.raw)).as_dict()
    assert ("0x" + bytes(d["to"]).hex()) == EXECUTOR.lower() and d["value"] == 0 and d["chainId"] == 4663 and d["type"] == 2
    assert d["nonce"] == 11 and d["gas"] == 1_234_567 and d["maxFeePerGas"] == 98_765_432 and d["maxPriorityFeePerGas"] == 123
    assert tuple(d["accessList"]) == () and "0x" + bytes(d["data"]).hex() == data.lower()
    assert out.tx_hash == "0x" + keccak(out.raw).hex()
    assert (out.nonce, out.gas_limit, out.max_fee_per_gas, out.max_priority_fee_per_gas, out.to) == (11, 1_234_567, 98_765_432, 123, EXECUTOR)
    assert Account.recover_transaction(out.raw) == s.address


def _capture_locals_text(exc: BaseException) -> str:
    """Format the exception (and anything chained to it) with capture_locals=True, but ONLY the frames that are
    not this test module (the test itself legitimately holds the key it generated)."""
    import traceback

    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    out = []
    pending = [te]
    while pending:
        cur = pending.pop()
        for fr in cur.stack:
            if "test_executor_signer" in fr.filename or "_live_test_support" in fr.filename:
                continue
            out.append(f"{fr.filename}:{fr.lineno} {fr.name} {fr.locals}")
        out.append("".join(cur.format_exception_only()))
        for nxt in (cur.__cause__, cur.__context__):
            if nxt is not None:
                pending.append(nxt)
    return "\n".join(out)


def test_signing_failure_never_exposes_the_key_through_traceback_locals(monkeypatch):
    s = make_signer()
    hexkey = s._acct.key.hex().removeprefix("0x")
    cls = type(s._acct)

    def boom(self, tx, *a, **k):
        secret_local = hexkey  # a frame local holding the key, like eth-account's internals do
        raise RuntimeError("signing blew up " + secret_local)

    monkeypatch.setattr(cls, "sign_transaction", boom)
    with pytest.raises(es.SignRefused, match="signing failed") as ei:
        sign(s)
    e = ei.value
    assert e.__cause__ is None and e.__context__ is None and e.__suppress_context__ is True
    text = _capture_locals_text(e)
    assert hexkey not in text and hexkey[:16] not in text and "blew up" not in text
    # and the same for non-Exception BaseExceptions (e.g. an arbitrary BaseException subclass)
    class Weird(BaseException):
        pass

    def boom2(self, tx, *a, **k):
        secret_local = hexkey  # noqa: F841
        raise Weird(hexkey)

    monkeypatch.setattr(cls, "sign_transaction", boom2)
    with pytest.raises(es.SignRefused, match="signing failed") as ei2:
        sign(s)
    assert hexkey not in _capture_locals_text(ei2.value) and ei2.value.__context__ is None


def test_interrupts_are_not_swallowed_by_the_signing_wrapper(monkeypatch):
    s = make_signer()

    def boom(self, tx, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(type(s._acct), "sign_transaction", boom)
    with pytest.raises(KeyboardInterrupt):
        sign(s)


def test_key_file_failures_never_expose_file_contents_through_traceback_locals(tmp_path):
    secret = "ab" * 32
    cases = {
        "comment": "0x" + secret + "\n#comment\n",
        "too_long": secret + "cd",
        "not_hex": secret[:-1] + "z",
        "two_lines": secret + "\n" + secret,
        "spaces": " ".join(secret[i:i + 8] for i in range(0, 64, 8)),
        "trailing_junk": secret + "\x00",
    }
    for name, content in cases.items():
        d = tmp_path / name
        d.mkdir(mode=0o700)
        os.chmod(d, 0o700)
        f = d / "key"
        f.write_text(content)
        os.chmod(f, 0o600)
        with pytest.raises(es.KeyFileError) as ei:
            es.load_key_file(str(f))
        e = ei.value
        assert e.__context__ is None and e.__cause__ is None, name
        text = _capture_locals_text(e)
        assert secret not in text and secret[:20] not in text, name
        assert secret not in str(e) and secret not in repr(e)
    # frames of load_key_file itself hold no content either (inspect the live traceback frames)
    tb = ei.value.__traceback__
    checked = 0
    while tb is not None:
        if tb.tb_frame.f_code.co_filename.endswith("/live/executor_signer.py"):
            checked += 1
            for v in tb.tb_frame.f_locals.values():
                assert secret.encode() not in (v if isinstance(v, bytes) else repr(v).encode())
        tb = tb.tb_next
    assert checked >= 1


def test_key_file_valid_forms_and_fullmatch(tmp_path):
    secret = bytes(Account.create().key)
    ok = {"plain": secret.hex() + "\n", "0x": "0x" + secret.hex(), "crlf": secret.hex() + "\r\n", "padded": "  " + secret.hex() + "  \n"}
    for name, content in ok.items():
        d = tmp_path / name
        d.mkdir(mode=0o700)
        os.chmod(d, 0o700)
        f = d / "key"
        f.write_text(content)
        os.chmod(f, 0o600)
        assert es.load_key_file(str(f)).reveal() == secret, name
    for name, content in {"short": secret.hex()[:-2], "x0": "x0" + secret.hex(), "0X": "0X" + secret.hex()}.items():
        d = tmp_path / ("bad" + name)
        d.mkdir(mode=0o700)
        os.chmod(d, 0o700)
        f = d / "key"
        f.write_text(content)
        os.chmod(f, 0o600)
        with pytest.raises(es.KeyFileError):
            es.load_key_file(str(f))


def test_constructor_failure_has_no_exception_context(monkeypatch):
    import eth_account

    class Boom(Exception):
        pass

    raw = bytes(Account.create().key)  # created BEFORE from_key is patched

    def boom(key_bytes):
        secret = key_bytes.hex()
        raise Boom(secret)

    monkeypatch.setattr(eth_account.Account, "from_key", staticmethod(boom))
    with pytest.raises(es.KeyFileError) as ei:
        es.ExecutorSigner(es.Redacted(raw), executor_address=EXECUTOR, allowed_tokens=[USDG], allowed_pools=[POOL_V3],
                          max_amount_in_by_token=MAX_AMOUNT)
    assert ei.value.__context__ is None and raw.hex() not in _capture_locals_text(ei.value)


def test_v4_leg_words_must_be_clean_addresses():
    s = make_signer(allowed_pools=[POOL_V3, V4_POOL_ID])
    for off, name in ((0, "currency0"), (32, "currency1"), (128, "hooks")):
        dirty = bytearray(V4_KEY)
        dirty[off] = 0x01  # dirty upper bits: the contract would ignore them, the whitelist id would differ
        with pytest.raises(es.SignRefused, match="dirty"):
            sign(s, calldata(leg_b_bytes=bytes(dirty)))


def test_key_file_open_is_nofollow_and_post_open_recheck_catches_swaps(tmp_path, monkeypatch):
    p = write_key_file(str(tmp_path / "k"))
    seen = {}
    real_open = os.open

    def spy(path, flags, *a, **k):
        seen["flags"] = flags
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(es.os, "open", spy)
    es.load_key_file(p)
    assert seen["flags"] & os.O_NOFOLLOW
    monkeypatch.setattr(es.os, "open", real_open)

    real_fstat = os.fstat

    class Fake:
        def __init__(self, st, **over):
            self.st_mode, self.st_uid = st.st_mode, st.st_uid
            for k, v in over.items():
                setattr(self, k, v)

    for over in ({"st_uid": os.getuid() + 1}, {"st_mode": 0o100644}, {"st_mode": 0o040700}):
        monkeypatch.setattr(es.os, "fstat", lambda fd, over=over: Fake(real_fstat(fd), **over))
        with pytest.raises(es.KeyFileError, match="after open"):
            es.load_key_file(p)


def test_check_key_file_perms_flags_a_foreign_owner(tmp_path, monkeypatch):
    p = write_key_file(str(tmp_path / "k"))
    real = os.lstat

    class Fake:
        def __init__(self, st):
            self.st_mode, self.st_uid = st.st_mode, os.getuid() + 1

    monkeypatch.setattr(es.os, "lstat", lambda path, *a, **k: Fake(real(path)) if str(path) == p else real(path, *a, **k))
    assert any("not owned" in x for x in es.check_key_file_perms(p))
    with pytest.raises(es.KeyFileError, match="not owned"):
        es.load_key_file(p)


def test_calldata_must_be_a_plain_0x_str():
    s = make_signer()

    class StrSub(str):
        pass

    for bad in (StrSub(calldata()), calldata()[2:], bytes.fromhex(calldata()[2:]), 5, ["0x"]):
        with pytest.raises(es.SignRefused, match="0x hex string"):
            sign(s, bad)
