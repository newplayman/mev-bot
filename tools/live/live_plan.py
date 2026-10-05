#!/usr/bin/env python3
"""
tools/live/live_plan.py -- R20-LIVE (A2): the LIVE-moment ArbPlan constructor.

`tools.live.arbplan.build_arb_plan` builds an OFFLINE, shadow-style snapshot plan
(`minProfit = 0.95 x est_net`, `maxBlockNumber = trigger block + 2`, `deadline = planned_submit + 120s`).
That is fine for shadow bookkeeping and wrong for a real transaction:

  * `minProfit = 0.95 x est_net` is a NET-of-gas figure, but ArbExecutorV1's on-chain check
    (contracts/ArbExecutorV1.sol: `balanceAfter >= balanceBefore + plan.minProfit`) measures GROSS token
    profit and the EOA pays the gas separately -- so on S4r 71% of plans carried a minProfit smaller
    than their own gas cost, i.e. the contract would happily accept a trade that LOSES money after gas.
  * `maxBlockNumber` must be re-derived from the L2 head AT SIGNING TIME; reusing "trigger block + 2"
    can already be in the past by the time the tx is signed (the contract compares against
    ArbSys.arbBlockNumber(), the true L2 height).

`build_live_plan` fixes both and refuses (never raises for a business reason) anything outside the
micro-live envelope. It builds calldata only -- nothing here signs, sends, or touches a key.

minProfit (gross-profit basis, in raw units of tokenQuote):
    minProfit = ceil( (gas_cost_usd_est x gas_buffer + tax_cost_usd + target_net_usd) / quote_token_usd
                      x 10**decimals )
    gas_cost_usd_est = gas_limit_est x gas_price_wei / 1e18 x eth_usd
If the order's own estimated GROSS profit cannot reach that floor the plan is refused with
PLAN_MIN_PROFIT_UNREACHABLE (a trade whose best case does not cover gas + tax + the target margin is not
worth signing).
"""
from __future__ import annotations

import json
import sys
import tomllib
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak  # noqa: E402
from tools.live.arbplan import (  # noqa: E402
    EXECUTE_ARB_SELECTOR,
    EXECUTE_ARB_GUARDED_SELECTOR,
    L2_BLOCK_SANITY_MIN,
    ArbPlan,
    ArbPlanError,
    build_arb_plan,
    encode_execute_arb_calldata,
    encode_execute_arb_guarded,
    build_guards_for_plan,
)
from tools.live.governor import USDG_ADDR, WETH_ADDR  # noqa: E402
from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata  # noqa: E402
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata  # noqa: E402
from tools.live import tax_gate as _tax_gate  # noqa: E402

# ---------------------------------------------------------------------------
# Reject codes (stable strings: plan_health and the live runner key on them)
# ---------------------------------------------------------------------------
PLAN_NO_ARB_PLAN = "PLAN_NO_ARB_PLAN"
PLAN_BAD_INPUT = "PLAN_BAD_INPUT"
PLAN_L2_BLOCK_IMPLAUSIBLE = "PLAN_L2_BLOCK_IMPLAUSIBLE"
PLAN_NOT_TWO_LEG_LOOP = "PLAN_NOT_TWO_LEG_LOOP"
PLAN_TOKEN_NOT_WHITELISTED = "PLAN_TOKEN_NOT_WHITELISTED"
PLAN_BAD_AMOUNT = "PLAN_BAD_AMOUNT"
PLAN_AMOUNT_EXCEEDS_CAP = "PLAN_AMOUNT_EXCEEDS_CAP"
PLAN_POOL_TYPE_HOOKED_V4 = "PLAN_POOL_TYPE_HOOKED_V4"
PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE = "PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE"
PLAN_POOL_HOOK_DENIED = "PLAN_POOL_HOOK_DENIED"
PLAN_POOL_TYPE_ALGEBRA = "PLAN_POOL_TYPE_ALGEBRA"
PLAN_POOL_TYPE_UNKNOWN = "PLAN_POOL_TYPE_UNKNOWN"
PLAN_MIN_PROFIT_UNREACHABLE = "PLAN_MIN_PROFIT_UNREACHABLE"
PLAN_TAX_UNKNOWN = _tax_gate.PLAN_TAX_UNKNOWN
PLAN_TAX_NONZERO = _tax_gate.PLAN_TAX_NONZERO
PLAN_TAX_STALE = _tax_gate.PLAN_TAX_STALE
PLAN_BUILD_ERROR = "PLAN_BUILD_ERROR"
PLAN_SELF_CHECK_FAILED = "PLAN_SELF_CHECK_FAILED"
PLAN_V2_GUARD_UNAVAILABLE = "V2_GUARD_UNAVAILABLE"
PLAN_GUARD_RESIDUAL_NONPOSITIVE = "GUARD_RESIDUAL_NONPOSITIVE"
PLAN_MIN_EFFECTIVE_EXCESS = "MIN_EFFECTIVE_EXCESS"

