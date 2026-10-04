"""
Uniswap V4 Hook Models (R20)
Reference: MODELING_FEASIBILITY_CN.md §2.2, §2.4, §4

Implements closed-form, deterministic mathematical models for verified Class-D hooks:
  - 0x64e9ae10...:
      Dynamic fee flag (0x800000), BSRD input-side cut: floor(A * b / 1e4).
      Pool LP fee override F (pips) and b (bps) from view 0x07ef2190(bytes32 poolId) -> (F, b, enabled).
      F updates dynamically on PoolManager Swap event's fee field.
      enabled == False or read failure -> pool untrusted (fail-closed).
  - 0xe5e70264...:
      ASRD-only, output token cut: floor(out * creatorBps / 1e4) + floor(out * hookFeeBps / 1e4).
      creatorBps from ad091230(poolId) word 7 (0-indexed).
      hookFeeBps from hookFeeBps() (100 bps).
      Read failure -> pool untrusted (fail-closed).
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple, Union

HEX_ADDR_RE = re.compile(r"^0x[0-9a-f]{40}$")

HOOK_64E9 = "0x" + "64e9ae1066c47ac4a3cc0a5bd7b135908590e088"
HOOK_E5E7 = "0x" + "e5e702641ea86f4ae6cc3cdaed2b886f976be044"

SUPPORTED_HOOK_MODELS: FrozenSet[str] = frozenset([HOOK_64E9, HOOK_E5E7])

# Selectors
SEL_07EF2190 = "0x07ef2190"  # 64e9ae10 pool config: (uint24 F, uint24 b, bool enabled)
SEL_AD091230 = "0xad091230"  # e5e70264 pool config: 13 words, word 7 is creatorBps
SEL_HOOK_FEE_BPS = "0xea26abcf"  # e5e70264 hookFeeBps()


def normalize_hook_address(addr: str) -> str:
    s = str(addr).strip().lower()
    if not HEX_ADDR_RE.match(s):
        raise ValueError(f"Invalid hook address format: {addr!r}")
    return s


def parse_v4_hook_models(arg: Optional[Union[str, Iterable[str]]]) -> FrozenSet[str]:
    """
    Parses comma-separated hook addresses into a normalized frozen set.
    Enforces fail-closed validation: any unsupported hook address raises ValueError.
    """
    if arg is None:
        return frozenset()
    if isinstance(arg, str):
        raw_list = [x.strip() for x in arg.split(",") if x.strip()]
    else:
        raw_list = [str(x).strip() for x in arg if str(x).strip()]

    if not raw_list:
        return frozenset()

    res = set()
    for item in raw_list:
        norm = normalize_hook_address(item)
        if norm not in SUPPORTED_HOOK_MODELS:
            raise ValueError(f"Unsupported V4 hook model: {item} (fail-closed)")
        res.add(norm)
    return frozenset(res)


@dataclass
class PoolConfig64e9:
    pool_id: str
    fee_pips: int
    b_bps: int
    enabled: bool
    trusted: bool = True
    untrusted_reason: Optional[str] = None
    last_success_ns: int = 0
    refresh_interval_s: float = 300.0


@dataclass
class PoolConfigE5e7:
    pool_id: str
    creator_bps: int
    hook_fee_bps: int = 100
    trusted: bool = True
    untrusted_reason: Optional[str] = None
    last_success_ns: int = 0
    refresh_interval_s: float = 300.0


class V4HookModel(ABC):
    @property
    @abstractmethod
    def hook_address(self) -> str:
        """Normalized 0x-prefixed 40-hex hook address."""

    @abstractmethod
    def is_trusted(self, pool_id: str, now_ns: Optional[int] = None) -> bool:
        """Returns True if the pool has been initialized and is trusted."""

    @abstractmethod
    def get_untrusted_reason(self, pool_id: str, now_ns: Optional[int] = None) -> Optional[str]:
        """Returns the untrusted reason code if untrusted, else None."""

    @abstractmethod
    def effective_fee_bps(
        self,
        pool_id: str,
        zero_for_one: bool,
        pool_state: Any = None,
        pool_meta: Optional[Dict[str, Any]] = None,
        window: Any = None,
    ) -> float:
        """Returns effective total fee in basis points for hurdle and gap calculations."""

    @abstractmethod
    def quote_leg(
        self,
        pool_id: str,
        pool_meta: Dict[str, Any],
        pool_state: Any,
        window: Any,
        zero_for_one: bool,
        amount_in: int,
        tick_spacing: int,
    ) -> Any:
        """Calculates actual swapper output after hook cut."""


class Hook64e9Model(V4HookModel):
    """
    Model for 0x64e9ae10...
    Input-side cut: take = floor(A * b / 1e4).
    Effective swap in: A - take.
    Effective fee = F (pips) + b (bps).
    """

    def __init__(self) -> None:
        self.pools: Dict[str, PoolConfig64e9] = {}

    @property
    def hook_address(self) -> str:
        return HOOK_64E9

    def init_pool(
        self,
        pool_id: str,
        fee_pips: int,
        b_bps: int,
        enabled: bool,
        refresh_interval_s: float = 300.0,
        now_ns: Optional[int] = None,
    ) -> None:
        import time

        pid = pool_id.lower()
        t = now_ns if now_ns is not None else time.monotonic_ns()
        if not (0 <= b_bps <= 10000) or not (0 <= fee_pips < 1_000_000):
            self.pools[pid] = PoolConfig64e9(
                pool_id=pid,
                fee_pips=int(fee_pips),
                b_bps=int(b_bps),
                enabled=bool(enabled),
                trusted=False,
                untrusted_reason="HOOK_VIEW_OUT_OF_BOUNDS",
                last_success_ns=0,
                refresh_interval_s=float(refresh_interval_s),
            )
            return

        trusted = bool(enabled)
        reason = None if trusted else "HOOK_DISABLED"
        self.pools[pid] = PoolConfig64e9(
            pool_id=pid,
            fee_pips=int(fee_pips),
            b_bps=int(b_bps),
            enabled=enabled,
            trusted=trusted,
            untrusted_reason=reason,
            last_success_ns=t if trusted else 0,
            refresh_interval_s=float(refresh_interval_s),
        )

    def set_untrusted(self, pool_id: str, reason: str) -> None:
        pid = pool_id.lower()
        if pid in self.pools:
            cfg = self.pools[pid]
            cfg.trusted = False
            cfg.untrusted_reason = reason
        else:
            self.pools[pid] = PoolConfig64e9(
                pool_id=pid,
                fee_pips=0,
                b_bps=0,
                enabled=False,
                trusted=False,
                untrusted_reason=reason,
            )

    def update_fee(self, pool_id: str, fee_pips: int) -> None:
        """Updates F from Swap event fee field."""
        pid = pool_id.lower()
        if pid in self.pools and self.pools[pid].trusted:
            if 0 <= fee_pips < 1_000_000:
                self.pools[pid].fee_pips = int(fee_pips)

    def is_trusted(self, pool_id: str, now_ns: Optional[int] = None) -> bool:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not cfg.trusted:
            return False
        if cfg.last_success_ns > 0:
            import time

            t = now_ns if now_ns is not None else time.monotonic_ns()
            if (t - cfg.last_success_ns) > 2.0 * cfg.refresh_interval_s * 1e9:
                cfg.trusted = False
                cfg.untrusted_reason = "HOOK_REFRESH_TIMEOUT"
                return False
        return True

    def get_untrusted_reason(self, pool_id: str, now_ns: Optional[int] = None) -> Optional[str]:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None:
            return "HOOK_POOL_NOT_INITIALIZED"
        if cfg.trusted and cfg.last_success_ns > 0:
            import time

            t = now_ns if now_ns is not None else time.monotonic_ns()
            if (t - cfg.last_success_ns) > 2.0 * cfg.refresh_interval_s * 1e9:
                cfg.trusted = False
                cfg.untrusted_reason = "HOOK_REFRESH_TIMEOUT"
        return cfg.untrusted_reason

    def refresh(self, pool_id: str, client: Any, block_ref: Any = "latest", now_ns: Optional[int] = None) -> bool:
        pid = pool_id.lower()
        pid_hex = pid[2:] if pid.startswith("0x") else pid
        pid_hex_padded = pid_hex.zfill(64)
        call_data = SEL_07EF2190 + pid_hex_padded
        try:
            raw = _do_eth_call(client, self.hook_address, call_data, block_ref)
            if not raw or raw == "0x" or len(raw) < 2 + 64 * 3:
                return False
            data_hex = raw[2:] if raw.startswith("0x") else raw
            f_pips = int(data_hex[0:64], 16)
            b_bps = int(data_hex[64:128], 16)
            enabled = int(data_hex[128:192], 16) != 0
            if not (0 <= b_bps <= 10000) or not (0 <= f_pips < 1_000_000) or not enabled:
                self.set_untrusted(pid, "HOOK_VIEW_OUT_OF_BOUNDS" if enabled else "HOOK_DISABLED")
                return False
            cfg = self.pools.get(pid)
            interval = cfg.refresh_interval_s if cfg else 300.0
            self.init_pool(pid, f_pips, b_bps, enabled, refresh_interval_s=interval, now_ns=now_ns)
            return True
        except Exception:
            return False

    def effective_fee_bps(
        self,
        pool_id: str,
        zero_for_one: bool,
        pool_state: Any = None,
        pool_meta: Optional[Dict[str, Any]] = None,
        window: Any = None,
    ) -> float:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not self.is_trusted(pid):
            return 0.0
        # Total cost = F (pips / 100) + b (bps)
        return (cfg.fee_pips / 100.0) + float(cfg.b_bps)

    def quote_leg(
        self,
        pool_id: str,
        pool_meta: Dict[str, Any],
        pool_state: Any,
        window: Any,
        zero_for_one: bool,
        amount_in: int,
        tick_spacing: int,
    ) -> Any:
        from tools.shadow.local_quote import LocalLegResult, quote_leg_v3_v4

        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not cfg.trusted:
            return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")

        # Input-side cut
        take = (amount_in * cfg.b_bps) // 10000
        effective_in = amount_in - take
        if effective_in <= 0:
            return LocalLegResult(ok=False, reason="ZERO_EFFECTIVE_INPUT")

        # The swap executes with fee = cfg.fee_pips
        res = quote_leg_v3_v4(
            sqrt_price_x96=pool_state.sqrt_price_x96,
            tick=pool_state.tick,
            liquidity=pool_state.liquidity,
            fee_pips=cfg.fee_pips,
            tick_spacing=tick_spacing,
            window=window,
            zero_for_one=zero_for_one,
            amount_in=effective_in,
        )
        return res


class HookE5e7Model(V4HookModel):
    """
    Model for 0xe5e70264...
    Output-side cut: pure - floor(pure * creatorBps / 1e4) - floor(pure * hookFeeBps / 1e4).
    Effective fee = pool_fee (bps) + creatorBps + hookFeeBps.
    """

    def __init__(self) -> None:
        self.pools: Dict[str, PoolConfigE5e7] = {}

    @property
    def hook_address(self) -> str:
        return HOOK_E5E7

    def init_pool(
        self,
        pool_id: str,
        creator_bps: int,
        hook_fee_bps: int = 100,
        refresh_interval_s: float = 300.0,
        now_ns: Optional[int] = None,
    ) -> None:
        import time

        pid = pool_id.lower()
        t = now_ns if now_ns is not None else time.monotonic_ns()
        if not (0 <= creator_bps <= 10000) or not (0 <= hook_fee_bps <= 10000) or (creator_bps + hook_fee_bps > 10000):
            self.pools[pid] = PoolConfigE5e7(
                pool_id=pid,
                creator_bps=int(creator_bps),
                hook_fee_bps=int(hook_fee_bps),
                trusted=False,
                untrusted_reason="HOOK_VIEW_OUT_OF_BOUNDS",
                last_success_ns=0,
                refresh_interval_s=float(refresh_interval_s),
            )
            return

        self.pools[pid] = PoolConfigE5e7(
            pool_id=pid,
            creator_bps=int(creator_bps),
            hook_fee_bps=int(hook_fee_bps),
            trusted=True,
            untrusted_reason=None,
            last_success_ns=t,
            refresh_interval_s=float(refresh_interval_s),
        )

    def set_untrusted(self, pool_id: str, reason: str) -> None:
        pid = pool_id.lower()
        if pid in self.pools:
            cfg = self.pools[pid]
            cfg.trusted = False
            cfg.untrusted_reason = reason
        else:
            self.pools[pid] = PoolConfigE5e7(
                pool_id=pid,
                creator_bps=0,
                hook_fee_bps=100,
                trusted=False,
                untrusted_reason=reason,
            )

    def is_trusted(self, pool_id: str, now_ns: Optional[int] = None) -> bool:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not cfg.trusted:
            return False
        if cfg.last_success_ns > 0:
            import time

            t = now_ns if now_ns is not None else time.monotonic_ns()
            if (t - cfg.last_success_ns) > 2.0 * cfg.refresh_interval_s * 1e9:
                cfg.trusted = False
                cfg.untrusted_reason = "HOOK_REFRESH_TIMEOUT"
                return False
        return True

    def get_untrusted_reason(self, pool_id: str, now_ns: Optional[int] = None) -> Optional[str]:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None:
            return "HOOK_POOL_NOT_INITIALIZED"
        if cfg.trusted and cfg.last_success_ns > 0:
            import time

            t = now_ns if now_ns is not None else time.monotonic_ns()
            if (t - cfg.last_success_ns) > 2.0 * cfg.refresh_interval_s * 1e9:
                cfg.trusted = False
                cfg.untrusted_reason = "HOOK_REFRESH_TIMEOUT"
        return cfg.untrusted_reason

    def refresh(self, pool_id: str, client: Any, block_ref: Any = "latest", now_ns: Optional[int] = None) -> bool:
        pid = pool_id.lower()
        pid_hex = pid[2:] if pid.startswith("0x") else pid
        pid_hex_padded = pid_hex.zfill(64)
        try:
            # 1. creatorBps
            call_data_cfg = SEL_AD091230 + pid_hex_padded
            raw_cfg = _do_eth_call(client, self.hook_address, call_data_cfg, block_ref)
            if not raw_cfg or raw_cfg == "0x" or len(raw_cfg) < 2 + 64 * 8:
                return False
            cfg_hex = raw_cfg[2:] if raw_cfg.startswith("0x") else raw_cfg
            creator_bps = int(cfg_hex[64 * 7 : 64 * 8], 16)

            # 2. hookFeeBps
            raw_fee = _do_eth_call(client, self.hook_address, SEL_HOOK_FEE_BPS, block_ref)
            if not raw_fee or raw_fee == "0x" or len(raw_fee) < 2 + 64:
                return False
            fee_hex = raw_fee[2:] if raw_fee.startswith("0x") else raw_fee
            hook_fee_bps = int(fee_hex[:64], 16)

            if not (0 <= creator_bps <= 10000) or not (0 <= hook_fee_bps <= 10000) or (creator_bps + hook_fee_bps > 10000):
                self.set_untrusted(pid, "HOOK_VIEW_OUT_OF_BOUNDS")
                return False

            cfg = self.pools.get(pid)
            interval = cfg.refresh_interval_s if cfg else 300.0
            self.init_pool(pid, creator_bps, hook_fee_bps, refresh_interval_s=interval, now_ns=now_ns)
            return True
        except Exception:
            return False

    def effective_fee_bps(
        self,
        pool_id: str,
        zero_for_one: bool,
        pool_state: Any = None,
        pool_meta: Optional[Dict[str, Any]] = None,
        window: Any = None,
    ) -> float:
        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not self.is_trusted(pid):
            return 0.0
        # Pool's own fee is unified with quote path using v4_effective_fee_pips
        pool_fee_pips = 0
        if pool_state is not None:
            from tools.shadow.local_quote import v4_effective_fee_pips

            fee_opt, _ = v4_effective_fee_pips(pool_meta or {}, pool_state, window, zero_for_one)
            if fee_opt is not None:
                pool_fee_pips = fee_opt
        return (pool_fee_pips / 100.0) + float(cfg.creator_bps) + float(cfg.hook_fee_bps)

    def quote_leg(
        self,
        pool_id: str,
        pool_meta: Dict[str, Any],
        pool_state: Any,
        window: Any,
        zero_for_one: bool,
        amount_in: int,
        tick_spacing: int,
    ) -> Any:
        from dataclasses import replace
        from tools.shadow.local_quote import (
            LocalLegResult,
            quote_leg_v3_v4,
            v4_effective_fee_pips,
        )

        pid = pool_id.lower()
        cfg = self.pools.get(pid)
        if cfg is None or not cfg.trusted:
            return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")

        fee_opt, _ = v4_effective_fee_pips(pool_meta, pool_state, window, zero_for_one)
        if fee_opt is None:
            return LocalLegResult(ok=False, reason="V4_DYNAMIC_FEE_UNRESOLVED")

        res = quote_leg_v3_v4(
            sqrt_price_x96=pool_state.sqrt_price_x96,
            tick=pool_state.tick,
            liquidity=pool_state.liquidity,
            fee_pips=fee_opt,
            tick_spacing=tick_spacing,
            window=window,
            zero_for_one=zero_for_one,
            amount_in=amount_in,
        )
        if not res.ok:
            return res

        pure_out = res.amount_out
        cut_creator = (pure_out * cfg.creator_bps) // 10000
        cut_hook = (pure_out * cfg.hook_fee_bps) // 10000
        actual_out = max(0, pure_out - cut_creator - cut_hook)
        return replace(res, amount_out=actual_out)


class V4HookModelRegistry:
    """Registry managing active V4 hook models."""

    def __init__(self, enabled_hooks: FrozenSet[str]) -> None:
        self.enabled_hooks: FrozenSet[str] = frozenset(enabled_hooks)
        self.models: Dict[str, V4HookModel] = {}
        for h in self.enabled_hooks:
            if h == HOOK_64E9:
                self.models[h] = Hook64e9Model()
            elif h == HOOK_E5E7:
                self.models[h] = HookE5e7Model()
            else:
                raise ValueError(f"Unsupported hook model address: {h} (fail-closed)")

    def is_hook_enabled(self, hook_addr: Optional[str]) -> bool:
        if not hook_addr:
            return False
        return hook_addr.lower() in self.models

    def get_model(self, hook_addr: Optional[str]) -> Optional[V4HookModel]:
        if not hook_addr:
            return None
        return self.models.get(hook_addr.lower())

    def get_model_for_pool(self, pool_meta: Dict[str, Any]) -> Optional[V4HookModel]:
        key_obj = pool_meta.get("key") if isinstance(pool_meta.get("key"), dict) else {}
        hooks = pool_meta.get("hooks") or key_obj.get("hooks") or pool_meta.get("hook_model")
        if not hooks:
            return None
        return self.get_model(str(hooks))

    def refresh(
        self,
        watchlist: Dict[str, Dict[str, Any]],
        client: Any,
        block_ref: Any = "latest",
        now_ns: Optional[int] = None,
    ) -> Dict[str, int]:
        """Refreshes all modeled hook pools in watchlist."""
        failures: Dict[str, int] = {}
        for pool_id, meta in watchlist.items():
            if not meta.get("is_v4"):
                continue
            hooks = str(meta.get("hooks") or (meta.get("key") or {}).get("hooks") or meta.get("hook_model") or "").lower()
            if not hooks or not self.is_hook_enabled(hooks):
                continue
            model = self.get_model(hooks)
            if model is not None and hasattr(model, "refresh"):
                ok = model.refresh(pool_id, client, block_ref=block_ref, now_ns=now_ns)
                if not ok:
                    failures[pool_id] = failures.get(pool_id, 0) + 1
        return failures


def bootstrap_hook_models(
    registry: V4HookModelRegistry,
    watchlist: Dict[str, Dict[str, Any]],
    client: Any,
    block_ref: Any = "latest",
    refresh_interval_s: float = 300.0,
    now_ns: Optional[int] = None,
) -> Dict[str, int]:
    """
    Initializes hook models by reading views on-chain for relevant pools in watchlist.
    Returns counts of untrusted reasons encountered.
    """
    untrusted_counts: Dict[str, int] = {}
    if not registry.models:
        return untrusted_counts

    for pool_id, meta in watchlist.items():
        if not meta.get("is_v4"):
            continue
        key_obj = meta.get("key") if isinstance(meta.get("key"), dict) else {}
        hooks = str(meta.get("hooks") or key_obj.get("hooks") or meta.get("hook_model") or "").lower()
        if not hooks or not registry.is_hook_enabled(hooks):
            continue

        model = registry.get_model(hooks)
        pid = pool_id.lower()
        pid_hex = pid[2:] if pid.startswith("0x") else pid
        pid_hex_padded = pid_hex.zfill(64)

        if hooks == HOOK_64E9 and isinstance(model, Hook64e9Model):
            try:
                call_data = SEL_07EF2190 + pid_hex_padded
                # Support both client.eth_call and client.call / rpc
                raw = _do_eth_call(client, hooks, call_data, block_ref)
                if not raw or raw == "0x" or len(raw) < 2 + 64 * 3:
                    model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")
                    untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1
                    continue
                data_hex = raw[2:] if raw.startswith("0x") else raw
                f_pips = int(data_hex[0:64], 16)
                b_bps = int(data_hex[64:128], 16)
                enabled = int(data_hex[128:192], 16) != 0
                if not (0 <= b_bps <= 10000) or not (0 <= f_pips < 1_000_000):
                    model.set_untrusted(pid, "HOOK_VIEW_OUT_OF_BOUNDS")
                    untrusted_counts["HOOK_VIEW_OUT_OF_BOUNDS"] = untrusted_counts.get("HOOK_VIEW_OUT_OF_BOUNDS", 0) + 1
                    continue
                model.init_pool(pid, f_pips, b_bps, enabled, refresh_interval_s=refresh_interval_s, now_ns=now_ns)
                if not enabled:
                    untrusted_counts["HOOK_DISABLED"] = untrusted_counts.get("HOOK_DISABLED", 0) + 1
            except Exception as e:
                model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")
                untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1

        elif hooks == HOOK_E5E7 and isinstance(model, HookE5e7Model):
            try:
                # 1. creatorBps from ad091230(poolId)
                call_data_cfg = SEL_AD091230 + pid_hex_padded
                raw_cfg = _do_eth_call(client, hooks, call_data_cfg, block_ref)
                if not raw_cfg or raw_cfg == "0x" or len(raw_cfg) < 2 + 64 * 8:
                    model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")
                    untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1
                    continue
                cfg_hex = raw_cfg[2:] if raw_cfg.startswith("0x") else raw_cfg
                # word 7 (index 7)
                creator_bps = int(cfg_hex[64 * 7 : 64 * 8], 16)

                # 2. hookFeeBps()
                raw_fee = _do_eth_call(client, hooks, SEL_HOOK_FEE_BPS, block_ref)
                if not raw_fee or raw_fee == "0x" or len(raw_fee) < 2 + 64:
                    model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")
                    untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1
                    continue
                fee_hex = raw_fee[2:] if raw_fee.startswith("0x") else raw_fee
                hook_fee_bps = int(fee_hex[:64], 16)

                if not (0 <= creator_bps <= 10000) or not (0 <= hook_fee_bps <= 10000) or (creator_bps + hook_fee_bps > 10000):
                    model.set_untrusted(pid, "HOOK_VIEW_OUT_OF_BOUNDS")
                    untrusted_counts["HOOK_VIEW_OUT_OF_BOUNDS"] = untrusted_counts.get("HOOK_VIEW_OUT_OF_BOUNDS", 0) + 1
                    continue

                model.init_pool(pid, creator_bps, hook_fee_bps, refresh_interval_s=refresh_interval_s, now_ns=now_ns)
            except Exception as e:
                model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")
                untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1

    return untrusted_counts


def _do_eth_call(client: Any, to_addr: str, data: str, block_ref: Any) -> Optional[str]:
    """Helper to dispatch eth_call across different client shapes."""
    if hasattr(client, "call_raw"):
        res = client.call_raw("eth_call", [{"to": to_addr, "data": data}, block_ref])
        if isinstance(res, dict):
            if res.get("ok"):
                return res.get("result")
            return None
        return res
    elif hasattr(client, "eth_call"):
        res = client.eth_call({"to": to_addr, "data": data}, block_ref)
        if isinstance(res, dict):
            return res.get("result")
        return res
    elif hasattr(client, "call"):
        res = client.call("eth_call", [{"to": to_addr, "data": data}, block_ref])
        if isinstance(res, dict):
            return res.get("result")
        return res
    elif callable(client):
        res = client({"to": to_addr, "data": data}, block_ref)
        if isinstance(res, dict):
            return res.get("result")
        return res
    return None
