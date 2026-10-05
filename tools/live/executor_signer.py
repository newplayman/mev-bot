"""
tools/live/executor_signer.py -- R20-LIVE-SIGN: RESTRICTED signer for ArbExecutorV1.executeArb ONLY.

This module deliberately exports NO generic ``sign(bytes)`` / ``sign_message`` / ``sign_transaction``
interface. The single signing entry point is ``ExecutorSigner.sign_execute_arb(...)``. It builds the ONE
transaction shape micro-live may ever sign and, directly before signing, re-validates the exact dict it is
about to sign (field by field, and the calldata is decoded again from that dict's own ``data``):

    type == 2 (EIP-1559), chainId == 4663, value == 0, no accessList / no extra keys,
    to == the deployed ArbExecutorV1 address pinned at construction (checksummed, never zero),
    data[:4] == executeArb selector 0x5e24f239 and the calldata is in CANONICAL ABI form
        (re-encoding the decoded plan reproduces the calldata byte for byte: no trailing bytes,
        no dirty padding, no non-standard offsets),
    ArbPlan: minProfit > 0, 0 < amountIn <= per-token cap, direction in {1, 2},
        deadline in (now, now + max_deadline_horizon_s], maxBlockNumber in
        (current_block, current_block + max_block_horizon], current_block above the L2-scale sanity bound,
        tokenQuote != tokenBase and BOTH in the token whitelist, legA and legB both parse into a pool that is
        in the pool whitelist (V2/V3: pool address; V4: keccak256(abi.encode(PoolKey)) pool id),
    0 < gas <= max_gas_limit, 0 < maxFeePerGas <= max_fee_per_gas, 0 <= maxPriorityFeePerGas <= maxFeePerGas,
    nonce a non-negative int (not bool). The signer NEVER increments or fetches a nonce: the caller owns it.

Any violation raises SignRefused and nothing is signed.

LIMITS THAT NEED USER APPROVAL (R20-LIVE-SIGN): DEFAULT_MAX_GAS_LIMIT (3,000,000 gas), DEFAULT_MAX_FEE_PER_GAS_WEI
(1 gwei), DEFAULT_MAX_DEADLINE_HORIZON_S (120 s), DEFAULT_MAX_BLOCK_HORIZON (600 L2 blocks), the token / pool
whitelists and the per-token amountIn caps. The defaults are conservative PLACEHOLDERS, not approved values.
ABSOLUTE_MAX_* are ceilings the constructor refuses to exceed even if a caller passes larger numbers.

The private key reaches this module only from a FILE (mode 0600, parent dir 0700, not a symlink, owned by the
current user), is wrapped in ``Redacted`` immediately and is never logged, formatted or pickled.

DEPENDENCY: signing needs ``eth-account==0.13.7`` (same pin as the latency probe; not in requirements-dev.txt).
It is imported lazily, so importing this module never requires it.

tools/shadow/ must never import this module (tools/live/test_executor_signer.py scans for it).
"""
from __future__ import annotations

import math
import os
import re
import stat
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from tools.live.arbplan import (
    EXECUTE_ARB_SELECTOR,
    L2_BLOCK_SANITY_MIN,
    encode_execute_arb,
    ArbPlan,
    PoolGuard,
    POOL_MANAGER,
    encode_execute_arb_guarded,
    _extract_leg_target_info,
)
from tools.live.arbplan_decode import decode_execute_arb_calldata  # R20-LIVE-SIGN: no tools.shadow.pipeline import chain
from tools.live.arbplan_decode import (
    decode_execute_arb_guarded_calldata,
    EXECUTE_ARB_GUARDED_SELECTOR_LITERAL,
)

__all__ = [
    "ExecutorSigner",
    "SignedExecArb",
    "SignRefused",
    "KeyFileError",
    "Redacted",
    "load_key_file",
    "check_key_file_perms",
    "parse_leg_pool_id",
    "CHAIN_ID",
    "DEFAULT_MAX_GAS_LIMIT",
    "DEFAULT_MAX_FEE_PER_GAS_WEI",
    "DEFAULT_MAX_DEADLINE_HORIZON_S",
    "DEFAULT_MAX_BLOCK_HORIZON",
    "ABSOLUTE_MAX_GAS_LIMIT",
    "ABSOLUTE_MAX_FEE_PER_GAS_WEI",
]

