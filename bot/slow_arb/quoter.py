"""
bot/slow_arb/quoter.py -- Read-only Precision Quoting via State-Override eth_call.

Constructs:
- State-override injection of UniversalOpportunityQuoter.
- Calldata for quoteRoundtripUniversal with dynamically generated Keccak selector.
- Strict token-native decimal accounting (USDG 6, WETH 18).
- Explicit gas estimation range and unknown USD net profit when real price is unavailable.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

# Canonical Robinhood Addresses
DEFAULT_QUOTER_OVERRIDE_ADDR = "0x0000000000000000000000000000000000009001"
POOL_MANAGER_V4 = "0x8366a39CC670B4001A1121B8F6A443A643e40951"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

CANONICAL_QUOTE_SIGNATURE = (
    "quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])"
)


def compute_keccak_selector(signature: str) -> str:
    """Computes standard 4-byte EVM selector dynamically via Keccak-256."""
    return "0x" + keccak(text=signature)[:4].hex()


# Dynamically generated canonical selector (must equal 0x2abd0d64)
SELECTOR_QUOTE_RT = compute_keccak_selector(CANONICAL_QUOTE_SIGNATURE)
assert SELECTOR_QUOTE_RT == "0x2abd0d64", f"Unexpected selector: {SELECTOR_QUOTE_RT}"

BYTECODE_PATH = Path(__file__).resolve().parent / "UniversalOpportunityQuoter.bin-runtime"


@dataclass
class RawQuoteResult:
    size_raw: int
    direction: int
    leg1_out: int
    leg2_out: int
    gross_profit_raw: int
    model_family_a: int
    model_family_b: int
    raw_hex_response: str


@dataclass
class EvaluatedQuote:
    quote_symbol: str
    size_token: float
    gross_profit_token: float
    estimated_gas_used_low: int
    estimated_gas_used_high: int
    gas_price_wei: Optional[int]
    gas_source: str
    model_net_native_low: Optional[float]
    model_net_native_high: Optional[float]
    model_net_profit_usd_low: Optional[float]
    model_net_profit_usd_high: Optional[float]
    valuation_source: str
    net_profit_status: str
    eligible: bool
    direction: int
    model_family_a: int
    model_family_b: int
    raw_result: Optional[RawQuoteResult] = None

    @property
    def is_positive(self) -> bool:
        """Legacy alias: positive means eligible, never gross-only."""
        return self.eligible

    @property
    def gross_positive(self) -> bool:
        return self.gross_profit_token > 0

    @property
    def model_positive(self) -> Optional[bool]:
        """Positive only when the full modeled cost interval is strictly profitable."""
        if self.quote_symbol == "WETH":
            return self.model_net_native_low > 0 if self.model_net_native_low is not None else None
        if self.quote_symbol == "USDG":
            return self.model_net_profit_usd_low > 0 if self.model_net_profit_usd_low is not None else None
        return None

    @property
    def eligible_status(self) -> str:
        return "UNKNOWN_COSTS_MODEL_ONLY" if self.gross_positive and not self.eligible else "NOT_ELIGIBLE"

    @property
    def net_profit_token(self) -> Optional[float]:
        return None

    @property
    def native_net_profit_token(self) -> Optional[float]:
        return None

    @property
    def net_profit_usd(self) -> Optional[float]:
        return None

    @property
    def size_usd(self) -> Optional[float]:
        return None

    @property
    def gross_profit_usd(self) -> Optional[float]:
        return None

    @property
    def estimated_gas_used(self) -> int:
        return (self.estimated_gas_used_low + self.estimated_gas_used_high) // 2


class PrecisionQuoter:
    """Manages calldata construction and state override decoding for UniversalOpportunityQuoter."""

    def __init__(
        self,
        quoter_code_path: Path = BYTECODE_PATH,
        override_address: str = DEFAULT_QUOTER_OVERRIDE_ADDR,
    ) -> None:
        self.override_address = to_checksum_address(override_address)

        if quoter_code_path.exists():
            code_str = quoter_code_path.read_text(encoding="utf-8").strip()
            self.runtime_bytecode = code_str if code_str.startswith("0x") else f"0x{code_str}"
            self.bytecode_hash = hashlib.sha256(self.runtime_bytecode.encode()).hexdigest()
        else:
            self.runtime_bytecode = "0x"
            self.bytecode_hash = "NOT_FOUND"

        # Verify selector against runtime bytecode
        self.verify_selector_in_bytecode(SELECTOR_QUOTE_RT)

    def verify_selector_in_bytecode(self, selector: str) -> bool:
        """Verifies that the selector exists in the deployed runtime bytecode."""
        sel_hex = selector[2:] if selector.startswith("0x") else selector
        if self.runtime_bytecode != "0x" and sel_hex.lower() not in self.runtime_bytecode.lower():
            raise RuntimeError(
                f"Selector verification failed: {selector} not found in runtime bytecode!"
            )
        return True

    def get_state_override(self) -> Dict[str, Any]:
        """Returns the eth_call stateOverride map."""
        return {
            self.override_address: {
                "code": self.runtime_bytecode
            }
        }

    def build_quote_calldata(
        self,
        pool_a: str,
        pool_a_keybytes: bytes,
        pool_b: str,
        pool_b_keybytes: bytes,
        token_quote: str,
        token_base: str,
        amounts_in: List[int],
    ) -> str:
        """Encodes quoteRoundtripUniversal calldata with dynamically generated selector."""
        c_pool_a = to_checksum_address(pool_a) if len(pool_a) == 42 else "0x0000000000000000000000000000000000000000"
        c_pool_b = to_checksum_address(pool_b) if len(pool_b) == 42 else "0x0000000000000000000000000000000000000000"
        c_tok_quote = to_checksum_address(token_quote)
        c_tok_base = to_checksum_address(token_base)

        encoded_args = encode(
            ["address", "bytes", "address", "bytes", "address", "address", "uint256[]"],
            [
                c_pool_a,
                pool_a_keybytes,
                c_pool_b,
                pool_b_keybytes,
                c_tok_quote,
                c_tok_base,
                amounts_in,
            ],
        )
        return SELECTOR_QUOTE_RT + encoded_args.hex()

    def decode_quote_response(self, hex_response: str) -> Optional[RawQuoteResult]:
        """Decodes the ABI return payload into RawQuoteResult."""
        if not hex_response or hex_response == "0x":
            return None
        data = bytes.fromhex(hex_response[2:] if hex_response.startswith("0x") else hex_response)
        if len(data) < 224:
            return None

        # (uint256 sizeUsdg, uint8 direction, uint256 leg1Out, uint256 leg2Out, int256 grossProfitUsdg, uint8 modelFamilyA, uint8 modelFamilyB)
        decoded = decode(
            ["uint256", "uint8", "uint256", "uint256", "int256", "uint8", "uint8"],
            data,
        )
        return RawQuoteResult(
            size_raw=decoded[0],
            direction=decoded[1],
            leg1_out=decoded[2],
            leg2_out=decoded[3],
            gross_profit_raw=decoded[4],
            model_family_a=decoded[5],
            model_family_b=decoded[6],
            raw_hex_response=hex_response,
        )

    def evaluate_quote(
        self,
        raw: RawQuoteResult,
        quote_symbol: str = "USDG",
        quote_decimals: int = 6,
        venue_a: str = "v3",
        venue_b: str = "v4",
        eth_price_usd: Optional[float] = None,
        eth_price_source: Optional[str] = None,
        usdg_price_usd: Optional[float] = None,
        usdg_price_source: Optional[str] = None,
        gas_price_wei: Optional[int] = None,
    ) -> EvaluatedQuote:
        """Keep gross token output separate from model-only costs and USD conversions."""
        scale = 10 ** quote_decimals
        size_token = raw.size_raw / scale
        gross_profit_token = raw.gross_profit_raw / scale

        v_pair = {venue_a.lower(), venue_b.lower()}
        if "v4" in v_pair and "v3" in v_pair:
            gas_low, gas_high = 150000, 200000
        elif "v3" in v_pair and "v2" in v_pair:
            gas_low, gas_high = 120000, 150000
        elif "v3" in v_pair:
            gas_low, gas_high = 130000, 160000
        else:
            gas_low, gas_high = 140000, 180000
        gas_tag = f"MODEL_GAS_USED_RANGE:{gas_low}-{gas_high}"

        native_low = native_high = None
        model_usd_low = model_usd_high = None
        valuation_source = "UNKNOWN"
        net_status = "UNKNOWN_GAS_USED_MODEL"
        if gas_price_wei is not None and gas_price_wei >= 0:
            gas_tag += f";RPC_ETH_GASPRICE_WEI:{gas_price_wei}"
            native_fee_high = gas_high * gas_price_wei / 10**18
            native_fee_low = gas_low * gas_price_wei / 10**18
            if quote_symbol == "WETH":
                native_low = gross_profit_token - native_fee_high
                native_high = gross_profit_token - native_fee_low
                valuation_source = "RPC_GASPRICE_PLUS_MODEL_GASUSED"
                net_status = "MODEL_NET_NATIVE_GASUSED_RANGE"
            elif quote_symbol == "USDG":
                if eth_price_usd is not None and usdg_price_usd is not None and eth_price_usd > 0 and usdg_price_usd > 0:
                    cost_low_usd = native_fee_low * eth_price_usd
                    cost_high_usd = native_fee_high * eth_price_usd
                    model_usd_low = (gross_profit_token * usdg_price_usd - cost_high_usd) / usdg_price_usd
                    model_usd_high = (gross_profit_token * usdg_price_usd - cost_low_usd) / usdg_price_usd
                    valuation_source = f"MODEL_USDG_USD:{usdg_price_source or 'UNSPECIFIED'};ETH_USD:{eth_price_source or 'UNSPECIFIED'}"
                    net_status = "MODEL_NET_USDG_PEG_AND_GASUSED_RANGE"
        elif quote_symbol == "WETH":
            valuation_source = "UNKNOWN_GASPRICE"
            net_status = "UNKNOWN_GASPRICE"
        elif quote_symbol == "USDG":
            valuation_source = "UNKNOWN_GASPRICE_OR_USD_PRICE"
            net_status = "UNKNOWN_GASPRICE_OR_USD_PRICE"

        return EvaluatedQuote(
            quote_symbol=quote_symbol,
            size_token=size_token,
            gross_profit_token=gross_profit_token,
            estimated_gas_used_low=gas_low,
            estimated_gas_used_high=gas_high,
            gas_price_wei=gas_price_wei,
            gas_source=gas_tag,
            model_net_native_low=native_low,
            model_net_native_high=native_high,
            model_net_profit_usd_low=model_usd_low,
            model_net_profit_usd_high=model_usd_high,
            valuation_source=valuation_source,
            net_profit_status=net_status,
            eligible=False,
            direction=raw.direction,
            model_family_a=raw.model_family_a,
            model_family_b=raw.model_family_b,
            raw_result=raw,
        )
