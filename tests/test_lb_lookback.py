import pytest
import datetime as dt
from tools.lb_lookback import (
    decode_swap_log,
    convert_sqrt_price_to_prices,
    compute_lookback_metrics,
    get_eastern_offset_hours,
    NO_SIGNAL,
    UNKNOWN,
)

def test_dst_conversion():
    # July 2026 -> EDT (UTC-4)
    t_july = dt.datetime(2026, 7, 15, 12, 0, tzinfo=dt.timezone.utc)
    assert get_eastern_offset_hours(t_july) == -4
    
    # October 2026 -> EDT (UTC-4)
    t_oct = dt.datetime(2026, 10, 15, 12, 0, tzinfo=dt.timezone.utc)
    assert get_eastern_offset_hours(t_oct) == -4
    
    # November 5, 2026 -> EST (UTC-5)
    t_nov = dt.datetime(2026, 11, 5, 12, 0, tzinfo=dt.timezone.utc)
    assert get_eastern_offset_hours(t_nov) == -5

def test_decode_swap_log_5_words_and_7_words():
    # 5 words Uniswap V3 Swap event
    w0 = (100).to_bytes(32, "big", signed=True).hex()
    w1 = (-200).to_bytes(32, "big", signed=True).hex()
    w2 = (5215394014011219926573994971115444).to_bytes(32, "big").hex()
    w3 = (1000).to_bytes(32, "big").hex()
    w4 = (221906).to_bytes(32, "big", signed=True).hex()
    
    data_5 = "0x" + w0 + w1 + w2 + w3 + w4
    res_5 = decode_swap_log(data_5)
    assert res_5["word_count"] == 5
    assert res_5["amount0"] == 100
    assert res_5["amount1"] == -200
    assert res_5["sqrtPriceX96"] == 5215394014011219926573994971115444
    assert res_5["tick"] == 221906

    # 7 words custom V3 Swap event
    w5 = (0).to_bytes(32, "big").hex()
    w6 = (999).to_bytes(32, "big").hex()
    data_7 = data_5 + w5 + w6
    res_7 = decode_swap_log(data_7)
    assert res_7["word_count"] == 7
    assert res_7["sqrtPriceX96"] == 5215394014011219926573994971115444
    assert res_7["tick"] == 221906

def test_convert_sqrt_price_with_multiplier():
    # NVDA route: token0 is USDG (6 decimals), token1 is stock asset (18 decimals)
    route_nvda = {
        "decimals0": 6,
        "decimals1": 18,
        "asset": "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec",
        "live_token0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "live_token1": "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec",
    }
    # sqrtPriceX96 = 5215394014011219926573994971115444
    sq = 5215394014011219926573994971115444
    mult = 1.000775159164630595
    token_px, share_px = convert_sqrt_price_to_prices(sq, route_nvda, multiplier=mult)
    
    assert abs(token_px - 230.772959) < 1e-3
    assert abs(share_px - 230.594212) < 1e-3
    assert abs(share_px - (token_px / mult)) < 1e-9

    # Reversed route: token0 is stock asset (18), token1 is USDG (6) - SPCX
    route_spcx = {
        "decimals0": 18,
        "decimals1": 6,
        "asset": "0x4a0e65a3eccec6dbe60ae065f2e7bb85fae35eea",
        "live_token0": "0x4a0e65a3eccec6dbe60ae065f2e7bb85fae35eea",
        "live_token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    }
    sq_spcx = 1013152776608799388337144
    token_px_s, share_px_s = convert_sqrt_price_to_prices(sq_spcx, route_spcx, multiplier=1.0)
    assert abs(token_px_s - 163.5274) < 1e-2
    assert token_px_s == share_px_s

def test_metrics_no_signal_threshold():
    # D < 5 bps (0.0005) -> NO_SIGNAL
    res_nosig = compute_lookback_metrics(token_px_share=100.02, perp_close_ts=100.00, perp_open_to=102.00)
    assert res_nosig["signal"] == NO_SIGNAL
    assert res_nosig["hit"] == NO_SIGNAL
    assert res_nosig["G"] == 0.0

def test_metrics_hit_and_returns():
    # Long signal (D > 5 bps) and R > 0 -> hit = True
    # D = 102/100 - 1 = +2%
    # R = 105/100 - 1 = +5%
    res_long = compute_lookback_metrics(token_px_share=102.0, perp_close_ts=100.0, perp_open_to=105.0)
    assert res_long["signal"] == "LONG"
    assert res_long["hit"] is True
    assert pytest.approx(res_long["G"], 1e-6) == 0.05
    assert pytest.approx(res_long["N_10"], 1e-6) == 0.049
    assert pytest.approx(res_long["N_20"], 1e-6) == 0.048
    assert pytest.approx(res_long["N_30"], 1e-6) == 0.047

    # Short signal (D < -5 bps) and R < 0 -> hit = True
    # D = 98/100 - 1 = -2%
    # R = 95/100 - 1 = -5%
    res_short = compute_lookback_metrics(token_px_share=98.0, perp_close_ts=100.0, perp_open_to=95.0)
    assert res_short["signal"] == "SHORT"
    assert res_short["hit"] is True
    assert pytest.approx(res_short["G"], 1e-6) == 0.05

    # Miss: Long signal but R < 0
    res_miss = compute_lookback_metrics(token_px_share=102.0, perp_close_ts=100.0, perp_open_to=95.0)
    assert res_miss["signal"] == "LONG"
    assert res_miss["hit"] is False
    assert pytest.approx(res_miss["G"], 1e-6) == -0.05

def test_metrics_unknown_handling():
    res = compute_lookback_metrics(token_px_share=None, perp_close_ts=100.0, perp_open_to=105.0)
    assert res["signal"] == UNKNOWN
    assert res["hit"] == UNKNOWN
