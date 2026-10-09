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
    estimated_gas_used: int
    gas_source: str
    net_profit_token: float
    net_profit_usd: Optional[float]
    net_profit_status: str
    is_positive: bool
    direction: int
    model_family_a: int
    model_family_b: int
    raw_result: Optional[RawQuoteResult] = None

    # Backward compatibility properties
    @property
    def size_usd(self) -> float:
        if self.quote_symbol == "USDG":
            return self.size_token
        elif self.net_profit_usd is not None and self.gross_profit_token > 0:
            return self.size_token * (self.net_profit_usd / max(self.gross_profit_token, 1e-12))
        return self.size_token

    @property
    def gross_profit_usd(self) -> float:
        if self.quote_symbol == "USDG":
            return self.gross_profit_token
        return self.net_profit_usd if self.net_profit_usd is not None else 0.0

    @property
    def estimated_gas_cost_usd(self) -> float:
        return 0.02  # nominal floor reference, marked in gas_source


class PrecisionQuoter:
    """Manages calldata construction and state override decoding for UniversalOpportunityQuoter."""

    def __init__(
        self,
        quoter_code_path: Path = BYTECODE_PATH,
        override_address: str = DEFAULT_QUOTER_OVERRIDE_ADDR,
        eth_price_usd: Optional[float] = None,
        eth_price_source: str = "UNAVAILABLE",
        gas_price_gwei: Optional[float] = None,
    ) -> None:
        self.override_address = to_checksum_address(override_address)
        self.eth_price_usd = eth_price_usd
        self.eth_price_source = eth_price_source
        self.gas_price_gwei = gas_price_gwei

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
    ) -> EvaluatedQuote:
        """
        Converts raw outputs to token units.
        If real ETH price with block hash is unavailable, net_profit_usd is strictly None / UNKNOWN.
        Gas is marked as model range unless real estimate is injected.
        """
        scale = 10 ** quote_decimals
        size_token = raw.size_raw / scale
        gross_profit_token = raw.gross_profit_raw / scale

        # Gas model range estimation based on venue combination
        v_pair = {venue_a.lower(), venue_b.lower()}
        if "v4" in v_pair and "v3" in v_pair:
            est_gas = 175000
            gas_model_tag = "OFFLINE_MODEL_RANGE:150k-200k"
        elif "v3" in v_pair and "v2" in v_pair:
            est_gas = 135000
            gas_model_tag = "OFFLINE_MODEL_RANGE:120k-150k"
        elif "v3" in v_pair:
            est_gas = 145000
            gas_model_tag = "OFFLINE_MODEL_RANGE:130k-160k"
        else:
            est_gas = 160000
            gas_model_tag = "OFFLINE_MODEL_RANGE:140k-180k"

        # Gas cost deduction
        # In offline shadow mode without real gas price oracle, we do not fake net USD.
        effective_eth_price = eth_price_usd if eth_price_usd is not None else self.eth_price_usd
        effective_price_source = eth_price_source if eth_price_source is not None else self.eth_price_source

        # Native token profitability
        if quote_symbol == "WETH":
            # For WETH, gas is directly in ETH (18 decimals).
            # Model gas cost in ETH = est_gas * gas_price_gwei * 1e-9 (if provided) or approximate 0.000008 ETH
            gas_eth = est_gas * (self.gas_price_gwei * 1e-9) if self.gas_price_gwei else 0.000008
            net_profit_token = gross_profit_token - gas_eth
            is_positive = net_profit_token > 0

            if effective_eth_price is not None and effective_price_source != "UNAVAILABLE":
                net_profit_usd = net_profit_token * effective_eth_price
                net_status = f"REAL_PRICE_CONVERTED:{effective_price_source}"
            else:
                net_profit_usd = None
                net_status = "UNKNOWN_NO_REAL_PRICE"
        elif quote_symbol == "USDG":
            # USDG (6 decimals) is a 1:1 USD-pegged stablecoin.
            # Gas cost in USD requires ETH price. Without real ETH price, we cannot assert true net USD.
            net_profit_token = gross_profit_token  # nominal USDG before gas
            if effective_eth_price is not None and effective_price_source != "UNAVAILABLE":
                gas_usd = est_gas * (self.gas_price_gwei or 0.05) * 1e-9 * effective_eth_price
                net_profit_usd = gross_profit_token - max(gas_usd, 0.02)
                net_profit_token = net_profit_usd
                net_status = f"REAL_PRICE_CONVERTED:{effective_price_source}"
                is_positive = net_profit_usd > 0.01
            else:
                # In absence of real ETH price, mark net USD as UNKNOWN
                net_profit_usd = None
                net_status = "UNKNOWN_NO_REAL_PRICE"
                # Positive in gross token terms (> 0.01 USDG)
                is_positive = gross_profit_token > 0.02
        else:
            net_profit_token = gross_profit_token
            net_profit_usd = None
            net_status = "UNKNOWN_TOKEN_TYPE"
            is_positive = gross_profit_token > 0

        return EvaluatedQuote(
            quote_symbol=quote_symbol,
            size_token=size_token,
            gross_profit_token=gross_profit_token,
            estimated_gas_used=est_gas,
            gas_source=gas_model_tag,
            net_profit_token=net_profit_token,
            net_profit_usd=net_profit_usd,
            net_profit_status=net_status,
            is_positive=is_positive,
            direction=raw.direction,
            model_family_a=raw.model_family_a,
            model_family_b=raw.model_family_b,
            raw_result=raw,
        )