CHAIN_ID = 4663
# R20-LIVE-SIGN: literal selector, cross-checked at import against the arbplan encoder's computed one.
EXECUTE_ARB_SELECTOR_LITERAL = "0x5e24f239"
if EXECUTE_ARB_SELECTOR.lower() != EXECUTE_ARB_SELECTOR_LITERAL:  # pragma: no cover - import-time tripwire
    raise RuntimeError("arbplan.EXECUTE_ARB_SELECTOR drifted from 0x5e24f239")

# R20-LIVE-SIGN: conservative PLACEHOLDER limits -- NEED USER APPROVAL before any live use.
DEFAULT_MAX_GAS_LIMIT = 3_000_000
DEFAULT_MAX_FEE_PER_GAS_WEI = 1 * 10**9  # 1 gwei (RH price at last probe ~0.02 gwei)
DEFAULT_MAX_DEADLINE_HORIZON_S = 120
DEFAULT_MAX_BLOCK_HORIZON = 600
# Ceilings the constructor refuses to exceed whatever the caller passes.
ABSOLUTE_MAX_GAS_LIMIT = 10_000_000
ABSOLUTE_MAX_FEE_PER_GAS_WEI = 5 * 10**9
ABSOLUTE_MAX_DEADLINE_HORIZON_S = 600
ABSOLUTE_MAX_BLOCK_HORIZON = 4_000

LEG_KIND_V2 = 2  # contracts/ArbExecutorV1.sol LEG_KIND_V2
V2_FEE_BPS_DENOMINATOR = 10_000
ZERO_ADDRESS = "0x" + "00" * 20

_EXPECTED_TX_KEYS = frozenset(
    {"type", "chainId", "nonce", "to", "value", "gas", "maxFeePerGas", "maxPriorityFeePerGas", "data"}
)
_HEX_KEY = re.compile(rb"(0x)?[0-9a-fA-F]{64}")  # used with fullmatch only
_ADDR = re.compile(r"0x[0-9a-fA-F]{40}")  # used with fullmatch only
_POOL_ID = re.compile(r"0x[0-9a-fA-F]{64}")  # used with fullmatch only
MAX_NONCE = 2**64 - 1  # EIP-2681: nonce < 2**64


class SignRefused(Exception):
    """Raised when a request does not match the one allowed transaction shape. Never carries key material."""


class KeyFileError(Exception):
    """Raised for key-file problems. Messages never contain file contents."""


# ---------------------------------------------------------------------------
# Secret handling
# ---------------------------------------------------------------------------
class Redacted:
    """Holds secret bytes; every string/serialization path is redacted."""

    __slots__ = ("_v",)

    def __init__(self, value: bytes) -> None:
        object.__setattr__(self, "_v", bytes(value))

    def reveal(self) -> bytes:
        return self._v

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Redacted is immutable")

    def __repr__(self) -> str:
        return "Redacted(****)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return "Redacted(****)"

    def __reduce__(self):  # blocks pickle/copy
        raise TypeError("Redacted cannot be serialized")

    def __getstate__(self):
        raise TypeError("Redacted cannot be serialized")

    def __eq__(self, other: object) -> bool:
        return self is other

    def __hash__(self) -> int:
        return id(self)


def check_key_file_perms(path: str) -> list:
    """Return a list of problems (empty == OK): regular non-symlink file, owned by the current user,
    mode exactly 0600, parent directory mode exactly 0700."""
    problems: list = []
    try:
        st = os.lstat(path)
    except OSError:
        return ["key file does not exist or is not accessible"]
    if stat.S_ISLNK(st.st_mode):
        return ["key file is a symlink"]
    if not stat.S_ISREG(st.st_mode):
        problems.append("key file is not a regular file")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        problems.append("key file is not owned by the current user")
    if stat.S_IMODE(st.st_mode) != 0o600:
        problems.append(f"key file mode is {stat.S_IMODE(st.st_mode):04o}, must be 0600")
    try:
        pst = os.stat(os.path.dirname(os.path.abspath(path)))
        if stat.S_IMODE(pst.st_mode) != 0o700:
            problems.append(f"key file parent directory mode is {stat.S_IMODE(pst.st_mode):04o}, must be 0700")
    except OSError:
        problems.append("key file parent directory is not accessible")
    return problems