ALL_REJECT_CODES: Tuple[str, ...] = (
    PLAN_NO_ARB_PLAN, PLAN_BAD_INPUT, PLAN_L2_BLOCK_IMPLAUSIBLE, PLAN_NOT_TWO_LEG_LOOP,
    PLAN_TOKEN_NOT_WHITELISTED, PLAN_BAD_AMOUNT, PLAN_AMOUNT_EXCEEDS_CAP, PLAN_POOL_TYPE_HOOKED_V4,
    PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE, PLAN_POOL_HOOK_DENIED,
    PLAN_POOL_TYPE_ALGEBRA, PLAN_POOL_TYPE_UNKNOWN, PLAN_TAX_UNKNOWN, PLAN_TAX_NONZERO, PLAN_TAX_STALE,
    PLAN_MIN_PROFIT_UNREACHABLE, PLAN_BUILD_ERROR, PLAN_SELF_CHECK_FAILED, PLAN_V2_GUARD_UNAVAILABLE,
    PLAN_GUARD_RESIDUAL_NONPOSITIVE, PLAN_MIN_EFFECTIVE_EXCESS,
)

ZERO_ADDRESS = "0x" + "0" * 40

# Placeholders -- NOT user-approved (see config/live_limits.placeholder.toml). The incumbent's median is
# 474,834 gas; OUR contract measured with eth_estimateGas: 384k-535k in the R2 diagnosis, and p50 520k / p90 625k /
# max 685k in the R2 rerun on 61d78f8, so 700,000 covers the worst case seen. It is the gas ASSUMPTION the
# minProfit floor is priced with: the runner refuses an order whose real estimateGas is above it.
DEFAULT_GAS_LIMIT_EST = 700_000
DEFAULT_GAS_BUFFER = 1.5
DEFAULT_TARGET_NET_USD = 0.03  # same threshold as the registered --min-net-profit-usd
# maxBlockNumber = max(quote block N, newest public-RPC head) + slack. The public RH RPC lags the sequencer by
# several blocks (R2 diagnosis: 2-6) and the tx still has to reach the sequencer: 25 blocks of slack (the runner
# refuses to sign with less than 15 left). deadline = signing time + 3 s (the runner needs >= 1.5 s left).
DEFAULT_SLACK_BLOCKS = 25
DEFAULT_SLACK_SECONDS = 3


def default_token_decimals() -> Dict[str, int]:
    """Default tokenQuote whitelist (lowercase address -> decimals): WETH and USDG only. Override via
    LivePlanConfig.quote_tokens; tokenBase is NOT whitelisted -- it is gated by the transfer-tax cache."""
    return {WETH_ADDR.lower(): 18, USDG_ADDR.lower(): 6}


@dataclass(frozen=True)
class HookGate:
    extra_gas: int = 0
    gate: bool = False


