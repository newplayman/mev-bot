#!/usr/bin/env python3
"""
l1_lending.py:
Base 借贷协议（Aave v3, Moonwell, Compound v3, Seamless）清算归因核心引擎。
符合 SPEC L1_LENDING 规范：
- 逐笔归因（四分类：SELF_UPDATE, PRE_BLOCK, SAME_BLOCK_PUSH, IN_BLOCK_UNEXPLAINED, UNKNOWN）
- 健康度视图查询与 L-1 块前判定
- [L-1800, L-1] 二分查找首个可清算块与单调性检测
- 边跑边写与断点续跑 l1_rows.jsonl
- 公共端点轮询池与限速纪律，记录 rpc_log.jsonl
"""
import os
import sys
import json
import time
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from collections import deque

try:
    from eth_utils import keccak as _keccak
    def keccak256(data: bytes) -> bytes:
        return _keccak(data)
except ImportError:
    try:
        from Crypto.Hash import keccak as _keccak_mod
        def keccak256(data: bytes) -> bytes:
            k = _keccak_mod.new(digest_bits=256)
            k.update(data)
            return k.digest()
    except ImportError:
        raise RuntimeError("No keccak library available")

# 关键常量
ATLAS_ADDRESS = "0x583dcfef0d240dc80753f0f0b26513fee27d9b77".lower()

# 事件 topic0
TOPIC_LIQUIDATION_CALL = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286".lower()
TOPIC_LIQUIDATE_BORROW = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52".lower()
TOPIC_ABSORB_DEBT = "0x1547a878dc89ad3c367b6338b4be6a65a5dd74fb77ae044da1e8747ef1f4f62f".lower()
TOPIC_BUY_COLLATERAL = "0xacc7908974ffe49d43d586923a72de0b4b8670d0af63adf74645809a41112b35".lower()
TOPIC_ABSORB_COLLATERAL = "0x9850ab1af75177e4a9201c65a2cf7976d5d28e40ef63494b44366f86b2f9412e".lower()

# 价格更新类 topic0
TOPIC_ANSWER_UPDATED = "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f".lower()
TOPIC_DUAL_AGGREGATOR = "0x8d530b9ddc4b318d28fdd4c3a21fcfecece54c1a72a824f262985b99afef009b".lower()
TOPIC_NEW_TRANSMISSION = "0x" + keccak256(b"NewTransmission(uint32,int192,address,int192[],bytes,bytes32)").hex().lower()
TOPIC_NEW_ROUND = "0x" + keccak256(b"NewRound(uint256,address,uint256)").hex().lower()
TOPIC_ROUND_UPDATED = "0x" + keccak256(b"RoundUpdated(uint80,int256,uint256,uint256,uint80)").hex().lower()

PRICE_UPDATE_TOPICS = {
    TOPIC_ANSWER_UPDATED,
    TOPIC_DUAL_AGGREGATOR,
    TOPIC_NEW_TRANSMISSION,
    TOPIC_NEW_ROUND,
    TOPIC_ROUND_UPDATED
}

# 常见无关代币划转与授权
TOPIC_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower()
TOPIC_APPROVAL = "0x8c5be1e5eb7d874a75429ab4a39f57242d4d4205d2c2c49297c0a47fe201f171".lower()
TOPIC_WETH_DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c".lower()
TOPIC_WETH_WITHDRAWAL = "0x7f8797802032911f614741e75ec0021bb5de04cd156c64b9322b6855f80740f6".lower()
IGNORABLE_TOPICS = {TOPIC_TRANSFER, TOPIC_APPROVAL, TOPIC_WETH_DEPOSIT, TOPIC_WETH_WITHDRAWAL}

# 函数选择器
SEL_GET_USER_ACCOUNT_DATA = "bf92857c" # getUserAccountData(address)
SEL_GET_ACCOUNT_LIQUIDITY = "5ec88c79" # getAccountLiquidity(address)
SEL_IS_LIQUIDATABLE = "042e02cf"      # isLiquidatable(address)
SEL_GET_SOURCE_OF_ASSET = "92bf2be0"   # getSourceOfAsset(address)
SEL_GET_UNDERLYING_PRICE = "fc57d4df"  # getUnderlyingPrice(address)

def pad32_addr(addr: str) -> str:
    cleaned = addr.lower().replace("0x", "")
    return "0" * (64 - len(cleaned)) + cleaned

def decode_address(word: str) -> str:
    cleaned = word.replace("0x", "")
    return "0x" + cleaned[-40:].lower()

def decode_uint(word: str) -> int:
    return int(word.replace("0x", ""), 16)

# ---------------------------------------------------------
# 事件解码
# ---------------------------------------------------------
def decode_aave_liquidation_call(raw_log: dict) -> dict:
    topics = raw_log["topics"]
    data = raw_log["data"].replace("0x", "")
    col_asset = decode_address(topics[1])
    debt_asset = decode_address(topics[2])
    borrower = decode_address(topics[3])

    debt_to_cover = int(data[0:64], 16)
    liquidated_col_amount = int(data[64:128], 16)
    liquidator = decode_address(data[128:192])
    receive_atoken = bool(int(data[192:240] if len(data) >= 240 else data[192:256], 16))

    return {
        "collateral_asset": col_asset,
        "debt_asset": debt_asset,
        "borrower": borrower,
        "debt_to_cover": debt_to_cover,
        "collateral_amount": liquidated_col_amount,
        "liquidator": liquidator,
        "receive_atoken": receive_atoken
    }

