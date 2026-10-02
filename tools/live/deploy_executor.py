#!/usr/bin/env python3
"""
tools/live/deploy_executor.py -- R20-LIVE-RUN (B3): deploy the PINNED ArbExecutorV1 or ArbExecutorV2 to RH mainnet (chain 4663).

This tool can deploy exactly one of two things: the creation bytecode recorded in contracts/build/BUILD_INFO.json
(for --executor-version v1, default) or contracts/build/BUILD_INFO_V2.json (for --executor-version v2).
(``load_build_pins`` verifies the hex file's sha256, then the decoded bytecode's sha256 and length; no hash is
hard-coded here). ``DeploySigner`` signs exactly one transaction shape -- a contract creation (no ``to``) whose
``data`` is byte-for-byte that creation bytecode, value 0, type 2, chainId 4663, gas <= 5,000,000, fees under a
hard ceiling. It has no generic signing method.

DEFAULT IS A DRY RUN: it prints sender, nonce, gas estimate (eth_estimateGas x 1.2, refused if above 5,000,000),
the worst-case fee and the PREDICTED contract address (keccak(rlp([sender, nonce]))), and sends nothing.
``--send`` additionally needs RH_LIVE_ARMED=1 and ``--i-understand-this-sends-real-transactions`` (all three are
re-checked inside the single broadcast function, ``admin_tx.RawSender._send_raw``, reached through ``RawSender.send``). After sending it polls the
receipt and verifies: status 1, contract address == prediction, eth_getCode sha256 == the pinned runtime hash,
owner() == deployer, paused() == false; the outcome is written to <out-dir>/deploy_record.json (0600).

The deployer key comes from a FILE only (0600, parent 0700, same rules as ExecutorSigner). Nothing here reads a
key from argv or the environment. A deploy_record.json written by an earlier --send blocks a second --send.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import admin_tx as at  # noqa: E402
from tools.live import live_submitter as ls  # noqa: E402
from tools.live.build_pins import BuildPinError, BuildPins, load_build_pins  # noqa: E402
from tools.live.executor_signer import KeyFileError, Redacted, load_key_file  # noqa: E402
from tools.live.live_rpc import OWNER_SELECTOR, PAUSED_SELECTOR  # noqa: E402

CHAIN_ID = 4663
GAS_HARD_CAP = 5_000_000
GAS_MULTIPLIER = 1.2
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_FAILED = 4

_EXPECTED_TX_KEYS = frozenset({"type", "chainId", "nonce", "value", "gas", "maxFeePerGas", "maxPriorityFeePerGas", "data"})


class DeployRefused(at.AdminTxError):
    pass


class DeploySigner:
    """Signs ONE transaction shape: the pinned ArbExecutorV1 creation. Holds the key privately."""

    __slots__ = ("_acct", "_address", "_creation")

    def __init__(self, key: Redacted, creation: bytes) -> None:
        if not isinstance(key, Redacted):
            raise TypeError("key must be a Redacted (load it with load_key_file)")
        if not isinstance(creation, bytes) or not creation:
            raise ValueError("creation bytecode must be non-empty bytes")
        import eth_account
        from eth_keys.constants import SECPK1_N

        if not (1 <= int.from_bytes(key.reveal(), "big") < SECPK1_N):
            raise KeyFileError("invalid private key")
        acct = None
        try:
            acct = eth_account.Account.from_key(key.reveal())
        except Exception:  # noqa: BLE001 -- never leak details
            acct = None
        if acct is None:  # raised OUTSIDE the except block: no __context__, no frame of the key parser in the traceback
            raise KeyFileError("invalid private key")
        object.__setattr__(self, "_acct", acct)
        object.__setattr__(self, "_address", acct.address)
        object.__setattr__(self, "_creation", creation)

    @property
    def address(self) -> str:
        return self._address

    def _assert_tx(self, tx: Dict[str, Any]) -> None:
        if not isinstance(tx, dict) or set(tx) != _EXPECTED_TX_KEYS:
            raise DeployRefused("tx has unexpected fields (no `to`, no accessList, no extras)")
        if type(tx["chainId"]) is not int or tx["chainId"] != CHAIN_ID:
            raise DeployRefused("chainId must be 4663")
        if type(tx["type"]) is not int or tx["type"] != 2:
            raise DeployRefused("type must be 2 (EIP-1559)")
        if type(tx["value"]) is not int or tx["value"] != 0:
            raise DeployRefused("value must be 0")
        if type(tx["nonce"]) is not int or tx["nonce"] < 0:
            raise DeployRefused("nonce must be a non-negative int")
        if type(tx["gas"]) is not int or not (0 < tx["gas"] <= GAS_HARD_CAP):
            raise DeployRefused(f"gas must be in (0, {GAS_HARD_CAP}]")
        mf, mp = tx["maxFeePerGas"], tx["maxPriorityFeePerGas"]
        if type(mf) is not int or not (0 < mf <= at.MAX_FEE_PER_GAS_WEI):
            raise DeployRefused("maxFeePerGas out of bounds")
        if type(mp) is not int or not (0 <= mp <= mf):
            raise DeployRefused("maxPriorityFeePerGas out of bounds")
        if tx["data"] != "0x" + self._creation.hex():
            raise DeployRefused("data is not the pinned creation bytecode")

    def sign_creation(self, *, nonce: int, gas_limit: int, max_fee_per_gas: int, max_priority_fee_per_gas: int = 0) -> Dict[str, Any]:
        tx = {
            "type": 2, "chainId": CHAIN_ID, "nonce": nonce, "value": 0, "gas": gas_limit,
            "maxFeePerGas": max_fee_per_gas, "maxPriorityFeePerGas": max_priority_fee_per_gas,
            "data": "0x" + self._creation.hex(),
        }
        self._assert_tx(tx)  # hard gate directly before signing, on the exact dict that is signed
        out = None
        try:
            signed = self._acct.sign_transaction(tx)
            raw = bytes(getattr(signed, "raw_transaction", None) or signed.rawTransaction)
            out = {"raw": raw, "tx_hash": "0x" + bytes(signed.hash).hex()}
        except Exception:  # noqa: BLE001 -- the eth-account frames hold the key: nothing of them may travel with the error
            out = None
        if out is None:  # raised OUTSIDE the except block: no __cause__/__context__, no foreign frames
            raise DeployRefused("signing failed")
        return out

    def __repr__(self) -> str:
        return "DeploySigner(****)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("DeploySigner cannot be serialized")


def _write_record(out_dir: Path, rec: Mapping[str, Any], *, first: bool = False) -> Path:
    """`first=True` creates deploy_record.json with O_EXCL: the "is there already a record?" check and the creation
    are ONE atomic step (no check-then-write window between two tool processes). Later updates replace atomically."""
    path = out_dir / "deploy_record.json"
    text = json.dumps(rec, indent=2, sort_keys=True, default=str)
    if first:
        try:
            ls._write_private_file(str(path), text, exclusive=True)
        except FileExistsError:
            raise DeployRefused(f"{path} already exists: a deploy was already attempted from this out-dir") from None
        return path
    tmp = out_dir / "deploy_record.json.tmp"
    ls._write_private_file(str(tmp), text, exclusive=False)
    os.replace(tmp, path)
    return path


def run_deploy(
    *,
    key_file: Path,
    out_dir: Path,
    send: bool,
    i_understand: bool,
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
    expect_creation_sha256: Optional[str] = None,
    executor_version: str = "v1",
) -> Dict[str, Any]:
    """Returns the result dict (also printed/written). Raises DeployRefused / AdminTxError on a refusal. One process
    per out-dir (flock). With send=True the broadcast needs: the three keys, a fail-closed kill-file check, and
    `expect_creation_sha256` equal to BUILD_INFO's creation hash (the operator states what they mean to deploy)."""
    out_dir = Path(ls._ensure_private_dir(str(out_dir)))
    with at.InstanceLock(out_dir):
        return _run_deploy_locked(
            key_file=key_file, out_dir=out_dir, send=send, i_understand=i_understand, read_transport=read_transport,
            send_transport=send_transport, clock=clock, env=env, build_dir=build_dir, read_rpc_url=read_rpc_url,
            sequencer_url=sequencer_url, max_read_calls=max_read_calls, receipt_timeout_s=receipt_timeout_s,
            fee_multiplier=fee_multiplier, kill_file=kill_file, expect_creation_sha256=expect_creation_sha256,
            executor_version=executor_version,
        )


