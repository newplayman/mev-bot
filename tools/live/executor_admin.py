#!/usr/bin/env python3
"""
tools/live/executor_admin.py -- R20-LIVE-RUN: owner-only administration of the deployed ArbExecutorV1.

Two commands, nothing else:

    set-paused --value true|false        ArbExecutorV1.setPaused(bool)      (emergency stop / resume)
    withdraw   --token ADDR|ETH --amount N|max    ArbExecutorV1.withdraw(address,uint256)

``AdminSigner`` signs exactly those two call shapes to the ONE pinned executor address (value 0, type 2, chainId
4663, canonical calldata, gas <= 1,000,000, fees under a hard ceiling). There is no generic signing method and
neither transferOwnership nor acceptOwnership can be built here.

DEFAULT IS A DRY RUN. Before anything is printed the tool checks: chain id, the executor's code sha256 equals the
pinned runtime hash (BUILD_INFO.json), owner() == the key's address, and an eth_call PREVIEW of the very calldata
from the owner succeeds (withdraw: also reads the balance first; the contract can only pay the owner, and the tool
shows that recipient). ``--send`` needs RH_LIVE_ARMED=1 and --i-understand-this-sends-real-transactions, checked
again inside the single broadcast function (``admin_tx.RawSender._send_raw``).

The kill file is deliberately NOT consulted by set-paused: setPaused(true) is the emergency brake and must work
while the runner's kill file exists. withdraw DOES honour it (fail-closed, shared `kill_file_present`). One tool
process per out-dir (flock). The key comes from a FILE only (0600, parent 0700).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import admin_tx as at  # noqa: E402
from tools.live import live_submitter as ls  # noqa: E402
from tools.live.build_pins import BuildPinError, load_build_pins  # noqa: E402
from tools.live.executor_signer import KeyFileError, Redacted, load_key_file  # noqa: E402
from tools.live.live_rpc import OWNER_SELECTOR, PAUSED_SELECTOR, selector  # noqa: E402

CHAIN_ID = 4663
GAS_HARD_CAP = 1_000_000
GAS_MULTIPLIER = 1.2
UINT256_MAX = 2**256 - 1
ZERO_ADDRESS = "0x" + "00" * 20
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_FAILED = 4

SET_PAUSED_SELECTOR = "0x16c38b3c"  # setPaused(bool)
WITHDRAW_SELECTOR = "0xf3fef3a3"  # withdraw(address,uint256)
BALANCE_OF_SELECTOR = "0x70a08231"  # balanceOf(address)
if (selector("setPaused(bool)"), selector("withdraw(address,uint256)"), selector("balanceOf(address)")) != (
    SET_PAUSED_SELECTOR, WITHDRAW_SELECTOR, BALANCE_OF_SELECTOR,
):  # pragma: no cover - import-time tripwire
    raise RuntimeError("admin selectors drifted")

_EXPECTED_TX_KEYS = frozenset({"type", "chainId", "nonce", "to", "value", "gas", "maxFeePerGas", "maxPriorityFeePerGas", "data"})
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")


class AdminRefused(at.AdminTxError):
    pass


def encode_set_paused(value: bool) -> str:
    if type(value) is not bool:
        raise AdminRefused("setPaused value must be a bool")
    return SET_PAUSED_SELECTOR + (1 if value else 0).to_bytes(32, "big").hex()


def encode_withdraw(token: str, amount: int) -> str:
    if not isinstance(token, str) or not _ADDR.match(token):
        raise AdminRefused("withdraw token must be a 0x + 40 hex address (use 0x000...0 for native ETH)")
    if type(amount) is not int or not (0 < amount <= UINT256_MAX):
        raise AdminRefused("withdraw amount must be an int in (0, 2^256-1]")
    return WITHDRAW_SELECTOR + bytes.fromhex(token[2:]).rjust(32, b"\x00").hex() + amount.to_bytes(32, "big").hex()


class AdminSigner:
    """Signs ONLY setPaused(bool) / withdraw(address,uint256) calls to the pinned executor."""

    __slots__ = ("_acct", "_address", "_executor")

    def __init__(self, key: Redacted, executor_address: str) -> None:
        if not isinstance(key, Redacted):
            raise TypeError("key must be a Redacted (load it with load_key_file)")
        import eth_account
        import eth_utils
        from eth_keys.constants import SECPK1_N

        if not isinstance(executor_address, str) or not eth_utils.is_checksum_address(executor_address):
            raise ValueError("executor_address must be an EIP-55 checksummed address")
        if executor_address.lower() == ZERO_ADDRESS:
            raise ValueError("executor_address must not be the zero address")
        if not (1 <= int.from_bytes(key.reveal(), "big") < SECPK1_N):
            raise KeyFileError("invalid private key")
        acct = None
        try:
            acct = eth_account.Account.from_key(key.reveal())
        except Exception:  # noqa: BLE001
            acct = None
        if acct is None:  # raised OUTSIDE the except block: no __context__, no key-parser frame
            raise KeyFileError("invalid private key")
        object.__setattr__(self, "_acct", acct)
        object.__setattr__(self, "_address", acct.address)
        object.__setattr__(self, "_executor", executor_address)

    @property
    def address(self) -> str:
        return self._address

    @staticmethod
    def _check_calldata(data: Any) -> None:
        if type(data) is not str or not re.match(r"^0x[0-9a-f]*$", data):
            raise AdminRefused("data must be lowercase 0x hex")
        raw = bytes.fromhex(data[2:])
        if len(raw) == 36 and data[:10] == SET_PAUSED_SELECTOR:
            if int.from_bytes(raw[4:36], "big") not in (0, 1):
                raise AdminRefused("setPaused argument must be 0 or 1")
            return
        if len(raw) == 68 and data[:10] == WITHDRAW_SELECTOR:
            if raw[4:16] != b"\x00" * 12:
                raise AdminRefused("withdraw token word has dirty upper bits")
            if int.from_bytes(raw[36:68], "big") == 0:
                raise AdminRefused("withdraw amount must be > 0")
            return
        raise AdminRefused("calldata is not a canonical setPaused(bool) / withdraw(address,uint256) call")

    def _assert_tx(self, tx: Dict[str, Any]) -> None:
        if not isinstance(tx, dict) or set(tx) != _EXPECTED_TX_KEYS:
            raise AdminRefused("tx has unexpected fields")
        if not isinstance(tx["to"], str) or tx["to"].lower() != self._executor.lower():
            raise AdminRefused("to must be the pinned executor address")
        if type(tx["value"]) is not int or tx["value"] != 0:
            raise AdminRefused("value must be 0")
        if type(tx["chainId"]) is not int or tx["chainId"] != CHAIN_ID:
            raise AdminRefused("chainId must be 4663")
        if type(tx["type"]) is not int or tx["type"] != 2:
            raise AdminRefused("type must be 2 (EIP-1559)")
        if type(tx["gas"]) is not int or not (0 < tx["gas"] <= GAS_HARD_CAP):
            raise AdminRefused(f"gas must be in (0, {GAS_HARD_CAP}]")
        mf, mp = tx["maxFeePerGas"], tx["maxPriorityFeePerGas"]
        if type(mf) is not int or not (0 < mf <= at.MAX_FEE_PER_GAS_WEI):
            raise AdminRefused("maxFeePerGas out of bounds")
        if type(mp) is not int or not (0 <= mp <= mf):
            raise AdminRefused("maxPriorityFeePerGas out of bounds")
        if type(tx["nonce"]) is not int or tx["nonce"] < 0:
            raise AdminRefused("nonce must be a non-negative int")
        self._check_calldata(tx["data"])

    def sign_call(self, calldata_hex: str, *, nonce: int, gas_limit: int, max_fee_per_gas: int, max_priority_fee_per_gas: int = 0) -> Dict[str, Any]:
        tx = {
            "type": 2, "chainId": CHAIN_ID, "nonce": nonce, "to": self._executor, "value": 0, "gas": gas_limit,
            "maxFeePerGas": max_fee_per_gas, "maxPriorityFeePerGas": max_priority_fee_per_gas, "data": calldata_hex,
        }
        self._assert_tx(tx)  # hard gate directly before signing
        out = None
        try:
            signed = self._acct.sign_transaction(tx)
            raw = bytes(getattr(signed, "raw_transaction", None) or signed.rawTransaction)
            out = {"raw": raw, "tx_hash": "0x" + bytes(signed.hash).hex()}
        except Exception:  # noqa: BLE001 -- the eth-account frames hold the key: nothing of them may travel with the error
            out = None
        if out is None:  # raised OUTSIDE the except block: no __cause__/__context__, no foreign frames
            raise AdminRefused("signing failed")
        return out

    def __repr__(self) -> str:
        return "AdminSigner(****)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("AdminSigner cannot be serialized")


def _executor_balance(chain: Any, executor: str, token: str) -> int:
    if token.lower() == ZERO_ADDRESS:
        return chain.balance(executor)
    res = chain.call({"to": token, "data": BALANCE_OF_SELECTOR + bytes.fromhex(executor[2:]).rjust(32, b"\x00").hex()})
    if len(res) != 2 + 64:
        raise ls.RpcError("malformed balanceOf return", kind="malformed")
    return int(res[2:], 16)


def _write_record(out_dir: Path, name: str, rec: Mapping[str, Any]) -> Path:
    path = out_dir / name
    tmp = out_dir / (name + ".tmp")
    ls._write_private_file(str(tmp), json.dumps(rec, indent=2, sort_keys=True, default=str), exclusive=False)
    os.replace(tmp, path)
    return path


def run_admin(
    *,
    command: str,
    executor_address: str,
    key_file: Path,
    out_dir: Path,
    send: bool,
    i_understand: bool,
    paused_value: Optional[bool] = None,
    token: Optional[str] = None,
    amount: Optional[str] = None,
    read_transport: Any = None,
    send_transport: Any = None,
    clock: Any = None,
    env: Optional[Mapping[str, str]] = None,
    build_dir: Optional[Path] = None,
    read_rpc_url: str = ls.READ_RPC_URL,
    sequencer_url: str = ls.SEQUENCER_URL,
    max_read_calls: int = at.DEFAULT_MAX_READ_CALLS,
    receipt_timeout_s: float = at.DEFAULT_RECEIPT_TIMEOUT_S,
    fee_multiplier: float = at.DEFAULT_FEE_MULTIPLIER,
    kill_file: Optional[str] = ls.DEFAULT_KILL_FILE,
    executor_version: str = "v1",
) -> Dict[str, Any]:
    if command not in ("set-paused", "withdraw"):
        raise AdminRefused("command must be set-paused or withdraw")
    out_dir = Path(ls._ensure_private_dir(str(out_dir)))
    with at.InstanceLock(out_dir):
        return _run_admin_locked(
            command=command, executor_address=executor_address, key_file=key_file, out_dir=out_dir, send=send,
            i_understand=i_understand, paused_value=paused_value, token=token, amount=amount, read_transport=read_transport,
            send_transport=send_transport, clock=clock, env=env, build_dir=build_dir, read_rpc_url=read_rpc_url,
            sequencer_url=sequencer_url, max_read_calls=max_read_calls, receipt_timeout_s=receipt_timeout_s,
            fee_multiplier=fee_multiplier, kill_file=kill_file, executor_version=executor_version,
        )


def _run_admin_locked(*, command, executor_address, key_file, out_dir, send, i_understand, paused_value, token, amount,
                      read_transport, send_transport, clock, env, build_dir, read_rpc_url, sequencer_url, max_read_calls,
                      receipt_timeout_s, fee_multiplier, kill_file, executor_version="v1") -> Dict[str, Any]:
    clock = clock or ls.RealClock()
    try:
        pins = load_build_pins(build_dir, version=executor_version)
    except BuildPinError as exc:
        raise AdminRefused(f"pinned build artifacts rejected: {exc}") from None
    # set-paused is the emergency brake: it never consults the kill file; withdraw does (fail-closed)
    sender = at.RawSender(send_transport, send=send, i_understand=i_understand, env=env, sequencer_url=sequencer_url,
                          kill_file=(None if command == "set-paused" else kill_file))
    if send:
        sender.require_keys()
        sender.require_transport()  # before the key is read, anything is signed or any record is written
        sender.check_kill()
    try:
        signer = AdminSigner(load_key_file(str(key_file)), executor_address)
    except (KeyFileError, ValueError) as exc:
        raise AdminRefused(f"signer: {exc}") from None
    # build + validate the calldata BEFORE any RPC
    if command == "set-paused":
        if paused_value is None:
            raise AdminRefused("set-paused needs --value true|false")
        calldata = encode_set_paused(paused_value)
    else:
        if token is None or amount is None:
            raise AdminRefused("withdraw needs --token and --amount")
        tok = ZERO_ADDRESS if str(token).upper() == "ETH" else str(token)
        amt = UINT256_MAX if str(amount).lower() == "max" else None
        if amt is None:
            if not re.match(r"^[0-9]+$", str(amount)):
                raise AdminRefused("--amount must be a positive integer (raw units) or 'max'")
            amt = int(amount)
        calldata = encode_withdraw(tok, amt)
    budget, chain = at.build_read_chain(read_transport, read_rpc_url, max_read_calls)
    try:
        try:
            cid = chain.chain_id()
            if cid != CHAIN_ID:
                raise AdminRefused(f"eth_chainId={cid}, expected {CHAIN_ID}: refusing")
            code_hash = chain.code_sha256(executor_address)
            info_name = "BUILD_INFO_V2.json" if executor_version == "v2" else "BUILD_INFO.json"
            if code_hash != pins.runtime_sha256:
                raise AdminRefused(f"executor code sha256 {code_hash} != pinned runtime {pins.runtime_sha256} ({info_name})")
            owner = chain.view_address(executor_address, OWNER_SELECTOR)
            if owner.lower() != signer.address.lower():
                raise AdminRefused(f"owner() is {owner}, not the key's address {signer.address}")
            pending = chain.nonce(signer.address, "pending")
            latest = chain.nonce(signer.address, "latest")
            if pending != latest:
                raise AdminRefused(f"pending nonce {pending} != latest {latest}: a transaction is stuck")
            result: Dict[str, Any] = {
                "mode": "send" if send else "dry_run", "command": command, "chain_id": cid, "executor": executor_address,
                "from": signer.address, "nonce": pending, "calldata": calldata, "sent": False,
                "executor_code_sha256": code_hash,
            }
            if executor_version == "v2":
                result["executor_version"] = "v2"
            if command == "set-paused":
                current = chain.view_bool(executor_address, PAUSED_SELECTOR)
                result.update({"paused_before": current, "paused_target": paused_value})
                if current == paused_value:
                    result["note"] = f"executor is already paused={current}; nothing to do"
                    result["noop"] = True
                    _write_record(out_dir, "admin_last.json", result)
                    return result
            else:
                bal = _executor_balance(chain, executor_address, tok)
                to_send = bal if amt == UINT256_MAX else amt
                result.update({"token": tok, "amount_requested": ("max" if amt == UINT256_MAX else amt),
                               "executor_balance_before": bal, "amount_to_send": to_send, "recipient": owner})
                if to_send <= 0:
                    raise AdminRefused("nothing to withdraw (balance is 0)")
                if to_send > bal:
                    raise AdminRefused(f"amount {to_send} exceeds the executor's balance {bal}")
            # eth_call preview of the exact calldata from the owner
            try:
                chain.call({"from": signer.address, "to": executor_address, "data": calldata})
            except ls.RpcError as exc:
                raise AdminRefused(f"eth_call preview reverted/failed: {exc}") from None
            gas_price = chain.gas_price()
            est = chain.estimate_gas({"from": signer.address, "to": executor_address, "data": calldata})
            fees = at.fee_plan(gas_price, est, gas_multiplier=GAS_MULTIPLIER, gas_cap=GAS_HARD_CAP, fee_multiplier=fee_multiplier)
            balance = chain.balance(signer.address)
            result.update({
                "preview_eth_call": "ok", "gas_estimate": est, "gas_limit": fees.gas_limit,
                "max_fee_per_gas_wei": fees.max_fee_per_gas, "worst_case_fee_wei": fees.worst_case_wei, "eoa_balance_wei": balance,
            })
            if balance < fees.worst_case_wei:
                raise AdminRefused(f"EOA balance {balance} wei < worst-case fee {fees.worst_case_wei} wei")
        except ls.RpcError as exc:
            raise AdminRefused(f"read failed: {exc}") from None
        if not send:
            result["note"] = "DRY RUN: nothing was signed or sent. Re-run with --send (+ keys)."
            _write_record(out_dir, "admin_dryrun.json", result)
            return result
        signed = signer.sign_call(calldata, nonce=pending, gas_limit=fees.gas_limit, max_fee_per_gas=fees.max_fee_per_gas)
        result.update({"tx_hash": signed["tx_hash"], "state": "signed_about_to_send"})
        _write_record(out_dir, "admin_last.json", result)
        try:
            returned = sender.send(signed["raw"])
        except at.SendFailed as exc:
            result.update({"state": "send_uncertain", "error": str(exc)})
            _write_record(out_dir, "admin_last.json", result)
            raise
        except at.AdminTxError as exc:  # refused inside _send_raw (keys / kill file): nothing was broadcast
            result.update({"state": "not_sent", "error": str(exc)})
            _write_record(out_dir, "admin_last.json", result)
            raise
        if returned != signed["tx_hash"]:
            result.update({"state": "send_uncertain", "error": "node returned a different tx hash"})
            _write_record(out_dir, "admin_last.json", result)
            raise at.SendFailed("the node returned a different tx hash; check the chain before doing anything else")
        result["sent"] = True
        rc = at.wait_receipt(chain, signed["tx_hash"], clock, receipt_timeout_s)
        if rc is None:
            result.update({"state": "no_receipt", "verified": False})
        else:
            status = int(str(rc.get("status", "0x0")), 16)
            result.update({"receipt_status": status, "gas_used": int(str(rc.get("gasUsed", "0x0")), 16),
                           "block_number": int(str(rc.get("blockNumber", "0x0")), 16)})
            ok = status == 1
            try:
                if command == "set-paused":
                    after = chain.view_bool(executor_address, PAUSED_SELECTOR)
                    result["paused_after"] = after
                    ok = ok and after == paused_value
                else:
                    after_bal = _executor_balance(chain, executor_address, tok)
                    result["executor_balance_after"] = after_bal
                    ok = ok and after_bal == result["executor_balance_before"] - result["amount_to_send"]
            except ls.RpcError as exc:
                ok = False
                result["post_read_error"] = str(exc)[:200]
            result["verified"] = bool(ok)
            result["state"] = "verified" if ok else "verification_failed"
        _write_record(out_dir, "admin_last.json", result)
        return result
    finally:
        budget.close()


def _parse_bool(v: str) -> bool:
    if v.lower() in ("true", "1", "yes"):
        return True
    if v.lower() in ("false", "0", "no"):
        return False
    raise argparse.ArgumentTypeError("expected true or false")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Owner-only admin of the deployed ArbExecutor (V1 or V2, dry-run by default).")
    p.add_argument("--executor-address", required=True, help="deployed executor (V1 or V2, EIP-55 checksummed)")
    p.add_argument("--key-file", type=Path, required=True, help="owner key FILE (0600, dir 0700)")
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--send", action="store_true")
    p.add_argument(at.CLI_FLAG, action="store_true", dest="i_understand")
    p.add_argument("--build-dir", type=Path, default=None)
    p.add_argument("--max-read-calls", type=int, default=at.DEFAULT_MAX_READ_CALLS)
    p.add_argument("--receipt-timeout-s", type=float, default=at.DEFAULT_RECEIPT_TIMEOUT_S)
    p.add_argument("--fee-multiplier", type=float, default=at.DEFAULT_FEE_MULTIPLIER)
    p.add_argument("--kill-file", default=ls.DEFAULT_KILL_FILE, help="fail-closed kill file honoured by withdraw (NOT by set-paused)")
    p.add_argument("--executor-version", choices=["v1", "v2"], default="v1", help="executor version: 'v1' (default) or 'v2'")
    sub = p.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("set-paused", help="setPaused(true|false)")
    sp.add_argument("--value", type=_parse_bool, required=True, dest="paused_value")
    wd = sub.add_parser("withdraw", help="withdraw(token, amount) -- pays the owner only")
    wd.add_argument("--token", required=True, help="ERC-20 address, or ETH")
    wd.add_argument("--amount", required=True, help="raw integer units, or max")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        res = run_admin(
            command=args.command, executor_address=args.executor_address, key_file=args.key_file, out_dir=args.out_dir,
            send=args.send, i_understand=args.i_understand, paused_value=getattr(args, "paused_value", None),
            token=getattr(args, "token", None), amount=getattr(args, "amount", None), build_dir=args.build_dir,
            max_read_calls=args.max_read_calls, receipt_timeout_s=args.receipt_timeout_s, fee_multiplier=args.fee_multiplier,
            kill_file=args.kill_file, executor_version=args.executor_version,
        )
    except at.SendFailed as exc:
        print(f"[executor_admin] SEND UNCERTAIN: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except at.AdminTxError as exc:
        print(f"[executor_admin] refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    print(json.dumps(res, indent=2, sort_keys=True, default=str))
    if args.send and not res.get("noop") and not res.get("verified"):
        print("[executor_admin] NOT VERIFIED -- see admin_last.json", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