def decode_moonwell_liquidate_borrow(raw_log: dict) -> dict:
    data = raw_log["data"].replace("0x", "")
    liquidator = decode_address(data[0:64])
    borrower = decode_address(data[64:128])
    repay_amount = int(data[128:192], 16)
    c_collateral = decode_address(data[192:256])
    seize_tokens = int(data[256:320], 16)

    return {
        "liquidator": liquidator,
        "borrower": borrower,
        "repay_amount": repay_amount,
        "collateral_ctoken": c_collateral,
        "seize_tokens": seize_tokens,
        "borrowed_ctoken": raw_log["address"].lower()
    }

def decode_compound_absorb_debt(raw_log: dict) -> dict:
    topics = raw_log["topics"]
    data = raw_log["data"].replace("0x", "")
    absorber = decode_address(topics[1])
    borrower = decode_address(topics[2])
    base_paid_out = int(data[0:64], 16)
    usd_value = int(data[64:128], 16)

    return {
        "absorber": absorber,
        "borrower": borrower,
        "base_paid_out": base_paid_out,
        "usd_value": usd_value,
        "comet": raw_log["address"].lower()
    }

# ---------------------------------------------------------
# 健康度解析
# ---------------------------------------------------------
def parse_aave_health_factor(raw_hex: str) -> tuple[float, bool]:
    if not raw_hex or len(raw_hex) < 66:
        return float("inf"), False
    raw = raw_hex.replace("0x", "")
    if len(raw) < 64 * 6:
        return float("inf"), False
    hf_word = raw[64*5:64*6]
    hf_wei = int(hf_word, 16)
    hf = hf_wei / 1e18
    is_liquidatable = (hf < 1.0)
    return hf, is_liquidatable

def parse_moonwell_liquidity(raw_hex: str) -> tuple[int, int, int, bool]:
    if not raw_hex or len(raw_hex) < 66:
        return 0, 0, 0, False
    raw = raw_hex.replace("0x", "")
    if len(raw) < 64 * 3:
        return 0, 0, 0, False
    err = int(raw[0:64], 16)
    liq = int(raw[64:128], 16)
    shortfall = int(raw[128:192], 16)
    is_liquidatable = (err == 0 and shortfall > 0)
    return err, liq, shortfall, is_liquidatable

def parse_compound_liquidatable(raw_hex: str) -> bool:
    if not raw_hex or len(raw_hex) < 66:
        return False
    val = int(raw_hex.replace("0x", "")[-64:], 16)
    return bool(val == 1)

# ---------------------------------------------------------
# 四分类逻辑
# ---------------------------------------------------------
def determine_trigger_class(
    tx_to: str,
    has_prior_oracle_logs: bool,
    has_prior_price_topic: bool,
    pre_block_liquidatable: bool,
    same_block_push_hit: bool,
    price_changed_in_l: bool,
    is_call_failed: bool = False
) -> tuple[str, str]:
    if is_call_failed:
        return "UNKNOWN", "RPC state call failed"

    # 1. SELF_UPDATE
    if tx_to and tx_to.lower() == ATLAS_ADDRESS:
        return "SELF_UPDATE", "Tx sent directly to FastLane Atlas SVR contract"
    if has_prior_oracle_logs or has_prior_price_topic:
        return "SELF_UPDATE", "Price update or oracle log in same tx prior to liquidation"

    # 2. PRE_BLOCK
    if pre_block_liquidatable:
        return "PRE_BLOCK", "Position already liquidatable at block L-1"

    # 3. SAME_BLOCK_PUSH
    if same_block_push_hit:
        return "SAME_BLOCK_PUSH", "Price feed log occurred earlier in block L with gap"

    # 4. IN_BLOCK_UNEXPLAINED
    if price_changed_in_l:
        return "IN_BLOCK_UNEXPLAINED", "Price changed in block L without explicit push tx"

    return "HEALTHY_PRICE_UNCHANGED", "Position healthy at L-1 and price unchanged in L"

# ---------------------------------------------------------
# 二分查找
# ---------------------------------------------------------
def bisection_find_window(L: int, is_liquidatable_fn) -> tuple[int, int, int, bool, list]:
    probes = []
    low = max(0, L - 1800)
    high = L - 1

    liq_low = is_liquidatable_fn(low)
    probes.append({"block": low, "is_liquidatable": liq_low})

    if liq_low:
        return low, L - low, L - low - 1, False, probes

    l_bound = low
    h_bound = high
    while l_bound < h_bound - 1:
        mid = (l_bound + h_bound) // 2
        is_liq = is_liquidatable_fn(mid)
        probes.append({"block": mid, "is_liquidatable": is_liq})
        if is_liq:
            h_bound = mid
        else:
            l_bound = mid

    sorted_probes = sorted(probes, key=lambda p: p["block"])
    seen_true = False
    non_monotonic = False
    for p in sorted_probes:
        if p["is_liquidatable"]:
            seen_true = True
        elif seen_true:
            non_monotonic = True
            break

    F = h_bound
    window_blocks = L - F
    winner_lag_blocks = max(0, window_blocks - 1)
    return F, window_blocks, winner_lag_blocks, non_monotonic, probes