def _run_deploy_locked(*, key_file, out_dir, send, i_understand, read_transport, send_transport, clock, env, build_dir,
                       read_rpc_url, sequencer_url, max_read_calls, receipt_timeout_s, fee_multiplier, kill_file,
                       expect_creation_sha256, executor_version="v1") -> Dict[str, Any]:
    clock = clock or ls.RealClock()
    try:
        pins: BuildPins = load_build_pins(build_dir, version=executor_version)
    except BuildPinError as exc:
        raise DeployRefused(f"pinned build artifacts rejected: {exc}") from None
    record_path = out_dir / "deploy_record.json"
    if send and os.path.lexists(record_path):
        raise DeployRefused(f"{record_path} already exists: a deploy was already attempted from this out-dir. "
                            "Verify the chain state yourself, then move the record away on purpose.")
    # the keys are checked up front for --send (they are re-checked inside _send_raw as well)
    sender = at.RawSender(send_transport, send=send, i_understand=i_understand, env=env, sequencer_url=sequencer_url,
                          kill_file=kill_file)
    if send:
        sender.require_keys()
        sender.require_transport()  # before the key is read, anything is signed or any record is written
        sender.check_kill()
        want = (expect_creation_sha256 or "").lower().removeprefix("0x")
        if not want:
            raise DeployRefused("--send needs --expect-creation-sha256 (the creation bytecode hash you mean to deploy)")
        if want != pins.creation_sha256.lower():
            raise DeployRefused(f"--expect-creation-sha256 {want} != BUILD_INFO creation sha256 {pins.creation_sha256}")
    try:
        signer = DeploySigner(load_key_file(str(key_file)), pins.creation)
    except KeyFileError as exc:
        raise DeployRefused(f"key file: {exc}") from None
    budget, chain = at.build_read_chain(read_transport, read_rpc_url, max_read_calls)
    try:
        try:
            cid = chain.chain_id()
            if cid != CHAIN_ID:
                raise DeployRefused(f"eth_chainId={cid}, expected {CHAIN_ID}: refusing")
            deployer = signer.address
            pending = chain.nonce(deployer, "pending")
            latest = chain.nonce(deployer, "latest")
            if pending != latest:
                raise DeployRefused(f"pending nonce {pending} != latest {latest}: a transaction is stuck; resolve it first")
            gas_price = chain.gas_price()
            est = chain.estimate_gas({"from": deployer, "data": "0x" + pins.creation.hex()})
            fees = at.fee_plan(gas_price, est, gas_multiplier=GAS_MULTIPLIER, gas_cap=GAS_HARD_CAP, fee_multiplier=fee_multiplier)
            balance = chain.balance(deployer)
        except ls.RpcError as exc:
            raise DeployRefused(f"read failed: {exc}") from None
        predicted = at.predict_contract_address(deployer, pending)
        result: Dict[str, Any] = {
            "mode": "send" if send else "dry_run",
            "chain_id": cid,
            "from": deployer,
            "nonce": pending,
            "gas_estimate": est,
            "gas_limit": fees.gas_limit,
            "gas_hard_cap": GAS_HARD_CAP,
            "gas_price_wei": fees.gas_price_wei,
            "max_fee_per_gas_wei": fees.max_fee_per_gas,
            "worst_case_fee_wei": fees.worst_case_wei,
            "balance_wei": balance,
            "predicted_contract_address": predicted,
            "creation_sha256": pins.creation_sha256,
            "runtime_sha256_expected": pins.runtime_sha256,
            "build_info_sha256": pins.build_info_sha256,
            "solc_version": pins.solc_version,
            "sent": False,
        }
        if executor_version == "v2":
            result["executor_version"] = "v2"
        if balance < fees.worst_case_wei:
            raise DeployRefused(f"balance {balance} wei < worst-case fee {fees.worst_case_wei} wei")
        if not send:
            result["note"] = "DRY RUN: nothing was signed or sent. Re-run with --send (+ keys) to deploy."
            ls._write_private_file(str(out_dir / "deploy_dryrun.json"), json.dumps(result, indent=2, sort_keys=True), exclusive=False)
            return result

        signed = signer.sign_creation(nonce=pending, gas_limit=fees.gas_limit, max_fee_per_gas=fees.max_fee_per_gas)
        result.update({"tx_hash": signed["tx_hash"], "state": "signed_about_to_send"})
        _write_record(out_dir, result, first=True)  # charge-then-send: evidence on disk BEFORE the broadcast (O_EXCL)
        try:
            returned = sender.send(signed["raw"])
        except at.SendFailed as exc:
            result.update({"state": "send_uncertain", "error": str(exc)})
            _write_record(out_dir, result)
            raise
        except at.AdminTxError as exc:  # refused inside _send_raw (keys / kill file): NOTHING was broadcast
            result.update({"state": "not_sent", "error": str(exc)})
            ls._write_private_file(str(out_dir / "deploy_not_sent.json"), json.dumps(result, indent=2, sort_keys=True, default=str), exclusive=False)
            os.unlink(out_dir / "deploy_record.json")  # a record that is not "a deploy was attempted" must not block the retry
            raise
        if returned != signed["tx_hash"]:
            result.update({"state": "send_uncertain", "error": f"node returned hash {returned} != {signed['tx_hash']}"})
            _write_record(out_dir, result)
            raise at.SendFailed("the node returned a different tx hash; check the chain before doing anything else")
        result["sent"] = True
        rc = at.wait_receipt(chain, signed["tx_hash"], clock, receipt_timeout_s)
        if rc is None:
            result.update({"state": "no_receipt", "verified": False})
            _write_record(out_dir, result)
            return result
        _verify_deployment(result, rc, chain, pins, deployer, predicted)
        _write_record(out_dir, result)
        return result
    finally:
        budget.close()


