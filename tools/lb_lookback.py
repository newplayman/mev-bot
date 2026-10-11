#!/usr/bin/env python3
"""
tools/lb_lookback.py

Core lookback analysis library and engine for C001-LB-LOOKBACK:
- sqrtPriceX96 to price conversion (handling token0/token1 decimals and multiplier)
- 6/7-word slot0 / Swap event decoding
- DST timezone handling (EDT vs EST)
- Metrics calculation (D, R, hit, G, N_c)
- NO_SIGNAL filtering (|D| < 5 bps)
"""
import math
import datetime as dt
from typing import Dict, Any, Optional, Tuple, Union

UNKNOWN = "UNKNOWN"
NO_SIGNAL = "NO_SIGNAL"

def get_eastern_offset_hours(dt_utc: dt.datetime) -> int:
    """
    Returns UTC offset in hours for US Eastern time.
    2026 US DST: starts second Sunday in March (2026-03-08),
    ends first Sunday in November (2026-11-01).
    EDT = UTC-4
    EST = UTC-5
    """
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=dt.timezone.utc)
    
    # 2026 DST transition: 2026-11-01 06:00:00 UTC (02:00 EDT -> 01:00 EST)
    dst_end_2026 = dt.datetime(2026, 11, 1, 6, 0, tzinfo=dt.timezone.utc)
    dst_start_2026 = dt.datetime(2026, 3, 8, 7, 0, tzinfo=dt.timezone.utc)
    
    if dst_start_2026 <= dt_utc < dst_end_2026:
        return -4 # EDT
    return -5 # EST

def decode_swap_log(log_data_hex: str) -> Dict[str, Any]:
    """
    Decodes Swap event data.
    Works for both Uniswap V3 (5 words data: amount0, amount1, sqrtPriceX96, liquidity, tick)
    and custom V3 factory (7 words data: amount0, amount1, sqrtPriceX96, liquidity, tick, fee/extra, ...).
    Returns dict with sqrtPriceX96, tick, liquidity, amount0, amount1.
    """
    if not isinstance(log_data_hex, str) or not log_data_hex.startswith("0x"):
        raise ValueError("Invalid hex data for Swap event")
    raw = bytes.fromhex(log_data_hex[2:])
    if len(raw) % 32 != 0:
        raise ValueError("Swap event data has partial word")
    n = len(raw) // 32
    if n < 5:
        raise ValueError(f"Swap event data has fewer than 5 words: {n}")
    
    words = [raw[i*32:(i+1)*32] for i in range(n)]
    
    # amount0 (int256)
    a0 = int.from_bytes(words[0], "big", signed=True)
    # amount1 (int256)
    a1 = int.from_bytes(words[1], "big", signed=True)
    # sqrtPriceX96 (uint160)
    sq = int.from_bytes(words[2], "big", signed=False)
    if sq <= 0:
        raise ValueError(f"sqrtPriceX96 must be positive, got {sq}")
    # liquidity (uint128)
    liq = int.from_bytes(words[3], "big", signed=False)
    # tick (int24)
    # In ABI encoding, int24 is right-aligned in 32 bytes and sign-extended
    t_val = int.from_bytes(words[4], "big", signed=True)
    
    return {
        "amount0": a0,
        "amount1": a1,
        "sqrtPriceX96": sq,
        "liquidity": liq,
        "tick": t_val,
        "word_count": n
    }

def convert_sqrt_price_to_prices(
    sqrtPriceX96: int,
    route: Dict[str, Any],
    multiplier: Union[float, str, int] = 1.0
) -> Tuple[float, float]:
    """
    Converts sqrtPriceX96 to:
    1) price_quote_per_token (USDG per token)
    2) price_quote_per_share (USDG per share = price_quote_per_token / multiplier)
    
    Decimals:
    p = (sqrtPriceX96 / 2^96)^2 * 10^(d0 - d1)
    where p is token1 per token0.
    If route['live_token1'] is stock asset: quote per token = 1 / p
    If route['live_token0'] is stock asset: quote per token = p
    """
    d0 = int(route["decimals0"])
    d1 = int(route["decimals1"])
    mult = float(multiplier)
    if mult <= 0:
        raise ValueError(f"Multiplier must be positive, got {mult}")
    
    sq = float(sqrtPriceX96)
    ratio = sq / (2.0 ** 96)
    p = (ratio ** 2) * (10.0 ** (d0 - d1))
    
    asset = route["asset"].lower()
    t0 = route["live_token0"].lower()
    t1 = route["live_token1"].lower()
    
    if t1 == asset:
        quote_per_token = 1.0 / p
    elif t0 == asset:
        quote_per_token = p
    else:
        raise ValueError(f"Asset {asset} does not match token0 {t0} or token1 {t1}")
        
    quote_per_share = quote_per_token / mult
    return quote_per_token, quote_per_share

def compute_lookback_metrics(
    token_px_share: Optional[float],
    perp_close_ts: Optional[float],
    perp_open_to: Optional[float],
    cost_bps: float = 20.0,
    no_signal_threshold_bps: float = 5.0
) -> Dict[str, Any]:
    """
    Computes D, R, hit, G, and N_c.
    - D = token_px(T_s) / perp_close(T_s) - 1
    - R = perp_open(T_o) / perp_close(T_s) - 1
    - |D| < no_signal_threshold_bps (0.0005) -> NO_SIGNAL
    - hit = sign(D) == sign(R)
    - G = sign(D) * R
    - N_c = G - c (where c = cost_bps / 10000)
    """
    if (
        token_px_share is None 
        or perp_close_ts is None 
        or perp_open_to is None
        or token_px_share <= 0 
        or perp_close_ts <= 0 
        or perp_open_to <= 0
    ):
        return {
            "D": UNKNOWN,
            "R": UNKNOWN,
            "signal": UNKNOWN,
            "hit": UNKNOWN,
            "G": UNKNOWN,
            "N_10": UNKNOWN,
            "N_20": UNKNOWN,
            "N_30": UNKNOWN,
        }
        
    D = (token_px_share / perp_close_ts) - 1.0
    R = (perp_open_to / perp_close_ts) - 1.0
    
    min_d = no_signal_threshold_bps / 10000.0
    if abs(D) < min_d:
        signal = NO_SIGNAL
        hit = NO_SIGNAL
        G = 0.0
        N_10 = 0.0
        N_20 = 0.0
        N_30 = 0.0
    else:
        sign_D = 1.0 if D > 0 else -1.0
        sign_R = 1.0 if R > 0 else (-1.0 if R < 0 else 0.0)
        signal = "LONG" if sign_D > 0 else "SHORT"
        hit = (sign_D == sign_R)
        G = sign_D * R
        N_10 = G - 0.0010
        N_20 = G - 0.0020
        N_30 = G - 0.0030
        
    return {
        "D": D,
        "R": R,
        "signal": signal,
        "hit": hit,
        "G": G,
        "N_10": N_10,
        "N_20": N_20,
        "N_30": N_30,
    }