@dataclass(frozen=True)
class LivePlanConfig:
    # raw-unit cap on amountIn per tokenQuote (lowercase address). A quote token with no entry is
    # refused (fail-closed), exactly like Governor's per-asset borrow cap.
    max_amount_in_by_asset: Mapping[str, int] = field(default_factory=dict)
    # tokenQuote whitelist (lowercase address -> decimals), passed in by the caller. tokenBase is gated by the
    # transfer-tax cache instead (see tools/live/tax_gate.py).
    quote_tokens: Mapping[str, int] = field(default_factory=default_token_decimals)
    tax_cache: Optional[Mapping[str, Any]] = None  # tools.rh_tax_probe_cache.load_cache() dict; None -> PLAN_TAX_UNKNOWN
    tax_ttl_seconds: float = _tax_gate.DEFAULT_TTL_SECONDS
    tax_tolerance_bps: float = 0.0
    # Analysis-only escape hatch (plan_health's "profit gate in isolation" pass). NEVER set it in a live config.
    require_base_tax_clear: bool = True
    gas_limit_est: int = DEFAULT_GAS_LIMIT_EST
    gas_buffer: float = DEFAULT_GAS_BUFFER
    target_net_usd: float = DEFAULT_TARGET_NET_USD
    slack_blocks: int = DEFAULT_SLACK_BLOCKS
    slack_seconds: int = DEFAULT_SLACK_SECONDS
    algebra_pools: FrozenSet[str] = frozenset()  # lowercase V3-style pool addresses known to be Algebra
    # Off by default and deliberately so: a hooked V4 pool is executed with an EMPTY hookData and the
    # contract's NOTES admit it was never simulated against a malicious hook; Algebra has no replay
    # evidence at all.
    allow_hooked_v4: bool = False
    allow_algebra: bool = False
    executor_version: str = "v1"
    v2_guard_band: str = "exact"
    v2_guard_adverse_frac: float = 0.5
    v2_guard_favorable_bps: float = 500.0
    v2_guard_band_max_excess_bps: float = 1000.0
    v2_guard_residual_cap: str = "off"
    v2_guard_residual_gas: str = "double"
    min_effective_excess_bps: float = 0.0
    effective_fee_hurdle: str = "off"
    # R20 hook allowlist: hook address -> HookGate(extra_gas, gate). Default empty (fail closed).
    allowed_v4_hooks: Mapping[str, HookGate] = field(default_factory=dict)
    deny_pools: FrozenSet[str] = field(default_factory=frozenset)
    allow_modeled_hook_dynfee: bool = False
    v4_hook_models: FrozenSet[str] = field(default_factory=frozenset)
    v4_hook_model_registry: Optional[Any] = None

    def __post_init__(self) -> None:
        if self.gas_limit_est <= 0:
            raise ValueError("gas_limit_est must be > 0")
        if self.gas_buffer < 1.0:
            raise ValueError("gas_buffer must be >= 1.0 (a buffer below 1 under-prices gas)")
        if self.target_net_usd < 0:
            raise ValueError("target_net_usd must be >= 0")
        if self.slack_blocks < 0 or self.slack_seconds < 0:
            raise ValueError("slack_blocks / slack_seconds must be >= 0")
        if not (0 < self.v2_guard_adverse_frac <= 0.5):
            raise ValueError(f"v2_guard_adverse_frac must be in (0, 0.5], got {self.v2_guard_adverse_frac}")
        if not (0 < self.v2_guard_favorable_bps <= 2000.0):
            raise ValueError(f"v2_guard_favorable_bps must be in (0, 2000], got {self.v2_guard_favorable_bps}")
        if not (isinstance(self.v2_guard_band_max_excess_bps, (int, float)) and not isinstance(self.v2_guard_band_max_excess_bps, bool) and 0 < self.v2_guard_band_max_excess_bps <= 2000.0):
            raise ValueError(f"v2_guard_band_max_excess_bps must be in (0, 2000], got {self.v2_guard_band_max_excess_bps}")
        if self.v2_guard_band not in ("exact", "profit_band"):
            raise ValueError(f"v2_guard_band must be 'exact' or 'profit_band', got {self.v2_guard_band}")
        if self.v2_guard_residual_cap not in ("off", "on"):
            raise ValueError(f"v2_guard_residual_cap must be 'off' or 'on', got {self.v2_guard_residual_cap}")
        if self.v2_guard_residual_gas not in ("double", "once"):
            raise ValueError(f"v2_guard_residual_gas must be 'double' or 'once', got {self.v2_guard_residual_gas}")
        if self.effective_fee_hurdle not in ("off", "on"):
            raise ValueError(f"effective_fee_hurdle must be 'off' or 'on', got {self.effective_fee_hurdle}")
        if not (isinstance(self.min_effective_excess_bps, (int, float)) and not isinstance(self.min_effective_excess_bps, bool) and self.min_effective_excess_bps >= 0.0):
            raise ValueError(f"min_effective_excess_bps must be >= 0.0, got {self.min_effective_excess_bps}")

    def token_decimals(self) -> Dict[str, int]:
        return {str(k).lower(): int(v) for k, v in dict(self.quote_tokens).items()}


@dataclass
class LivePlanResult:
    ok: bool
    reject_code: str = ""
    reject_detail: str = ""
    plan: Optional[ArbPlan] = None
    calldata: str = ""
    sim_calldata: str = ""
    min_profit_raw: int = 0
    breakdown: Dict[str, Any] = field(default_factory=dict)
    v2_guard_band_fallback_exact: bool = False
    v2_guard_band_fallback_large_excess: bool = False
    gas_limit: int = 0
    extra_gas: int = 0
    needs_gate: bool = False


def _reject(code: str, detail: str, **breakdown: Any) -> LivePlanResult:
    return LivePlanResult(ok=False, reject_code=code, reject_detail=detail, breakdown=dict(breakdown))


# ---------------------------------------------------------------------------
# minProfit (gross basis)
# ---------------------------------------------------------------------------
def _dec(x: Any) -> Decimal:
    return Decimal(str(x))


