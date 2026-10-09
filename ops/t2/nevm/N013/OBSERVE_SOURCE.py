#!/usr/bin/env python3
import os
import sys
import json
import gzip
import time
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

CACHE_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n011_20261009t202959z"
os.makedirs(CACHE_DIR, exist_ok=True)

CHAINS = [
    {"slug": "solana", "name": "Solana", "symbol": "SOL"},
    {"slug": "sui", "name": "Sui", "symbol": "SUI"},
    {"slug": "xrpl", "name": "XRPL", "symbol": "XRPL"},
    {"slug": "starknet", "name": "Starknet", "symbol": "STRK"},
    {"slug": "stellar", "name": "Stellar", "symbol": "XLM"},
    {"slug": "sei", "name": "Sei", "symbol": "SEI"}
]

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def linear_percentile(data, p):
    # data is sorted list of floats
    if not data:
        return 0.0
    n = len(data)
    if n == 1:
        return data[0]
    # linear interpolation (numpy percentiles default method)
    # rank: 0 to n-1
    rank = (p / 100.0) * (n - 1)
    lower_idx = int(rank)
    upper_idx = min(lower_idx + 1, n - 1)
    weight = rank - lower_idx
    return data[lower_idx] * (1.0 - weight) + data[upper_idx] * weight