# ---------------------------------------------------------
# 金额计算
# ---------------------------------------------------------
def compute_financials(
    seized_usd: float,
    repaid_usd: float,
    gas_used: int,
    effective_gas_price_wei: int,
    l1_fee_wei: int,
    eth_price_usd: float
) -> dict:
    gross_bonus_usd = max(0.0, seized_usd - repaid_usd)
    gas_fee_eth = (gas_used * effective_gas_price_wei + l1_fee_wei) / 1e18
    gas_usd = gas_fee_eth * eth_price_usd
    net_est_usd = gross_bonus_usd - gas_usd
    return {
        "gross_bonus_usd": round(gross_bonus_usd, 4),
        "gas_usd": round(gas_usd, 4),
        "net_est_usd": round(net_est_usd, 4)
    }

# ---------------------------------------------------------
# RPC 管理器
# ---------------------------------------------------------
class EndpointState:
    def __init__(self, url: str):
        self.url = url
        self.hostname = urllib.parse.urlparse(url).netloc
        self.banned = False
        self.backoff_until = 0.0
        self.current_backoff = 30.0
        self.total_requests = 0
        self.success_requests = 0
        self.count_429 = 0
        self.count_403 = 0
        self.request_times = deque()

    def is_available(self) -> bool:
        if self.banned:
            return False
        if time.time() < self.backoff_until:
            return False
        return True

    def record_429(self):
        self.count_429 += 1
        self.backoff_until = time.time() + self.current_backoff
        self.current_backoff = min(600.0, self.current_backoff * 2)

    def record_ban(self):
        self.banned = True
        self.count_403 += 1

    def wait_rate_limit(self, max_rps: int = 2):
        now = time.time()
        while self.request_times and self.request_times[0] < now - 1.0:
            self.request_times.popleft()
        if len(self.request_times) >= max_rps:
            sleep_needed = 1.0 - (now - self.request_times[0]) + 0.05
            if sleep_needed > 0:
                time.sleep(sleep_needed)
        self.request_times.append(time.time())

class RpcManager:
    def __init__(self, urls: list[str], max_budget: int = 60000, log_file: str = "rpc_log.jsonl"):
        self.endpoints = [EndpointState(u) for u in urls]
        self.max_budget = max_budget
        self.log_file = log_file
        self.total_budget_used = 0
        self.ep_index = 0
        self.log_fp = None
        if log_file:
            self.log_fp = open(log_file, "a", encoding="utf-8")

    def close(self):
        if self.log_fp:
            self.log_fp.close()
            self.log_fp = None

    def log_call(self, host: str, method: str, status: int, duration_ms: float):
        if self.log_fp:
            row = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "endpoint": host,
                "method": method,
                "status": status,
                "duration_ms": round(duration_ms, 2)
            }
            self.log_fp.write(json.dumps(row) + "\n")
            self.log_fp.flush()

    def call(self, method: str, params: list, timeout: int = 12):
        if self.total_budget_used >= self.max_budget:
            raise RuntimeError("RPC call budget exceeded limit of 60,000")

        for attempt in range(len(self.endpoints) * 3):
            ep = self.endpoints[self.ep_index % len(self.endpoints)]
            self.ep_index += 1

            if not ep.is_available():
                continue

            ep.wait_rate_limit(max_rps=2)
            payload = json.dumps({"jsonrpc": "2.0", "id": self.total_budget_used + 1, "method": method, "params": params}).encode()
            req = urllib.request.Request(ep.url, payload, headers={"User-Agent": "mev-research-l1/1.0", "Content-Type": "application/json"})

            t0 = time.time()
            self.total_budget_used += 1
            ep.total_requests += 1

            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = resp.read()
                    duration_ms = (time.time() - t0) * 1000
                    res = json.loads(data)
                    self.log_call(ep.hostname, method, resp.status, duration_ms)
                    if "result" in res:
                        ep.success_requests += 1
                        return res["result"]
                    elif "error" in res:
                        err = res["error"]
                        return {"_rpc_error": err}
            except urllib.error.HTTPError as e:
                duration_ms = (time.time() - t0) * 1000
                self.log_call(ep.hostname, method, e.code, duration_ms)
                if e.code == 429:
                    ep.record_429()
                elif e.code == 403 or (400 <= e.code < 500 and e.code != 429):
                    ep.record_ban()
                time.sleep(0.5)
            except Exception as e:
                duration_ms = (time.time() - t0) * 1000
                self.log_call(ep.hostname, method, 0, duration_ms)
                time.sleep(0.5)

        raise RuntimeError(f"All RPC endpoints failed for method {method}")