def load_key_file(path: str) -> Redacted:
    """Read a raw-hex private key from a FILE (the only way a key enters this module). Permission problems
    raise KeyFileError before the file is opened; after opening (O_NOFOLLOW) the descriptor is re-checked
    (regular file, owner, mode) so a swap between check and open is caught.

    Secrecy: the file is read as BYTES, matched with fullmatch, and every failure path clears the local
    variables that held file contents BEFORE the exception is raised (and the exception is raised outside any
    ``except`` block, so it carries no __context__), so a traceback formatted with capture_locals never shows
    key material. Error text never includes file contents."""
    path = os.path.abspath(os.path.expanduser(path))
    problems = check_key_file_perms(path)
    if problems:
        raise KeyFileError("key file rejected: " + "; ".join(problems))
    problem: Optional[str] = None
    key_bytes: Optional[bytes] = None
    content = b""
    fd = -1
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or stat.S_IMODE(st.st_mode) != 0o600
            or (hasattr(os, "getuid") and st.st_uid != os.getuid())
        ):
            problem = "key file rejected after open (type/mode/owner changed)"
        else:
            while len(content) <= 4096:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                content += chunk
            content = content.strip()
            if len(content) <= 66 and _HEX_KEY.fullmatch(content) is not None:
                key_bytes = bytes.fromhex(content.removeprefix(b"0x").decode("ascii"))
            else:
                problem = "key file is not 64 hex characters"
            content = b""
    except OSError:
        content = b""
        problem = "cannot read key file"
    finally:
        content = b""
        if fd != -1:
            os.close(fd)
    if problem is not None or key_bytes is None:
        key_bytes = None
        raise KeyFileError(problem or "cannot read key file")
    return Redacted(key_bytes)


# ---------------------------------------------------------------------------
# Address / leg helpers
# ---------------------------------------------------------------------------
def _eth_utils():
    import eth_utils  # noqa: local import by design

    return eth_utils


def _norm_address(a: Any, what: str, allow_zero: bool = False) -> str:
    if not isinstance(a, str) or not _ADDR.fullmatch(a):
        raise ValueError(f"{what}: not a 20-byte hex address")
    if not allow_zero and int(a, 16) == 0:
        raise ValueError(f"{what}: the zero address is not allowed")
    return a.lower()


def _norm_pool_ids(items: Iterable[str]) -> frozenset:
    out = set()
    for p in items:
        if isinstance(p, str) and (_ADDR.fullmatch(p) or _POOL_ID.fullmatch(p)):
            if int(p, 16) == 0:
                raise ValueError("pool whitelist must not contain the zero address / id")
            out.add(p.lower())
        else:
            raise ValueError("pool whitelist entries must be 0x+40 hex (V2/V3 pool) or 0x+64 hex (V4 pool id)")
    return frozenset(out)


def _word_address(w: bytes, what: str) -> str:
    if w[:12] != b"\x00" * 12:
        raise SignRefused(f"{what}: address word has dirty upper bits")
    return "0x" + w[12:].hex()


def parse_leg_pool_id(leg_hex: str) -> str:
    """Map one ArbPlan leg to its whitelist identifier, mirroring ArbExecutorV1._executeLeg dispatch.
    V2 (96 bytes: uint8 kind=2, address, uint16 fee < 10000) -> pair address; V3 (20 raw bytes, or 32-byte
    left-padded word) -> pool address; V4 (EXACTLY 160 bytes = abi.encode(PoolKey)) -> keccak256 pool id.
    Anything else (including >160-byte V4 legs, which the contract would accept) is refused."""
    if not isinstance(leg_hex, str) or not leg_hex.startswith("0x"):
        raise SignRefused("leg is not 0x hex")
    leg = bytes.fromhex(leg_hex[2:])
    n = len(leg)
    if n == 20:
        return "0x" + leg.hex()
    if n == 32:
        return _word_address(leg, "V3 leg")
    if n == 96:
        kind = int.from_bytes(leg[0:32], "big")
        if kind != LEG_KIND_V2:
            raise SignRefused("V2 leg kind must be 2")
        pair = _word_address(leg[32:64], "V2 leg")
        fee = int.from_bytes(leg[64:96], "big")
        if fee >= V2_FEE_BPS_DENOMINATOR:
            raise SignRefused("V2 leg fee bps out of range")
        return pair
    if n == 160:
        _word_address(leg[0:32], "V4 currency0")
        _word_address(leg[32:64], "V4 currency1")
        _word_address(leg[128:160], "V4 hooks")
        return "0x" + bytes(_eth_utils().keccak(leg)).hex()
    raise SignRefused(f"unsupported leg length {n}")


def _is_int(v: Any) -> bool:
    return type(v) is int  # excludes bool and subclasses


@dataclass(frozen=True)
class SignedExecArb:
    raw: bytes
    tx_hash: str
    nonce: int
    to: str
    gas_limit: int
    max_fee_per_gas: int
    max_priority_fee_per_gas: int
    plan: Dict[str, Any]

    def __repr__(self) -> str:  # raw tx bytes are not secret, but keep logs short
        return f"SignedExecArb(tx_hash={self.tx_hash}, nonce={self.nonce})"