def fetch_and_process():
    # Today UTC fetch date
    now_utc = datetime.now(timezone.utc)
    fetch_day_str = now_utc.strftime("%Y-%m-%d")
    today_utc_start = datetime(now_utc.year, now_utc.month, now_utc.day, tzinfo=timezone.utc)
    today_ts = int(today_utc_start.timestamp())
    
    # 90 complete UTC days ending before actual fetch day (up to yesterday 23:59:59 UTC)
    # i.e., yesterday 00:00:00 down to 90 days ago
    end_date = today_utc_start - timedelta(days=1)
    start_date = end_date - timedelta(days=89)
    print(f"Fetch UTC: {now_utc.isoformat()}")
    print(f"Target 90-day window: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')} (inclusive)")

    results = []

    for chain_info in CHAINS:
        slug = chain_info["slug"]
        sym = chain_info["symbol"]
        print(f"\nProcessing {sym} ({slug})...")

        # 1. First probe summary/dexs URL as requested by prompt
        summary_url = f"https://api.llama.fi/summary/dexs/{slug}?dataType=dailyVolume"
        summary_err_resp = ""
        summary_status = None
        req = urllib.request.Request(summary_url, headers={"User-Agent": "Mozilla/5.0 (DefiLlama-N011-Research)"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                summary_status = resp.status
        except urllib.error.HTTPError as e:
            summary_status = e.code
            summary_err_resp = e.read().decode("utf-8", errors="replace")
        except Exception as e:
            summary_status = "EXCEPTION"
            summary_err_resp = str(e)
        
        print(f"  summary/dexs/{slug} -> HTTP {summary_status}: {summary_err_resp.strip()[:80]}")
        time.sleep(2.1) # rate limit <=0.5 rps

        # 2. Probe and fetch overview/dexs URL which contains totalDataChart
        overview_url = f"https://api.llama.fi/overview/dexs/{slug}?dataType=dailyVolume"
        fetch_utc_iso = datetime.now(timezone.utc).isoformat()
        req2 = urllib.request.Request(overview_url, headers={"User-Agent": "Mozilla/5.0 (DefiLlama-N011-Research)"})
        
        try:
            with urllib.request.urlopen(req2, timeout=20) as resp:
                raw_bytes = resp.read()
                http_status = resp.status
        except urllib.error.HTTPError as e:
            print(f"  HTTP Error {e.code} for {overview_url}")
            raw_bytes = e.read()
            http_status = e.code
        except Exception as e:
            print(f"  Exception for {overview_url}: {e}")
            raw_bytes = str(e).encode("utf-8")
            http_status = "EXCEPTION"

        time.sleep(2.1) # rate limit <=0.5 rps

        # Save raw and gzip
        raw_sha = sha256_bytes(raw_bytes)
        gz_bytes = gzip.compress(raw_bytes)
        gz_sha = sha256_bytes(gz_bytes)

        raw_filename = f"{sym.lower()}_defillama_dex_volume_raw.json"
        gz_filename = f"{sym.lower()}_defillama_dex_volume_raw.json.gz"
        raw_path = os.path.join(CACHE_DIR, raw_filename)
        gz_path = os.path.join(CACHE_DIR, gz_filename)

        with open(raw_path, "wb") as f:
            f.write(raw_bytes)
        with open(gz_path, "wb") as f:
            f.write(gz_bytes)

        if http_status != 200:
            print(f"  Failed with status {http_status}")
            results.append({
                "chain": sym,
                "slug": slug,
                "status": f"ERROR_HTTP_{http_status}",
                "error": raw_bytes.decode('utf-8', errors='replace')[:200]
            })
            continue

        data = json.loads(raw_bytes.decode("utf-8"))
        returned_chain = data.get("chain", "")
        total_data_chart = data.get("totalDataChart", [])
        print(f"  overview/dexs returned chain: {returned_chain}, totalDataChart points: {len(total_data_chart)}")

        # Parse totalDataChart
        # Format is [[timestamp, daily_volume_usd], ...]
        # Filter strictly for complete UTC days in [start_date, end_date]
        # Incomplete today (timestamp >= today_ts) must be excluded!
        daily_records = {}
        duplicates = []
        for pt in total_data_chart:
            ts = pt[0]
            vol = float(pt[1])
            # convert to UTC date
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            date_str = dt.strftime("%Y-%m-%d")
            
            # exclude incomplete today or future
            if dt >= today_utc_start:
                continue
            
            if date_str in daily_records:
                duplicates.append((date_str, ts, vol))
            daily_records[date_str] = (ts, vol)

        # Collect exact 90-day window
        window_days = []
        cur = start_date
        while cur <= end_date:
            window_days.append(cur.strftime("%Y-%m-%d"))
            cur += timedelta(days=1)

        collected_90 = []
        missing_days = []
        for d in window_days:
            if d in daily_records:
                collected_90.append({
                    "date": d,
                    "timestamp": daily_records[d][0],
                    "volume_usd": daily_records[d][1]
                })
            else:
                missing_days.append(d)

        vols = [x["volume_usd"] for x in collected_90]
        n_points = len(vols)
        print(f"  90-day window: collected={n_points}, missing={len(missing_days)}, duplicates={len(duplicates)}")

        # Save extracted 90-day window file
        clean_90_filename = f"{sym.lower()}_dex_volume_90d_clean.json"
        clean_90_path = os.path.join(CACHE_DIR, clean_90_filename)
        with open(clean_90_path, "w") as f:
            json.dump({
                "chain": sym,
                "slug": slug,
                "returned_chain_identity": returned_chain,
                "fetch_utc": fetch_utc_iso,
                "window_start": window_days[0],
                "window_end": window_days[-1],
                "n_points": n_points,
                "missing_days": missing_days,
                "duplicates": duplicates,
                "records": collected_90
            }, f, indent=2)

        # Compute statistics
        if n_points > 0:
            sorted_vols = sorted(vols)
            # median (50th percentile)
            med = linear_percentile(sorted_vols, 50)
            # p90 (90th percentile)
            p90 = linear_percentile(sorted_vols, 90)
            # peak
            peak_val = -1.0
            peak_day = None
            for rec in collected_90:
                if rec["volume_usd"] > peak_val:
                    peak_val = rec["volume_usd"]
                    peak_day = rec["date"]
            
            if med == 0:
                peak_to_median = "DEGENERATE"
                p90_to_median = "DEGENERATE"
            else:
                peak_to_median = round(peak_val / med, 4)
                p90_to_median = round(p90 / med, 4)
        else:
            med = "UNKNOWN"
            p90 = "UNKNOWN"
            peak_val = "UNKNOWN"
            peak_day = "UNKNOWN"
            peak_to_median = "UNKNOWN"
            p90_to_median = "UNKNOWN"

        row_res = {
            "chain": sym,
            "slug": slug,
            "returned_identity": returned_chain,
            "fetch_utc": fetch_utc_iso,
            "summary_endpoint": {
                "url": summary_url,
                "http_status": summary_status,
                "response": summary_err_resp.strip()
            },
            "overview_endpoint": {
                "url": overview_url,
                "http_status": http_status,
                "raw_sha256": raw_sha,
                "gz_sha256": gz_sha,
                "raw_file": raw_path,
                "gz_file": gz_path,
                "clean_90d_file": clean_90_path
            },
            "window_start": window_days[0],
            "window_end": window_days[-1],
            "target_days": len(window_days),
            "actual_days_count": n_points,
            "missing_days": missing_days,
            "duplicates_count": len(duplicates),
            "units": "USD",
            "median_usd": med,
            "p90_usd": p90,
            "peak_usd": peak_val,
            "peak_day": peak_day,
            "peak_to_median": peak_to_median,
            "p90_to_median": p90_to_median,
            "quantile_convention": "linear_interpolation"
        }
        results.append(row_res)

    out_file = os.path.join(CACHE_DIR, "n011_defillama_6chain_summary.json")
    with open(out_file, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nAll done! Output written to {out_file}")

if __name__ == "__main__":
    fetch_and_process()