def compute_gross_min_profit(
    *,
    gas_limit_est: int,
    gas_price_wei: int,
    eth_usd: float,
    gas_buffer: float,
    tax_cost_usd: float,
    target_net_usd: float,
    quote_token_usd: float,
    decimals: int,
) -> Tuple[int, Dict[str, Any]]:
    """minProfit in raw tokenQuote units, rounded UP (never under-state the floor). Returns
    (min_profit_raw, breakdown). Exact Decimal arithmetic: no float rounding can shave the floor."""
    gas_cost_usd_est = _dec(gas_limit_est) * _dec(gas_price_wei) / Decimal(10**18) * _dec(eth_usd)
    required_usd = gas_cost_usd_est * _dec(gas_buffer) + _dec(tax_cost_usd) + _dec(target_net_usd)
    raw = (required_usd / _dec(quote_token_usd) * (Decimal(10) ** decimals)).to_integral_value(
        rounding=ROUND_CEILING
    )
    breakdown = {
        "gas_limit_est": int(gas_limit_est),
        "gas_cost_usd_est": float(gas_cost_usd_est),
        "gas_buffer": float(gas_buffer),
        "tax_cost_usd": float(tax_cost_usd),
        "target_net_usd": float(target_net_usd),
        "required_gross_usd": float(required_usd),
        "quote_token_usd": float(quote_token_usd),
        "decimals": int(decimals),
    }
    return int(raw), breakdown


# ---------------------------------------------------------------------------
# Leg classification (from the encoded leg bytes alone)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LegInfo:
    kind: str  # "v2" | "v3" | "v4" | "unknown"
    pool: str = ""  # v2/v3 pool address (lowercase)
    pool_id: str = ""  # v4 pool id (lowercase 0x + 64 hex)
    hooks: str = ""  # v4 hooks address
    tokens: Tuple[str, ...] = ()  # v4 currencies (lowercase; zero address == native ETH)
    detail: str = ""
    fee: int = 0


def _addr_word(word: bytes) -> str:
    return "0x" + word[12:].hex()


def classify_leg(leg: bytes) -> LegInfo:
    """Mirrors ArbExecutorV1._executeLeg's length-based dispatch: 20/32 bytes = V3-style pool address,
    96 bytes with kind word == 2 = V2, exactly 160 bytes = V4 PoolKey (currency0, currency1, fee,
    tickSpacing, hooks). Anything else is "unknown" (refused by the caller)."""
    n = len(leg)
    if n == 20:
        return LegInfo(kind="v3", pool="0x" + leg.hex())
    if n == 32 and leg[:12] == b"\x00" * 12:
        return LegInfo(kind="v3", pool="0x" + leg[12:].hex())
    if n == 96 and int.from_bytes(leg[0:32], "big") == 2:
        return LegInfo(kind="v2", pool=_addr_word(leg[32:64]))
    if n == 160:
        k = keccak.new(digest_bits=256)
        k.update(leg)
        return LegInfo(
            kind="v4",
            pool_id="0x" + k.hexdigest().lower(),
            tokens=(_addr_word(leg[0:32]), _addr_word(leg[32:64])),
            fee=int.from_bytes(leg[64:96], "big"),
            hooks=_addr_word(leg[128:160]),
        )
    return LegInfo(kind="unknown", detail=f"leg length {n} matches no ArbExecutorV1 leg encoding")


def _currency_token(addr: str) -> str:
    """V4 native ETH (address(0)) trades as WETH from the executor's point of view."""
    return WETH_ADDR.lower() if addr.lower() == ZERO_ADDRESS else addr.lower()


def _hex_bytes(value: Any) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if not isinstance(value, str) or not value.startswith(("0x", "0X")):
        raise ValueError(f"expected 0x-prefixed hex string, got {value!r}")
    return bytes.fromhex(value[2:])


def _order_as_mapping(order: Any) -> Mapping[str, Any]:
    if isinstance(order, Mapping):
        return order
    as_dict = getattr(order, "as_dict", None) or getattr(order, "to_dict", None)
    if callable(as_dict):
        return as_dict()
    return dict(vars(order))