class ExecutorSigner:
    """Signs only executeArb calls to the pinned executor. Holds the key privately; repr is redacted."""

    __slots__ = (
        "_acct",
        "_address",
        "_executor",
        "_tokens",
        "_pools",
        "_max_amount_in",
        "_max_gas",
        "_max_fee",
        "_deadline_horizon",
        "_block_horizon",
        "_clock",
        "_executor_version",
    )

    def __init__(
        self,
        key: Redacted,
        *,
        executor_address: str,
        allowed_tokens: Iterable[str],
        allowed_pools: Iterable[str],
        max_amount_in_by_token: Mapping[str, int],
        max_gas_limit: int = DEFAULT_MAX_GAS_LIMIT,
        max_fee_per_gas: int = DEFAULT_MAX_FEE_PER_GAS_WEI,
        max_deadline_horizon_s: int = DEFAULT_MAX_DEADLINE_HORIZON_S,
        max_block_horizon: int = DEFAULT_MAX_BLOCK_HORIZON,
        clock: Callable[[], float] = time.time,
        executor_version: str = "v1",
    ) -> None:
        if executor_version not in ("v1", "v2"):
            raise ValueError(f"executor_version must be 'v1' or 'v2', got {executor_version!r}")
        if not isinstance(key, Redacted):

            raise TypeError("key must be a Redacted (load it with load_key_file)")
        eu = _eth_utils()
        if not isinstance(executor_address, str) or not eu.is_checksum_address(executor_address):
            raise ValueError("executor_address must be a checksummed address")
        if executor_address.lower() == ZERO_ADDRESS:
            raise ValueError("executor_address must not be the zero address")
        tokens = frozenset(_norm_address(t, "allowed_tokens") for t in allowed_tokens)
        pools = _norm_pool_ids(allowed_pools)
        if not tokens or not pools:
            raise ValueError("token and pool whitelists must be non-empty (fail closed)")
        raw_caps = dict(max_amount_in_by_token)
        caps = {_norm_address(k, "max_amount_in_by_token"): v for k, v in raw_caps.items()}
        if len(caps) != len(raw_caps):
            raise ValueError("max_amount_in_by_token has duplicate keys (case variants of the same address)")
        if not caps or any((not _is_int(v)) or v <= 0 for v in caps.values()):
            raise ValueError("max_amount_in_by_token must map tokens to positive ints (fail closed)")
        if not _is_int(max_gas_limit) or not (0 < max_gas_limit <= ABSOLUTE_MAX_GAS_LIMIT):
            raise ValueError("max_gas_limit out of bounds")
        if not _is_int(max_fee_per_gas) or not (0 < max_fee_per_gas <= ABSOLUTE_MAX_FEE_PER_GAS_WEI):
            raise ValueError("max_fee_per_gas out of bounds")
        if not _is_int(max_deadline_horizon_s) or not (0 < max_deadline_horizon_s <= ABSOLUTE_MAX_DEADLINE_HORIZON_S):
            raise ValueError("max_deadline_horizon_s out of bounds")
        if not _is_int(max_block_horizon) or not (0 < max_block_horizon <= ABSOLUTE_MAX_BLOCK_HORIZON):
            raise ValueError("max_block_horizon out of bounds")
        try:
            import eth_account  # noqa: local import by design (pip install eth-account==0.13.7)
        except ImportError as ex:  # pragma: no cover
            raise RuntimeError("eth-account is required for signing: pip install eth-account==0.13.7") from ex
        from eth_keys.constants import SECPK1_N  # curve order (eth-keys ships with eth-account)

        acct = None
        if 1 <= int.from_bytes(key.reveal(), "big") < SECPK1_N:  # eth-account accepts the zero key
            try:
                acct = eth_account.Account.from_key(key.reveal())
            except BaseException:  # noqa: BLE001 -- never leak details; raised below, outside the except block
                acct = None
        if acct is None:
            raise KeyFileError("invalid private key")  # no __context__: traceback locals of eth-account never attach
        object.__setattr__(self, "_acct", acct)
        object.__setattr__(self, "_address", acct.address)
        object.__setattr__(self, "_executor", executor_address)
        object.__setattr__(self, "_tokens", tokens)
        object.__setattr__(self, "_pools", pools)
        object.__setattr__(self, "_max_amount_in", caps)
        object.__setattr__(self, "_max_gas", max_gas_limit)
        object.__setattr__(self, "_max_fee", max_fee_per_gas)
        object.__setattr__(self, "_deadline_horizon", max_deadline_horizon_s)
        object.__setattr__(self, "_block_horizon", max_block_horizon)
        object.__setattr__(self, "_clock", clock)
        object.__setattr__(self, "_executor_version", executor_version)

    @classmethod
    def from_key_file(cls, path: str, **kwargs: Any) -> "ExecutorSigner":
        return cls(load_key_file(path), **kwargs)

    @property
    def address(self) -> str:
        return self._address

    @property
    def executor_address(self) -> str:
        return self._executor

    @property
    def max_gas_limit(self) -> int:

        return self._max_gas

    @property
    def max_fee_per_gas(self) -> int:
        return self._max_fee

    # ---- validation (every check is a separate statement so each guard can be mutation-tested) ----
    def _validate_plan_calldata(
        self, data: Any, now: float, current_block: int, min_profit_floor: Optional[int] = None,
        sim_calldata: Optional[str] = None,
    ) -> Dict[str, Any]:
        if type(data) is not str or not data.startswith("0x"):
            raise SignRefused("data must be a 0x hex string")
        is_guarded = False
        if self._executor_version == "v1":
            if len(data) < 10 or data[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:
                raise SignRefused("calldata selector must be executeArb (0x5e24f239)")
            try:
                d = decode_execute_arb_calldata(data)
            except ValueError:
                raise SignRefused("calldata does not decode as an executeArb ArbPlan") from None
            if d["selector"].lower() != EXECUTE_ARB_SELECTOR_LITERAL:
                raise SignRefused("decoded selector mismatch")
            # canonical-form check: re-encoding the decoded plan must reproduce the calldata exactly
            try:
                canon = encode_execute_arb(
                    bytes.fromhex(d["legA"][2:]),
                    bytes.fromhex(d["legB"][2:]),
                    d["tokenQuote"],
                    d["tokenBase"],
                    d["direction"],
                    d["amountIn"],
                    d["minProfit"],
                    d["deadline"],
                    d["maxBlockNumber"],
                )
            except Exception:  # noqa: BLE001
                raise SignRefused("calldata cannot be re-encoded") from None
            if canon.lower() != data.lower():
                raise SignRefused("calldata is not in canonical ABI form")
        else:
            sel = data[:10].lower() if len(data) >= 10 else ""
            if sel not in (EXECUTE_ARB_SELECTOR_LITERAL, EXECUTE_ARB_GUARDED_SELECTOR_LITERAL):
                raise SignRefused("calldata selector must be executeArb or executeArbGuarded")
            is_guarded = sel == EXECUTE_ARB_GUARDED_SELECTOR_LITERAL
            if sel == EXECUTE_ARB_SELECTOR_LITERAL:
                try:
                    d = decode_execute_arb_calldata(data)
                except ValueError:
                    raise SignRefused("calldata does not decode as an executeArb ArbPlan") from None
                if d["selector"].lower() != EXECUTE_ARB_SELECTOR_LITERAL:
                    raise SignRefused("decoded selector mismatch")
                try:
                    canon_arb = encode_execute_arb(
                        bytes.fromhex(d["legA"][2:]),
                        bytes.fromhex(d["legB"][2:]),
                        d["tokenQuote"],
                        d["tokenBase"],
                        d["direction"],
                        d["amountIn"],
                        d["minProfit"],
                        d["deadline"],
                        d["maxBlockNumber"],
                    )
                except Exception:
                    raise SignRefused("calldata cannot be re-encoded") from None
                if canon_arb.lower() != data.lower():
                    raise SignRefused("calldata is not in canonical ABI form")

            else:
                try:
                    d = decode_execute_arb_guarded_calldata(data)
                except ValueError:
                    raise SignRefused("calldata does not decode as an executeArbGuarded plan") from None

                if sim_calldata is None:
                    raise SignRefused("sim_calldata is required for guarded calldata in v2")
                if type(sim_calldata) is not str or not sim_calldata.startswith("0x"):
                    raise SignRefused("sim_calldata must be a 0x hex string")
                if len(sim_calldata) < 10 or sim_calldata[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:
                    raise SignRefused("sim_calldata selector must be executeArb (0x5e24f239)")
                try:
                    d_sim = decode_execute_arb_calldata(sim_calldata)
                except ValueError:
                    raise SignRefused("sim_calldata does not decode as an executeArb ArbPlan") from None
                try:
                    canon_sim = encode_execute_arb(
                        bytes.fromhex(d_sim["legA"][2:]),
                        bytes.fromhex(d_sim["legB"][2:]),
                        d_sim["tokenQuote"],
                        d_sim["tokenBase"],
                        d_sim["direction"],
                        d_sim["amountIn"],
                        d_sim["minProfit"],
                        d_sim["deadline"],
                        d_sim["maxBlockNumber"],
                    )
                except Exception:
                    raise SignRefused("sim_calldata cannot be re-encoded") from None
                if canon_sim.lower() != sim_calldata.lower():
                    raise SignRefused("sim_calldata is not in canonical ABI form")
                fields = ("legA", "legB", "tokenQuote", "tokenBase", "direction", "amountIn", "minProfit", "deadline", "maxBlockNumber")
                for f in fields:
                    val_guarded = d[f]
                    val_sim = d_sim[f]
                    if isinstance(val_guarded, str):
                        if val_guarded.lower() != str(val_sim).lower():
                            raise SignRefused(f"plan in guarded calldata does not match simulation plan: {f}")
                    else:
                        if val_guarded != val_sim:
                            raise SignRefused(f"plan in guarded calldata does not match simulation plan: {f}")

                guards = d["guards"]
                if not (1 <= len(guards) <= 4):
                    raise SignRefused("guards count must be between 1 and 4")

                leg_a_bytes = bytes.fromhex(d["legA"][2:])
                leg_b_bytes = bytes.fromhex(d["legB"][2:])
                leg_info_a = _extract_leg_target_info(leg_a_bytes)
                leg_info_b = _extract_leg_target_info(leg_b_bytes)

                if leg_info_a[0] == "unknown" or leg_info_b[0] == "unknown":
                    raise SignRefused("unknown leg kind in plan")

                v2_pools = {info[1].lower() for info in (leg_info_a, leg_info_b) if info[0] == "v2"}
                v3_pools = {info[1].lower() for info in (leg_info_a, leg_info_b) if info[0] == "v3"}
                v4_pool_ids = {"0x" + info[2].hex().lower() for info in (leg_info_a, leg_info_b) if info[0] == "v4"}

                seen_v2_guards = set()
                seen_v3_guards = set()
                seen_v4_guards = set()

                for g in guards:
                    kind = g["kind"]
                    if kind not in (1, 2, 3):
                        raise SignRefused("guard kind invalid")
                    if g["lo"] > g["hi"]:
                        raise SignRefused("guard lo > hi")
                    which = g["which"]

                    if kind == 1:
                        if which not in (0, 1):
                            raise SignRefused("guard which invalid for kind 1")
                        tgt = g["target"].lower()
                        if tgt not in v2_pools:
                            raise SignRefused("guard kind 1 target must be a V2 pair in the plan")
                        seen_v2_guards.add((tgt, which))

                    elif kind == 2:
                        if which != 0:
                            raise SignRefused("guard which must be 0 for kind 2")
                        tgt = g["target"].lower()
                        if tgt not in v3_pools:
                            raise SignRefused("guard kind 2 target must be a V3 pool in the plan")
                        seen_v3_guards.add(tgt)

                    elif kind == 3:
                        if which != 0:
                            raise SignRefused("guard which must be 0 for kind 3")
                        if g["target"].lower() != POOL_MANAGER.lower():
                            raise SignRefused("guard kind 3 target must be PoolManager")
                        pid = g["poolId"].lower()
                        if pid not in v4_pool_ids:
                            raise SignRefused("guard kind 3 poolId not in plan")
                        seen_v4_guards.add(pid)

                for leg_info in (leg_info_a, leg_info_b):
                    k = leg_info[0]
                    if k == "v2":
                        pair = leg_info[1].lower()
                        if (pair, 0) not in seen_v2_guards or (pair, 1) not in seen_v2_guards:
                            raise SignRefused(f"V2 pool {pair} requires both reserve0 and reserve1 guards")
                    elif k == "v3":
                        pool = leg_info[1].lower()
                        if pool not in seen_v3_guards:
                            raise SignRefused(f"V3 pool {pool} requires a sqrtPrice guard")
                    elif k == "v4":
                        pid = "0x" + leg_info[2].hex().lower()
                        if pid not in seen_v4_guards:
                            raise SignRefused(f"V4 pool {pid} requires a sqrtPrice guard")

                try:
                    guards_objs = [
                        PoolGuard(
                            kind=g["kind"],
                            target=g["target"],
                            pool_id=g["poolId"],
                            lo=g["lo"],
                            hi=g["hi"],
                            which=g["which"],
                        )
                        for g in guards
                    ]
                    plan_obj = ArbPlan(
                        leg_a=bytes.fromhex(d["legA"][2:]),
                        leg_b=bytes.fromhex(d["legB"][2:]),
                        token_quote=d["tokenQuote"],
                        token_base=d["tokenBase"],
                        direction=d["direction"],
                        amount_in=d["amountIn"],
                        min_profit=d["minProfit"],
                        deadline=d["deadline"],
                        max_block_number=d["maxBlockNumber"],
                    )
                    canon_guarded = encode_execute_arb_guarded(plan_obj, guards_objs)
                except Exception:
                    raise SignRefused("guarded calldata cannot be re-encoded") from None
                if canon_guarded.lower() != data.lower():
                    raise SignRefused("guarded calldata is not in canonical ABI form")

        if sim_calldata is not None and not is_guarded:
            if type(sim_calldata) is not str or not sim_calldata.startswith("0x"):
                raise SignRefused("sim_calldata must be a 0x hex string")
            if len(sim_calldata) < 10 or sim_calldata[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:
                raise SignRefused("sim_calldata selector must be executeArb (0x5e24f239)")
            try:
                d_sim = decode_execute_arb_calldata(sim_calldata)
            except ValueError:
                raise SignRefused("sim_calldata does not decode as an executeArb ArbPlan") from None
            try:
                canon_sim = encode_execute_arb(
                    bytes.fromhex(d_sim["legA"][2:]),
                    bytes.fromhex(d_sim["legB"][2:]),
                    d_sim["tokenQuote"],
                    d_sim["tokenBase"],
                    d_sim["direction"],
                    d_sim["amountIn"],
                    d_sim["minProfit"],
                    d_sim["deadline"],
                    d_sim["maxBlockNumber"],
                )
            except Exception:
                raise SignRefused("sim_calldata cannot be re-encoded") from None
            if canon_sim.lower() != sim_calldata.lower():
                raise SignRefused("sim_calldata is not in canonical ABI form")
            fields = ("legA", "legB", "tokenQuote", "tokenBase", "direction", "amountIn", "minProfit", "deadline", "maxBlockNumber")
            for f in fields:
                val_guarded = d[f]
                val_sim = d_sim[f]
                if isinstance(val_guarded, str):
                    if val_guarded.lower() != str(val_sim).lower():
                        raise SignRefused(f"plan in guarded calldata does not match simulation plan: {f}")
                else:
                    if val_guarded != val_sim:
                        raise SignRefused(f"plan in guarded calldata does not match simulation plan: {f}")

        if d["minProfit"] <= 0:
            raise SignRefused("minProfit must be > 0")
        if min_profit_floor is not None and not (d["minProfit"] >= min_profit_floor):
            raise SignRefused("minProfit is below the caller's gas-cost floor")
        # R20-LIVE-RUN: ArbExecutorV1 runs legA-then-legB iff direction == 1 and legB-then-legA for ANY other
        # value; the plan builders (build_arb_plan / build_live_plan) emit exactly 1 or 2 (268/978 S4r orders
        # are 2). Only the values the builders produce are signed: 0 and everything >= 3 are refused.
        if d["direction"] not in (1, 2):
            raise SignRefused("direction must be 1 or 2")
        if not _is_int(current_block) or current_block <= L2_BLOCK_SANITY_MIN:
            raise SignRefused("current_block must be an L2-scale block number")
        if not (d["deadline"] > now):
            raise SignRefused("deadline is not in the future")
        if not (d["deadline"] <= now + self._deadline_horizon):
            raise SignRefused("deadline is too far in the future")
        if not (d["maxBlockNumber"] > current_block):
            raise SignRefused("maxBlockNumber is not after the current block")
        if not (d["maxBlockNumber"] <= current_block + self._block_horizon):
            raise SignRefused("maxBlockNumber is too far ahead")
        tq, tb = d["tokenQuote"].lower(), d["tokenBase"].lower()
        if tq == tb:
            raise SignRefused("tokenQuote and tokenBase must differ")
        if tq not in self._tokens:
            raise SignRefused("tokenQuote is not whitelisted")
        if tb not in self._tokens:
            raise SignRefused("tokenBase is not whitelisted")
        cap = self._max_amount_in.get(tq)
        if cap is None:
            raise SignRefused("no amountIn cap configured for tokenQuote")
        if not (0 < d["amountIn"] <= cap):
            raise SignRefused("amountIn out of bounds")
        if parse_leg_pool_id(d["legA"]) not in self._pools:
            raise SignRefused("legA pool is not whitelisted")
        if parse_leg_pool_id(d["legB"]) not in self._pools:
            raise SignRefused("legB pool is not whitelisted")
        return d

    def _assert_tx(
        self, tx: Dict[str, Any], now: float, current_block: int, min_profit_floor: Optional[int] = None,
        sim_calldata: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Hard gate, called directly before signing, on the exact dict that will be signed."""
        if not isinstance(tx, dict) or set(tx) != _EXPECTED_TX_KEYS:
            raise SignRefused("tx has unexpected fields (accessList and extra keys are not allowed)")
        if not isinstance(tx["to"], str) or tx["to"].lower() != self._executor.lower():
            raise SignRefused("to must be the pinned ArbExecutorV1 address")
        if not _is_int(tx["value"]) or tx["value"] != 0:
            raise SignRefused("value must be 0")
        if not _is_int(tx["chainId"]) or tx["chainId"] != CHAIN_ID:
            raise SignRefused("chainId must be 4663")
        if not _is_int(tx["type"]) or tx["type"] != 2:
            raise SignRefused("type must be 2 (EIP-1559)")
        if not _is_int(tx["gas"]) or not (0 < tx["gas"] <= self._max_gas):
            raise SignRefused("gas out of bounds")
        mf, mp = tx["maxFeePerGas"], tx["maxPriorityFeePerGas"]
        if not _is_int(mf) or not (0 < mf <= self._max_fee):
            raise SignRefused("maxFeePerGas out of bounds")
        if not _is_int(mp) or not (0 <= mp <= mf):
            raise SignRefused("maxPriorityFeePerGas out of bounds")
        if not _is_int(tx["nonce"]) or not (0 <= tx["nonce"] <= MAX_NONCE):
            raise SignRefused("nonce must be an int in [0, 2**64)")
        return self._validate_plan_calldata(tx["data"], now, current_block, min_profit_floor, sim_calldata=sim_calldata)

    def sign_execute_arb(
        self,
        calldata_hex: str,
        *,
        nonce: int,
        gas_limit: int,
        max_fee_per_gas: int,
        max_priority_fee_per_gas: int,
        current_block: int,
        now: Optional[float] = None,
        min_profit_floor: Optional[int] = None,
        sim_calldata: Optional[str] = None,
    ) -> SignedExecArb:
        """Sign ONE executeArb transaction to the pinned executor. ``current_block`` is the caller's fresh L2
        head (eth_blockNumber); ``now`` defaults to the injected clock. ``min_profit_floor`` (optional, raw units
        of tokenQuote, computed by the caller from the gas cost of THIS transaction) refuses plans whose
        minProfit is below it. Raises SignRefused on any violation."""
        if min_profit_floor is not None and (not _is_int(min_profit_floor) or min_profit_floor <= 0):
            raise SignRefused("min_profit_floor must be a positive int")
        tx = {
            "type": 2,
            "chainId": CHAIN_ID,
            "nonce": nonce,
            "to": self._executor,
            "value": 0,
            "gas": gas_limit,
            "maxFeePerGas": max_fee_per_gas,
            "maxPriorityFeePerGas": max_priority_fee_per_gas,
            "data": calldata_hex,
        }
        t = self._clock() if now is None else now
        if type(t) not in (int, float) or not math.isfinite(t) or t <= 0:
            raise SignRefused("now must be a finite positive number")
        plan = self._assert_tx(tx, t, current_block, min_profit_floor, sim_calldata=sim_calldata)  # hard gate, directly before signing
        # R20-LIVE-SIGN: eth-account frames hold the private key in their locals. Any failure inside the signing
        # call is converted to a bare SignRefused raised OUTSIDE the except block (no __context__/__traceback__
        # chain to the eth-account frames), so capture_locals tracebacks can never show key material.
        failure: Optional[BaseException] = None
        signed = None
        try:
            signed = self._acct.sign_transaction(dict(tx))
            raw = bytes(getattr(signed, "raw_transaction", None) or signed.rawTransaction)
            tx_hash = "0x" + bytes(signed.hash).hex()
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as ex:  # noqa: BLE001
            failure = ex
        if failure is not None:
            failure = None
            signed = None
            raise SignRefused("signing failed") from None
        return SignedExecArb(
            raw=raw,
            tx_hash=tx_hash,
            nonce=nonce,
            to=self._executor,
            gas_limit=gas_limit,
            max_fee_per_gas=max_fee_per_gas,
            max_priority_fee_per_gas=max_priority_fee_per_gas,
            plan=plan,
        )

    def __repr__(self) -> str:
        return "ExecutorSigner(****)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("ExecutorSigner cannot be serialized")

    def __setattr__(self, name: str, value: Any) -> None:  # pinned settings are immutable after construction
        raise AttributeError("ExecutorSigner is immutable")
