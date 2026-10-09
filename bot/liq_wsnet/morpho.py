"""Read-only raw Morpho Blue position and gas/ETH quote providers."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from Crypto.Hash import keccak

from .intent import IRM, ORACLE, USDG, WSNET
from .rpc import ReadOnlyRpc, RpcError

MORPHO_BLUE = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
ZERO32 = "0x" + "00" * 32


def selector(signature: str) -> str:
    digest = keccak.new(digest_bits=256, data=signature.encode()).digest()
    return "0x" + digest[:4].hex()


def _word(value: int) -> str:
    return f"{value:064x}"


def _address_word(value: str) -> str:
    if not isinstance(value, str) or len(value) != 42 or not value.startswith("0x"):
        raise ValueError("invalid address")
    return value[2:].lower().rjust(64, "0")


def _decode_words(data: str, count: int) -> list[int]:
    if not data.startswith("0x") or len(data) < 2 + count * 64:
        raise RpcError("short ABI response")
    try:
        return [int(data[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(count)]
    except ValueError as exc:
        raise RpcError("malformed ABI response") from exc


def _word_address(word: int) -> str:
    return "0x" + f"{word:064x}"[-40:]


class MorphoReadProvider:
    def __init__(self, rpc: ReadOnlyRpc, morpho_address: str = MORPHO_BLUE):
        self.rpc = rpc
        self.morpho_address = morpho_address

    def position(self, market_id: str, borrower: str,
                 snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        if not isinstance(market_id, str) or len(market_id) != 66 or not market_id.startswith("0x"):
            raise ValueError("market must be a bytes32 Morpho market id")
        int(market_id[2:], 16)
        borrower_word = _address_word(borrower)
        snap = snapshot or self.rpc.snapshot()
        market_raw = self.rpc.call(self.morpho_address,
            selector("idToMarketParams(bytes32)") + market_id[2:].lower(), snap["block_ref"])
        market_words = _decode_words(market_raw, 5)
        params = {"loan_token": _word_address(market_words[0]),
                  "collateral_token": _word_address(market_words[1]),
                  "oracle": _word_address(market_words[2]),
                  "irm": _word_address(market_words[3]), "lltv": market_words[4]}
        expected = (USDG.lower(), WSNET.lower(), ORACLE.lower(), IRM.lower())
        actual = (params["loan_token"], params["collateral_token"],
                  params["oracle"], params["irm"])
        if actual != expected or params["lltv"] not in {625000000000000000, 385000000000000000}:
            raise RpcError("market parameters are not an approved wsNET/USDG market")
        pos_data = (selector("position(bytes32,address)") + market_id[2:].lower()
                    + borrower_word)
        pos_raw = self.rpc.call(self.morpho_address, pos_data, snap["block_ref"])
        supply_shares, borrow_shares, collateral = _decode_words(pos_raw, 3)
        if borrow_shares <= 0 or collateral <= 0:
            raise RpcError("position has no borrow shares or collateral")
        return {"market_params": params, "supply_shares_raw": supply_shares,
                "borrow_shares_raw": borrow_shares, "collateral_assets_raw": collateral,
                **snap, "provenance": "morpho_position_eth_call_blockhash",
                "rpc_calls": self.rpc.request_count}


class GasEthQuoteProvider:
    def __init__(self, rpc: ReadOnlyRpc, uniswap_v3_factory: str,
                 weth_address: str, fee_tier: int = 100,
                 max_age_seconds: float = 60.0, host_clock: Any = None):
        self.rpc = rpc
        self.uniswap_v3_factory = uniswap_v3_factory
        self.weth_address = weth_address.lower()
        self.fee_tier = fee_tier
        self.max_age_seconds = max_age_seconds
        self.host_clock = host_clock

    def quote(self, gas_limit: int, snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        if gas_limit <= 0:
            raise ValueError("gas limit must be positive")
        host_now = self.host_clock() if self.host_clock else __import__("time").time()
        snap = snapshot or self.rpc.snapshot()
        if host_now - snap["block_timestamp"] < -2 or host_now - snap["block_timestamp"] > self.max_age_seconds:
            raise RpcError("block timestamp is stale for gas/USD quote")
        gas_price = self.rpc.gas_price()
        get_pool_data = (selector("getPool(address,address,uint24)")
                         + _address_word(self.weth_address) + _address_word(USDG)
                         + _word(self.fee_tier))
        pool_result = self.rpc.call(self.uniswap_v3_factory, get_pool_data, snap["block_ref"])
        pool_words = _decode_words(pool_result, 1)
        pool = _word_address(pool_words[0])
        if pool == "0x" + "00" * 20:
            raise RpcError("configured Uniswap V3 factory has no WETH/USDG pool at fee tier")
        code = self.rpc.request("eth_getCode", [pool, snap["block_ref"]])
        if not isinstance(code, str) or len(code) <= 2:
            raise RpcError("configured WETH/USDG pool has no code at quote block")
        token0 = _word_address(_decode_words(self.rpc.call(pool,
                                selector("token0()"), snap["block_ref"]), 1)[0])
        token1 = _word_address(_decode_words(self.rpc.call(pool,
                                selector("token1()"), snap["block_ref"]), 1)[0])
        expected_tokens = (self.weth_address, USDG.lower())
        if (token0, token1) != expected_tokens:
            raise RpcError("configured price pool is not the verified WETH/USDG token order")
        sqrt_price_x96 = _decode_words(self.rpc.call(pool,
            "0x3850c7bd", snap["block_ref"]), 7)[0]
        if sqrt_price_x96 <= 0:
            raise RpcError("WETH/USDG slot0 returned no usable price")
        # token0 is 18-decimal WETH and token1 is 6-decimal USDG.
        eth_usdg = (Decimal(sqrt_price_x96) ** 2 / Decimal(2**192)) * Decimal(10**12)
        worst_usdg = (Decimal(gas_limit * gas_price) / Decimal(10**18)) * eth_usdg * Decimal("1.20")
        if worst_usdg <= 0:
            raise RpcError("worst-case gas cost is unknown")
        return {"gas_limit": gas_limit, "gas_price_wei": gas_price,
                "eth_usdg_per_weth": str(eth_usdg), "worst_case_gas_usdg": str(worst_usdg),
                "quote_timestamp": snap["block_timestamp"],
                "quote_source": "eth_gasPrice+uniswap_v3_WETH_USDG_slot0",
                "quote_unit": "USDG;USDG_USD_parity_unknown",
                "real_usd_cost_status": "UNKNOWN",
                "price_pool": pool, "pool_fee_tier": self.fee_tier,
                "eth_usdg_price": str(eth_usdg), **snap,
                "rpc_calls": self.rpc.request_count}
