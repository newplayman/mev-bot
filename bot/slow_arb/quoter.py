"""
bot/slow_arb/quoter.py -- Read-only Precision Quoting via State-Override eth_call.

Constructs:
- State-override injection of UniversalOpportunityQuoter.
- Calldata for quoteRoundtripUniversal.
- Conservative gas cost deduction for net profit calculation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from eth_abi import decode, encode
from eth_utils import to_checksum_address

# Canonical Robinhood Addresses
DEFAULT_QUOTER_OVERRIDE_ADDR = "0x0000000000000000000000000000000000009001"
POOL_MANAGER_V4 = "0x8366a39CC670B4001A1121B8F6A443A643e40951"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

# Selector: quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])
# keccak256("quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])")[:4]
SELECTOR_QUOTE_RT = "0xdfac877e"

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
    size_usd: float
    gross_profit_usd: float
    estimated_gas_used: int
    estimated_gas_cost_usd: float
    net_profit_usd: float
    is_positive: bool
    direction: int
    model_family_a: int
    model_family_b: int
    raw_result: Optional[RawQuoteResult] = None


class PrecisionQuoter:
    """Manages calldata construction and state override decoding for UniversalOpportunityQuoter."""

    def __init__(
        self,
        quoter_code_path: Path = BYTECODE_PATH,
        override_address: str = DEFAULT_QUOTER_OVERRIDE_ADDR,
        eth_price_usd: float = 2700.0,
        gas_price_gwei: float = 0.05,
    ) -> None:
        self.override_address = to_checksum_address(override_address)
        self.eth_price_usd = eth_price_usd
        self.gas_price_gwei = gas_price_gwei

        if quoter_code_path.exists():
            code_str = quoter_code_path.read_text(encoding="utf-8").strip()
            self.runtime_bytecode = code_str if code_str.startswith("0x") else f"0x{code_str}"
        else:
            self.runtime_bytecode = "0x"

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
        """Encodes quoteRoundtripUniversal calldata."""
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
        quote_decimals: int = 6,
        venue_a: str = "v3",
        venue_b: str = "v4",
    ) -> EvaluatedQuote:
        """Converts raw outputs to USD and deducts estimated gas cost."""
        scale = 10 ** quote_decimals
        size_usd = raw.size_raw / scale
        gross_profit_usd = raw.gross_profit_raw / scale

        # Estimate gas based on pool venue pair
        v_pair = {venue_a.lower(), venue_b.lower()}
        if "v4" in v_pair and "v3" in v_pair:
            est_gas = 175000
        elif "v3" in v_pair and "v2" in v_pair:
            est_gas = 135000
        elif "v3" in v_pair:
            est_gas = 145000
        else:
            est_gas = 160000

        # Cost: gas_used * gas_price_gwei * 1e-9 ETH * eth_price_usd
        gas_cost_usd = est_gas * (self.gas_price_gwei * 1e-9) * self.eth_price_usd
        # Conservative floor of at least $0.02 gas/execution buffer
        effective_gas_cost_usd = max(gas_cost_usd, 0.02)

        net_profit_usd = gross_profit_usd - effective_gas_cost_usd
        is_positive = net_profit_usd > 0.01  # > 1 cent minimum margin threshold

        return EvaluatedQuote(
            size_usd=size_usd,
            gross_profit_usd=gross_profit_usd,
            estimated_gas_used=est_gas,
            estimated_gas_cost_usd=effective_gas_cost_usd,
            net_profit_usd=net_profit_usd,
            is_positive=is_positive,
            direction=raw.direction,
            model_family_a=raw.model_family_a,
            model_family_b=raw.model_family_b,
            raw_result=raw,
        )