# ---------------------------------------------------------------------------
# build_live_plan
# ---------------------------------------------------------------------------
def build_live_plan(
    order: Any,
    *,
    l2_head_block: int,
    now_unix: int,
    gas_price_wei: int,
    eth_usd: float,
    quote_token_usd: float,
    cfg: LivePlanConfig,
    gas_limit_est: Optional[int] = None,
    tax_now_unix: Optional[float] = None,
) -> LivePlanResult:
    """Builds the live ArbPlan + calldata for one shadow-style `order` (dict / ShadowOrder-like carrying
    `arb_plan`), re-deriving every time-sensitive field at signing time. Never raises for a business
    refusal -- inspect `.ok` / `.reject_code`. See the module docstring for the minProfit formula."""
    try:
        o = _order_as_mapping(order)
    except Exception as exc:  # noqa: BLE001 - any un-introspectable order is a bad input, not a crash
        return _reject(PLAN_BAD_INPUT, f"order not introspectable: {exc!r}")

    # -- numeric inputs ------------------------------------------------------------------------------
    try:
        l2_head = int(l2_head_block)
        now = int(now_unix)
        gas_price = int(gas_price_wei)
        eth = float(eth_usd)
        quote_usd = float(quote_token_usd)
    except (TypeError, ValueError) as exc:
        return _reject(PLAN_BAD_INPUT, f"non-numeric input: {exc!r}")
    if l2_head <= L2_BLOCK_SANITY_MIN:
        return _reject(
            PLAN_L2_BLOCK_IMPLAUSIBLE,
            f"l2_head_block={l2_head} <= {L2_BLOCK_SANITY_MIN}: looks like an L1-derived block.number, "
            f"not the true L2 head (ArbSys.arbBlockNumber / eth_blockNumber)",
        )
    if now <= 0 or gas_price <= 0 or not (eth > 0.0) or not (quote_usd > 0.0):
        return _reject(
            PLAN_BAD_INPUT,
            f"now_unix={now} gas_price_wei={gas_price} eth_usd={eth} quote_token_usd={quote_usd} must all be > 0",
        )
    gas_limit = int(gas_limit_est) if gas_limit_est is not None else int(cfg.gas_limit_est)
    if gas_limit <= 0:
        return _reject(PLAN_BAD_INPUT, f"gas_limit_est={gas_limit} must be > 0")

    # -- the plan skeleton carried by the order ------------------------------------------------------
    shadow_plan = o.get("arb_plan") or {}
    if not shadow_plan:
        return _reject(PLAN_NO_ARB_PLAN, f"order has no arb_plan (arbplan_error={o.get('arbplan_error')!r})")
    try:
        leg_a = _hex_bytes(shadow_plan["legA"])
        leg_b = _hex_bytes(shadow_plan["legB"])
        token_quote = str(shadow_plan["tokenQuote"]).lower()
        token_base = str(shadow_plan["tokenBase"]).lower()
        direction = int(shadow_plan["direction"])
        amount_in = int(shadow_plan["amountIn"])
    except (KeyError, ValueError, TypeError) as exc:
        return _reject(PLAN_BAD_INPUT, f"arb_plan malformed: {exc!r}")

    # -- two-leg loop --------------------------------------------------------------------------------
    if not leg_a or not leg_b:
        return _reject(PLAN_NOT_TWO_LEG_LOOP, "both legA and legB must be non-empty (exactly two legs)")
    if token_quote == token_base:
        return _reject(PLAN_NOT_TWO_LEG_LOOP, "tokenQuote == tokenBase: not a loop between two assets")
    if direction not in (1, 2):
        return _reject(PLAN_NOT_TWO_LEG_LOOP, f"direction={direction} must be 1 or 2")
    pair = {token_quote, token_base}
    pair_tokens = {_currency_token(str(o[k])) for k in ("pair_token0", "pair_token1") if o.get(k)}
    if pair_tokens and pair_tokens != pair:
        return _reject(
            PLAN_NOT_TWO_LEG_LOOP,
            f"plan tokens {sorted(pair)} do not match the order's pair {sorted(pair_tokens)}",
        )

    # -- tokenQuote whitelist (tokenBase is gated by the transfer-tax cache further down) ------------
    decimals_by_token = cfg.token_decimals()
    if token_quote not in decimals_by_token:
        return _reject(PLAN_TOKEN_NOT_WHITELISTED, f"tokenQuote {token_quote} is not whitelisted")
    decimals = decimals_by_token[token_quote]

    # -- amount --------------------------------------------------------------------------------------
    if amount_in <= 0:
        return _reject(PLAN_BAD_AMOUNT, f"amountIn={amount_in} must be > 0")
    caps = {str(k).lower(): int(v) for k, v in dict(cfg.max_amount_in_by_asset).items()}
    cap = caps.get(token_quote)
    if cap is None or cap <= 0:
        return _reject(PLAN_AMOUNT_EXCEEDS_CAP, f"no positive amount cap configured for {token_quote} (fail-closed)")
    if amount_in > cap:
        return _reject(PLAN_AMOUNT_EXCEEDS_CAP, f"amountIn={amount_in} exceeds cap {cap} for {token_quote}")

    # -- pool types ----------------------------------------------------------------------------------
    algebra = {a.lower() for a in cfg.algebra_pools}
    allowed_hooks = {k.lower(): v for k, v in cfg.allowed_v4_hooks.items()}
    extra_gas_total = 0
    needs_gate = False
    for label, leg in (("legA", leg_a), ("legB", leg_b)):
        info = classify_leg(leg)
        if info.kind == "unknown":
            return _reject(PLAN_POOL_TYPE_UNKNOWN, f"{label}: {info.detail}")
        if info.kind == "v4":
            if info.hooks != ZERO_ADDRESS and not cfg.allow_hooked_v4:
                hook_lower = info.hooks.lower()
                if hook_lower not in allowed_hooks:
                    return _reject(
                        PLAN_POOL_TYPE_HOOKED_V4,
                        f"{label}: V4 pool has hooks {info.hooks}; hookData is always empty and no malicious-hook "
                        f"replay evidence exists",
                    )
                if info.fee == 0x800000:
                    allowed_modeled = False
                    if cfg.allow_modeled_hook_dynfee:
                        norm_models = {h.lower() for h in cfg.v4_hook_models}
                        if hook_lower in norm_models:
                            is_trusted = False
                            if cfg.v4_hook_model_registry is not None:
                                m = cfg.v4_hook_model_registry.get_model(hook_lower)
                                if m is not None and m.is_trusted(info.pool_id):
                                    is_trusted = True
                            if is_trusted:
                                allowed_modeled = True
                    if not allowed_modeled:
                        return _reject(
                            PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE,
                            f"{label}: V4 pool has hooks {info.hooks} with dynamic fee (0x800000); dynamic fee pools are never allowed",
                        )
                if cfg.deny_pools and (info.pool_id.lower() in cfg.deny_pools or info.pool_id in cfg.deny_pools):
                    return _reject(
                        PLAN_POOL_HOOK_DENIED,
                        f"{label}: V4 pool {info.pool_id} is in deny_pools",
                    )
                gate_entry = allowed_hooks[hook_lower]
                extra_gas_total += gate_entry.extra_gas
                if gate_entry.gate:
                    needs_gate = True
            leg_tokens = {_currency_token(t) for t in info.tokens}
            if leg_tokens != pair:
                return _reject(
                    PLAN_NOT_TWO_LEG_LOOP, f"{label}: V4 currencies {sorted(leg_tokens)} != plan tokens {sorted(pair)}"
                )
        elif info.kind == "v3" and info.pool in algebra and not cfg.allow_algebra:
            return _reject(PLAN_POOL_TYPE_ALGEBRA, f"{label}: pool {info.pool} is Algebra-style (no replay evidence)")

    gas_limit += extra_gas_total

    # -- tokenBase transfer-tax gate ---------------------------------------------------------------
    if cfg.require_base_tax_clear:
        legs_for_tax = []
        for leg in (leg_a, leg_b):
            info = classify_leg(leg)
            legs_for_tax.append((info.kind, info.pool))
        tax_now = datetime.fromtimestamp(now if tax_now_unix is None else float(tax_now_unix), tz=timezone.utc)
        verdict = _tax_gate.check_base_token_tax(
            cfg.tax_cache, token_base, legs_for_tax, now_utc=tax_now,
            ttl_seconds=cfg.tax_ttl_seconds, tolerance_bps=cfg.tax_tolerance_bps,
        )
        if not verdict.ok:
            return _reject(verdict.code, verdict.detail)

    # -- minProfit (gross basis) ---------------------------------------------------------------------
    tax_cost_usd = float(o.get("tax_cost_usd") or 0.0)
    min_profit_raw, breakdown = compute_gross_min_profit(
        gas_limit_est=gas_limit,
        gas_price_wei=gas_price,
        eth_usd=eth,
        gas_buffer=cfg.gas_buffer,
        tax_cost_usd=tax_cost_usd,
        target_net_usd=cfg.target_net_usd,
        quote_token_usd=quote_usd,
        decimals=decimals,
    )
    if cfg.allowed_v4_hooks:
        breakdown["hook_extra_gas"] = extra_gas_total
    if min_profit_raw <= 0:
        return _reject(PLAN_BAD_INPUT, "computed minProfit <= 0 (would disable the on-chain profit floor)", **breakdown)

    gross_raw = o.get("quote_raw_gross_profit_quote_units")
    if gross_raw is not None:
        est_gross_raw = int(gross_raw)
    else:
        gross_usd = o.get("gross_profit_usd")
        est_gross_raw = int(Decimal(str(gross_usd)) / _dec(quote_usd) * (Decimal(10) ** decimals)) if gross_usd is not None else 0
    breakdown.update({"est_gross_raw": est_gross_raw, "min_profit_raw": min_profit_raw})
    if est_gross_raw < min_profit_raw:
        return _reject(
            PLAN_MIN_PROFIT_UNREACHABLE,
            f"estimated gross {est_gross_raw} < required minProfit {min_profit_raw} (raw tokenQuote units)",
            **breakdown,
        )

    # -- min effective excess check ------------------------------------------------------------------
    excess_bps = o.get("excess_bps")
    if cfg.min_effective_excess_bps > 0.0:
        if excess_bps is None or float(excess_bps) < float(cfg.min_effective_excess_bps):
            return _reject(
                PLAN_MIN_EFFECTIVE_EXCESS,
                f"excess_bps {excess_bps} < min_effective_excess_bps {cfg.min_effective_excess_bps}",
                **breakdown,
            )

    # -- residual margin calculation -----------------------------------------------------------------
    gas_cost_raw = (_dec(breakdown["gas_cost_usd_est"]) / _dec(quote_usd) * (Decimal(10) ** decimals))
    residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw) - gas_cost_raw
    if cfg.v2_guard_residual_gas == "once":
        residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw)
    residual_bps = float((residual_raw / _dec(amount_in)) * Decimal(10000))
    breakdown["residual_bps"] = residual_bps
    breakdown["residual_gas_mode"] = cfg.v2_guard_residual_gas

    residual_cap_bps: Optional[float] = None
    if cfg.v2_guard_residual_cap == "on" and cfg.v2_guard_band == "profit_band":
        if residual_bps <= 0.0:
            return _reject(
                PLAN_GUARD_RESIDUAL_NONPOSITIVE,
                f"residual margin {residual_bps:.4f} bps <= 0",
                **breakdown,
            )
        residual_cap_bps = residual_bps / 2.0
        breakdown["residual_cap_bps"] = residual_cap_bps

    # -- build + encode ------------------------------------------------------------------------------
    deadline = now + int(cfg.slack_seconds)
    try:
        plan = build_arb_plan(
            leg_a, leg_b, token_quote, token_base, direction, amount_in,
            est_net_profit_raw=min_profit_raw,
            target_l2_block=l2_head,
            deadline=deadline,
            max_block_slack=int(cfg.slack_blocks),
            min_profit_override=min_profit_raw,
        )
    except ArbPlanError as exc:
        return _reject(PLAN_BUILD_ERROR, str(exc), **breakdown)

    v2_fallback_exact = False
    v2_fallback_large_excess = False
    if cfg.executor_version == "v2":
        guard_status = o.get("guard_status")
        if guard_status is not None and str(guard_status).strip().upper() not in ("OK", ""):
            return _reject(PLAN_V2_GUARD_UNAVAILABLE, f"order guard_status is {guard_status!r} (expected 'OK')", **breakdown)
        guard_observed = o.get("guard_observed")
        if not guard_observed:
            return _reject(PLAN_V2_GUARD_UNAVAILABLE, "order has no guard_observed for v2 plan", **breakdown)

        if cfg.v2_guard_band == "profit_band":
            from tools.live.range_guard import is_valid_excess_bps
            if not is_valid_excess_bps(excess_bps):
                v2_fallback_exact = True
            else:
                ex_val = float(excess_bps)
                eff_a = cfg.v2_guard_adverse_frac * ex_val
                if residual_cap_bps is not None:
                    eff_a = min(eff_a, float(residual_cap_bps))
                if ex_val > cfg.v2_guard_band_max_excess_bps or (eff_a / 10000.0) > 0.10:
                    v2_fallback_large_excess = True

        try:
            guards = build_guards_for_plan(
                plan, guard_observed, algebra_pools=cfg.algebra_pools,
                guard_band_mode=cfg.v2_guard_band,
                adverse_frac=cfg.v2_guard_adverse_frac,
                favorable_bps=cfg.v2_guard_favorable_bps,
                excess_bps=excess_bps,
                max_excess_bps=cfg.v2_guard_band_max_excess_bps,
                residual_cap_bps=residual_cap_bps,
            )
        except Exception as exc:
            return _reject(PLAN_V2_GUARD_UNAVAILABLE, f"build_guards_for_plan failed: {exc}", **breakdown)
        if guards is None:
            return _reject(PLAN_V2_GUARD_UNAVAILABLE, "guards could not be built (missing observed or algebra pool)", **breakdown)
        try:
            calldata = encode_execute_arb_guarded(plan, guards)
        except Exception as exc:
            return _reject(PLAN_BUILD_ERROR, f"encode_execute_arb_guarded failed: {exc}", **breakdown)
        try:
            sim_calldata = encode_execute_arb_calldata(plan)
        except Exception as exc:
            return _reject(PLAN_BUILD_ERROR, f"encode_execute_arb_calldata failed: {exc}", **breakdown)

        # -- self-check through the INDEPENDENT decoder --------------------------------------------------
        try:
            decoded = decode_execute_arb_guarded_calldata(calldata)
        except ValueError as exc:
            return _reject(PLAN_SELF_CHECK_FAILED, f"calldata does not decode: {exc}", **breakdown)
        try:
            decoded_sim = decode_execute_arb_calldata(sim_calldata)
        except ValueError as exc:
            return _reject(PLAN_SELF_CHECK_FAILED, f"sim_calldata does not decode: {exc}", **breakdown)
        problems = []
        if decoded["selector"].lower() != EXECUTE_ARB_GUARDED_SELECTOR.lower():
            problems.append("selector")
        if decoded_sim["selector"].lower() != EXECUTE_ARB_SELECTOR.lower():
            problems.append("sim_selector")
        dec_plan = decoded
        if dec_plan["minProfit"] != min_profit_raw:
            problems.append("minProfit")
        if dec_plan["maxBlockNumber"] != l2_head + int(cfg.slack_blocks):
            problems.append("maxBlockNumber")
        if dec_plan["deadline"] != deadline:
            problems.append("deadline")
        if dec_plan["amountIn"] != amount_in:
            problems.append("amountIn")
        if dec_plan["direction"] != direction:
            problems.append("direction")
        if dec_plan["tokenQuote"].lower() != token_quote or dec_plan["tokenBase"].lower() != token_base:
            problems.append("tokens")
        if dec_plan["legA"].lower() != "0x" + leg_a.hex() or dec_plan["legB"].lower() != "0x" + leg_b.hex():
            problems.append("legs")
        if len(decoded["guards"]) != len(guards):
            problems.append("guards_len")
        # Ensure sim_calldata decodes to the exact same plan fields
        if decoded_sim["minProfit"] != min_profit_raw or decoded_sim["amountIn"] != amount_in:
            problems.append("sim_plan_mismatch")
        if decoded_sim["legA"].lower() != dec_plan["legA"].lower() or decoded_sim["legB"].lower() != dec_plan["legB"].lower():
            problems.append("sim_legs_mismatch")
        if problems:
            return _reject(PLAN_SELF_CHECK_FAILED, f"decoded calldata disagrees with the plan on {problems}", **breakdown)
    else:
        try:
            calldata = encode_execute_arb_calldata(plan)
        except ArbPlanError as exc:
            return _reject(PLAN_BUILD_ERROR, str(exc), **breakdown)
        sim_calldata = calldata

        # -- self-check through the INDEPENDENT decoder --------------------------------------------------
        try:
            decoded = decode_execute_arb_calldata(calldata)
        except ValueError as exc:
            return _reject(PLAN_SELF_CHECK_FAILED, f"calldata does not decode: {exc}", **breakdown)
        problems = []
        if decoded["selector"].lower() != EXECUTE_ARB_SELECTOR.lower():
            problems.append("selector")
        if decoded["minProfit"] != min_profit_raw:
            problems.append("minProfit")
        if decoded["maxBlockNumber"] != l2_head + int(cfg.slack_blocks):
            problems.append("maxBlockNumber")
        if decoded["deadline"] != deadline:
            problems.append("deadline")
        if decoded["amountIn"] != amount_in:
            problems.append("amountIn")
        if decoded["direction"] != direction:
            problems.append("direction")
        if decoded["tokenQuote"].lower() != token_quote or decoded["tokenBase"].lower() != token_base:
            problems.append("tokens")
        if decoded["legA"].lower() != "0x" + leg_a.hex() or decoded["legB"].lower() != "0x" + leg_b.hex():
            problems.append("legs")
        if problems:
            return _reject(PLAN_SELF_CHECK_FAILED, f"decoded calldata disagrees with the plan on {problems}", **breakdown)

    breakdown.update({
        "max_block_number": plan.max_block_number,
        "deadline": deadline,
        "l2_head_block": l2_head,
        "v2_guard_band_fallback_exact": v2_fallback_exact,
        "v2_guard_band_fallback_large_excess": v2_fallback_large_excess,
    })
    return LivePlanResult(
        ok=True, plan=plan, calldata=calldata, sim_calldata=sim_calldata, min_profit_raw=min_profit_raw,
        breakdown=breakdown, v2_guard_band_fallback_exact=v2_fallback_exact,
        v2_guard_band_fallback_large_excess=v2_fallback_large_excess,
        gas_limit=gas_limit, extra_gas=extra_gas_total, needs_gate=needs_gate,
    )


# ---------------------------------------------------------------------------
# Algebra pool discovery (offline, from the repo's own config + registry)
# ---------------------------------------------------------------------------
from tools.live.arbplan import load_algebra_pools  # noqa: F401

