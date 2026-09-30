"""
tools/live/probe_signer.py -- RESTRICTED signer for tools/live/latency_probe.py ONLY.

This module deliberately exports NO generic ``sign(tx_dict)``. The only signing entry
point is ``ProbeSigner.sign_self_transfer(nonce, max_fee_per_gas, max_priority_fee_per_gas,
gas_limit)``, which builds the ONE transaction shape the latency probe may ever send
(a 0-ETH self-transfer on chain 4663, EIP-1559, empty data, no access list) and, immediately
before signing, hard-asserts every field of the dict it is about to sign:

    to == own address, value == 0, data in ("", "0x", b""), chainId == 4663, type == 2,
    no accessList (and no unknown keys), 0 < gas <= HARD_MAX_GAS,
    0 < maxFeePerGas <= HARD_MAX_FEE, 0 <= maxPriorityFeePerGas <= maxFeePerGas,
    nonce a non-negative int (not bool).

Any violation raises SignRefused and nothing is signed. The key arrives wrapped (any object
with ``reveal() -> bytes``, in practice latency_probe.Redacted) and is never logged,
formatted or pickled; repr is redacted.

DEPENDENCY: signing needs the ``eth-account`` package, which is NOT in requirements-dev.txt.
On the Ohio host install it explicitly (pinned to the version this was tested with):
    pip install eth-account==0.13.7
It is imported lazily, so importing this module never requires it.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

__all__ = ["ProbeSigner", "SignRefused", "HARD_MAX_GAS", "HARD_MAX_FEE", "CHAIN_ID"]

CHAIN_ID = 4663
HARD_MAX_GAS = 100_000
HARD_MAX_FEE = 2 * 10**9  # 2 gwei, wei units; matches latency_probe.HARD_MAX_FEE_GWEI

_EXPECTED_KEYS = frozenset(
    {"type", "chainId", "nonce", "to", "value", "gas", "maxFeePerGas", "maxPriorityFeePerGas", "data"}
)


class SignRefused(Exception):
    """Raised when a transaction does not match the allowed self-transfer shape."""


def _is_int(v: Any) -> bool:
    return type(v) is int  # excludes bool and subclasses


def _assert_self_transfer(tx: Dict[str, Any], address: str) -> None:
    if not isinstance(tx, dict) or set(tx) != _EXPECTED_KEYS:
        raise SignRefused("tx has unexpected fields (accessList and extra keys are not allowed)")
    if not isinstance(tx["to"], str) or tx["to"].lower() != address.lower():
        raise SignRefused("to must be the signer's own address")
    if not _is_int(tx["value"]) or tx["value"] != 0:
        raise SignRefused("value must be 0")
    data = tx["data"]
    if not (type(data) in (str, bytes) and data in ("", "0x", b"")):
        raise SignRefused("data must be empty")
    if not _is_int(tx["chainId"]) or tx["chainId"] != CHAIN_ID:
        raise SignRefused("chainId must be 4663")
    if not _is_int(tx["type"]) or tx["type"] != 2:
        raise SignRefused("type must be 2 (EIP-1559)")
    if not _is_int(tx["gas"]) or not (0 < tx["gas"] <= HARD_MAX_GAS):
        raise SignRefused("gas out of bounds")
    mf, mp = tx["maxFeePerGas"], tx["maxPriorityFeePerGas"]
    if not _is_int(mf) or not (0 < mf <= HARD_MAX_FEE):
        raise SignRefused("maxFeePerGas out of bounds")
    if not _is_int(mp) or not (0 <= mp <= mf):
        raise SignRefused("maxPriorityFeePerGas out of bounds")
    if not _is_int(tx["nonce"]) or tx["nonce"] < 0:
        raise SignRefused("nonce must be a non-negative int")


class ProbeSigner:
    """Signs only 0-ETH self-transfers. Holds the key privately; repr is redacted."""

    __slots__ = ("_acct", "_address")

    def __init__(self, key: Any) -> None:
        try:
            import eth_account  # noqa: local import by design (pip install eth-account==0.13.7)
        except ImportError as ex:  # pragma: no cover
            raise RuntimeError("eth-account is required for signing: pip install eth-account==0.13.7") from ex
        acct = eth_account.Account.from_key(key.reveal())
        object.__setattr__(self, "_acct", acct)
        object.__setattr__(self, "_address", acct.address)

    @property
    def address(self) -> str:
        return self._address

    def _build(self, nonce: int, max_fee_per_gas: int, max_priority_fee_per_gas: int, gas_limit: int) -> Dict[str, Any]:
        return {
            "type": 2,
            "chainId": CHAIN_ID,
            "nonce": nonce,
            "to": self._address,
            "value": 0,
            "gas": gas_limit,
            "maxFeePerGas": max_fee_per_gas,
            "maxPriorityFeePerGas": max_priority_fee_per_gas,
            "data": "0x",
        }

    def sign_self_transfer(
        self, nonce: int, max_fee_per_gas: int, max_priority_fee_per_gas: int, gas_limit: int
    ) -> Tuple[bytes, str]:
        tx = self._build(nonce, max_fee_per_gas, max_priority_fee_per_gas, gas_limit)
        _assert_self_transfer(tx, self._address)  # hard gate, directly before signing
        signed = self._acct.sign_transaction(tx)
        raw = bytes(getattr(signed, "raw_transaction", None) or signed.rawTransaction)
        return raw, "0x" + bytes(signed.hash).hex()

    def __repr__(self) -> str:
        return "ProbeSigner(****)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("ProbeSigner cannot be serialized")
