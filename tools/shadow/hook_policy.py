"""
Uniswap V4 Hook Policy and Allowlist (R20)
Reference: RH_HOOKS_V4_PLAN_20261003_CN.md §2.1, §2.7, §3全部, §3.4 C3

Enforces fail-closed validation for allowlisted hooked V4 pools.
- Loads config/v4_hook_allowlist.toml
- Validates permissions bits according to v4-core Hooks.sol:
    bit 7: BEFORE_SWAP
    bit 6: AFTER_SWAP
    bit 3: BEFORE_SWAP_RETURNS_DELTA (BSRD)
    bit 2: AFTER_SWAP_RETURNS_DELTA (ASRD)
- Never trusts dynamic fee pools (key.fee == 0x800000).
- Excludes pools listed in deny_pools.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping, Optional, Union

ZERO_ADDRESS = "0x" + "0" * 40
DYNAMIC_FEE_FLAG = 0x800000

# Hook permission bits
BIT_AFTER_SWAP_RETURNS_DELTA = 2
BIT_BEFORE_SWAP_RETURNS_DELTA = 3
BIT_AFTER_SWAP = 6
BIT_BEFORE_SWAP = 7


class HookPolicyError(ValueError):
    """Raised when a hook allowlist configuration fails fail-closed validation."""


@dataclass(frozen=True)
class HookEntry:
    address: str  # Lowercase 0x + 40 hex chars
    tier: str  # "T1" or "T2"
    extra_gas: int  # 0 <= extra_gas <= 1_000_000
    gate: bool  # True if eth_call final gate is required
    evidence: str = ""


@dataclass(frozen=True)
class HookPolicy:
    hooks: Mapping[str, HookEntry] = field(default_factory=dict)
    deny_pools: FrozenSet[str] = field(default_factory=frozenset)
    sha256: str = ""

    def trusts(self, meta: Dict[str, Any]) -> bool:
        """
        Returns True iff:
          - meta is for a V4 pool (is_v4 or protocol == 'uniswap_v4')
          - registry hooks field is non-zero
          - hook address is present in allowlist (case-insensitive)
          - pool fee is not dynamic (fee != 0x800000)
          - pool ID is not in deny_pools (case-insensitive)
        """
        is_v4 = bool(meta.get("is_v4") or meta.get("protocol") == "uniswap_v4")
        if not is_v4:
            return False

        key_obj = meta.get("key") if isinstance(meta.get("key"), dict) else {}
        hooks = meta.get("hooks") or key_obj.get("hooks")
        if not isinstance(hooks, str) or not hooks.strip():
            return False
        hooks_lower = hooks.strip().lower()
        try:
            val = int(hooks_lower, 16)
        except ValueError:
            return False
        if val == 0:
            return False

        # Hook address comparison is case-insensitive
        if hooks_lower not in self.hooks:
            return False

        # Dynamic fee pools are never allowed
        fee = meta.get("fee") if meta.get("fee") is not None else key_obj.get("fee")
        if fee is not None:
            try:
                fee_int = int(fee, 16) if isinstance(fee, str) and fee.startswith("0x") else int(fee)
                if fee_int == DYNAMIC_FEE_FLAG:
                    return False
            except ValueError:
                pass

        # Deny pools check (pool or id or key)
        pool_id = meta.get("pool") or meta.get("id") or meta.get("pool_id")
        if pool_id and str(pool_id).strip().lower() in self.deny_pools:
            return False

        return True

    def get_entry(self, hook_address: str) -> Optional[HookEntry]:
        if not hook_address:
            return None
        return self.hooks.get(hook_address.strip().lower())

    def tier_for(self, meta: Dict[str, Any]) -> Optional[str]:
        if not self.trusts(meta):
            return None
        key_obj = meta.get("key") if isinstance(meta.get("key"), dict) else {}
        hooks = meta.get("hooks") or key_obj.get("hooks") or ""
        entry = self.get_entry(str(hooks))
        return entry.tier if entry else None


EMPTY = HookPolicy(hooks={}, deny_pools=frozenset(), sha256="")


def _validate_hex_address(addr_str: str) -> str:
    s = addr_str.strip()
    if not (s.startswith("0x") or s.startswith("0X")) or len(s) != 42:
        raise HookPolicyError(f"hook address must be 0x-prefixed 40-hex characters, got {addr_str!r}")
    try:
        int(s[2:], 16)
    except ValueError:
        raise HookPolicyError(f"hook address contains non-hex characters: {addr_str!r}")
    return s.lower()


def _validate_pool_id(pool_str: str) -> str:
    s = pool_str.strip()
    if not (s.startswith("0x") or s.startswith("0X")) or len(s) != 66:
        raise HookPolicyError(f"pool id must be 0x-prefixed 64-hex characters, got {pool_str!r}")
    try:
        int(s[2:], 16)
    except ValueError:
        raise HookPolicyError(f"pool id contains non-hex characters: {pool_str!r}")
    return s.lower()


def load_hook_policy(path: Union[str, Path]) -> HookPolicy:
    """
    Loads and strictly validates a HookPolicy from a TOML file.
    Fail-closed validation (C3):
      - Bit 3 (BEFORE_SWAP_RETURNS_DELTA) and Bit 2 (AFTER_SWAP_RETURNS_DELTA) must be 0.
      - T1 entries require Bit 7 (BEFORE_SWAP) and Bit 6 (AFTER_SWAP) to both be 0.
      - T2 entries allow Bit 7 / Bit 6.
      - extra_gas must be in [0, 1_000_000].
      - No duplicate addresses, unknown fields, or entries > 8.
    """
    p = Path(path)
    if not p.is_file():
        raise HookPolicyError(f"hook allowlist file not found: {path}")

    raw_bytes = p.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    try:
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise HookPolicyError(f"failed to parse TOML from {path}: {exc}") from exc

    # Top-level unknown keys check
    allowed_top_keys = {"deny_pools", "hooks"}
    unknown_top = set(data.keys()) - allowed_top_keys
    if unknown_top:
        raise HookPolicyError(f"unknown top-level fields in {path}: {sorted(unknown_top)}")

    # Parse deny_pools
    raw_deny = data.get("deny_pools", [])
    if not isinstance(raw_deny, (list, tuple)):
        raise HookPolicyError(f"deny_pools must be a list in {path}")
    deny_pools_set = set()
    for item in raw_deny:
        if not isinstance(item, str):
            raise HookPolicyError(f"deny_pools item must be string, got {item!r}")
        deny_pools_set.add(_validate_pool_id(item))

    # Parse hooks
    raw_hooks = data.get("hooks", {})
    if not isinstance(raw_hooks, dict):
        raise HookPolicyError(f"hooks must be a table in {path}")

    if len(raw_hooks) > 8:
        raise HookPolicyError(f"hooks allowlist contains {len(raw_hooks)} entries, exceeds maximum limit of 8")

    hook_entries: Dict[str, HookEntry] = {}
    allowed_entry_keys = {"tier", "extra_gas", "gate", "evidence"}

    for raw_addr, entry_data in raw_hooks.items():
        if not isinstance(entry_data, dict):
            raise HookPolicyError(f"hook entry for {raw_addr} must be a table")

        addr = _validate_hex_address(raw_addr)
        if addr in hook_entries:
            raise HookPolicyError(f"duplicate hook address {addr} in {path}")

        # Check unknown fields in entry
        unknown_fields = set(entry_data.keys()) - allowed_entry_keys
        if unknown_fields:
            raise HookPolicyError(f"unknown fields in hook entry {raw_addr}: {sorted(unknown_fields)}")

        tier = entry_data.get("tier")
        if tier not in ("T1", "T2"):
            raise HookPolicyError(f"invalid tier {tier!r} for hook {raw_addr}, must be 'T1' or 'T2'")

        extra_gas = entry_data.get("extra_gas")
        if isinstance(extra_gas, bool) or not isinstance(extra_gas, int):
            raise HookPolicyError(f"extra_gas must be integer for hook {raw_addr}, got {extra_gas!r}")
        if not (0 <= extra_gas <= 1_000_000):
            raise HookPolicyError(f"extra_gas {extra_gas} out of bounds [0, 1000000] for hook {raw_addr}")

        gate = entry_data.get("gate")
        if not isinstance(gate, bool):
            raise HookPolicyError(f"gate must be boolean for hook {raw_addr}, got {gate!r}")

        evidence = str(entry_data.get("evidence", ""))

        # Permissions bits validation (v4-core Hooks.sol flags: lower 14 bits of address)
        flags = int(addr, 16) & 0x3FFF

        # bit 3: BEFORE_SWAP_RETURNS_DELTA, bit 2: AFTER_SWAP_RETURNS_DELTA
        has_bsrd = bool((flags >> BIT_BEFORE_SWAP_RETURNS_DELTA) & 1)
        has_asrd = bool((flags >> BIT_AFTER_SWAP_RETURNS_DELTA) & 1)
        if has_bsrd or has_asrd:
            raise HookPolicyError(
                f"hook {raw_addr} has delta return permissions (BSRD={has_bsrd}, ASRD={has_asrd}); rewrites swap amounts"
            )

        # Tier T1 requires BEFORE_SWAP (bit 7) and AFTER_SWAP (bit 6) to both be 0
        if tier == "T1":
            has_bs = bool((flags >> BIT_BEFORE_SWAP) & 1)
            has_as = bool((flags >> BIT_AFTER_SWAP) & 1)
            if has_bs or has_as:
                raise HookPolicyError(
                    f"T1 hook {raw_addr} has swap hooks enabled (BEFORE_SWAP={has_bs}, AFTER_SWAP={has_as}); "
                    "T1 requires both to be 0"
                )

        hook_entries[addr] = HookEntry(
            address=addr,
            tier=tier,
            extra_gas=extra_gas,
            gate=gate,
            evidence=evidence,
        )

    return HookPolicy(
        hooks=hook_entries,
        deny_pools=frozenset(deny_pools_set),
        sha256=file_sha256,
    )