def _verify_deployment(result: Dict[str, Any], rc: Mapping[str, Any], chain: Any, pins: BuildPins, deployer: str, predicted: str) -> None:
    checks: Dict[str, Any] = {}
    status = int(str(rc.get("status", "0x0")), 16)
    gas_used = int(str(rc.get("gasUsed", "0x0")), 16)
    egp = int(str(rc.get("effectiveGasPrice", "0x0")), 16)
    result.update({
        "block_number": int(str(rc.get("blockNumber", "0x0")), 16), "gas_used": gas_used,
        "effective_gas_price_wei": egp, "actual_fee_wei": gas_used * egp, "receipt_status": status,
        "contract_address": rc.get("contractAddress"),
    })
    checks["receipt_status_1"] = status == 1
    ca = rc.get("contractAddress")
    checks["address_matches_prediction"] = isinstance(ca, str) and ca.lower() == predicted.lower()
    addr = ca if isinstance(ca, str) else predicted
    try:
        got = chain.code_sha256(addr)
        checks["runtime_code_hash"] = got == pins.runtime_sha256
        result["runtime_sha256_onchain"] = got
        owner = chain.view_address(addr, OWNER_SELECTOR)
        checks["owner_is_deployer"] = owner.lower() == deployer.lower()
        checks["not_paused"] = chain.view_bool(addr, PAUSED_SELECTOR) is False
    except ls.RpcError as exc:
        checks["post_deploy_reads"] = False
        result["post_deploy_read_error"] = str(exc)[:200]
    result["checks"] = checks
    result["verified"] = all(checks.values()) and len(checks) >= 5
    result["state"] = "verified" if result["verified"] else "verification_failed"


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Deploy the pinned ArbExecutorV1 (dry-run by default).")
    p.add_argument("--key-file", type=Path, required=True, help="deployer key FILE (0600, dir 0700)")
    p.add_argument("--out-dir", type=Path, required=True, help="output dir (created 0700); holds deploy_record.json")
    p.add_argument("--send", action="store_true", help="actually broadcast (also needs RH_LIVE_ARMED=1 and the flag below)")
    p.add_argument(at.CLI_FLAG, action="store_true", dest="i_understand")
    p.add_argument("--build-dir", type=Path, default=None, help="default contracts/build")
    p.add_argument("--max-read-calls", type=int, default=at.DEFAULT_MAX_READ_CALLS)
    p.add_argument("--receipt-timeout-s", type=float, default=at.DEFAULT_RECEIPT_TIMEOUT_S)
    p.add_argument("--fee-multiplier", type=float, default=at.DEFAULT_FEE_MULTIPLIER)
    p.add_argument("--kill-file", default=ls.DEFAULT_KILL_FILE, help="fail-closed kill file honoured by --send")
    p.add_argument("--expect-creation-sha256", default=None,
                   help="REQUIRED with --send: the creation bytecode sha256 you mean to deploy (must equal BUILD_INFO.json)")
    p.add_argument("--executor-version", choices=["v1", "v2"], default="v1",
                   help="executor contract version to deploy (default: v1)")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        res = run_deploy(
            key_file=args.key_file, out_dir=args.out_dir, send=args.send, i_understand=args.i_understand,
            build_dir=args.build_dir, max_read_calls=args.max_read_calls, receipt_timeout_s=args.receipt_timeout_s,
            fee_multiplier=args.fee_multiplier, kill_file=args.kill_file,
            expect_creation_sha256=args.expect_creation_sha256,
            executor_version=args.executor_version,
        )
    except at.SendFailed as exc:
        print(f"[deploy_executor] SEND UNCERTAIN: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except at.AdminTxError as exc:
        print(f"[deploy_executor] refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    print(json.dumps(res, indent=2, sort_keys=True, default=str))
    if args.send and not res.get("verified"):
        print("[deploy_executor] NOT VERIFIED -- see deploy_record.json; do not use this contract", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
