"""Base S0 Scheme (a) Aggregator Trigger Evaluation Module.

Offline-first, fail-closed evaluation of Morpho Blue liquidation opportunities
triggered by Chainlink Aggregator AnswerUpdated events on Base mainnet.

Performs:
1. Oracle -> Underlying Chainlink Aggregator resolution (penetrating proxy).
2. AnswerUpdated event decoding (current price, roundId, updatedAt).
3. Health factor (HF) recalculation at block B and B+1 using Morpho integer arithmetic.
4. Fail-closed handling for non-Chainlink oracles (marked strictly as UNKNOWN).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple, Union

# Morpho Blue fixed constants
WAD = 10**18
ORACLE_PRICE_SCALE = 10**36
VIRTUAL_SHARES = 10**6
VIRTUAL_ASSETS = 1

# Standard event signatures
ANSWER_UPDATED_TOPIC = "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f"
LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

# Oracle types
ORACLE_TYPE_CHAINLINK = "morpho_chainlink_v2"
ORACLE_TYPE_UNKNOWN = "UNKNOWN"

class MarketOracleResolver:
    """Resolves Morpho market oracle parameters to underlying Chainlink aggregator addresses."""

    # Pre-verified registry of market oracle resolutions on Base
    REGISTRY: dict[str, dict[str, Any]] = {
        "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109": {
            "market_name": "cbXRP/USDC",
            "collateral_symbol": "cbXRP",
            "collateral_decimals": 6,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0x031b2EFC8d70042Ac8d9f5c793c4149eC4b60fdE",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "XRP / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0x9f0c1dd78c4cbdf5b9cf923a549a201edc676d34",
                    "underlying_aggregator": "0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4",
                    "decimals": 8,
                }
            ],
            "feed_addresses": {
                "0x9f0c1dd78c4cbdf5b9cf923a549a201edc676d34".lower(),
                "0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4".lower(),
            },
        },
        "0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda": {
            "market_name": "WETH/USDC",
            "collateral_symbol": "WETH",
            "collateral_decimals": 18,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0xFEa2D58cEfCb9fcb597723c6bAE66fFE4193aFE4",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "ETH / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0x71041dddad3595f9ced3dccfbe3d1f4b0a16bb70",
                    "underlying_aggregator": "0x05c84a58fe042275b37db038baacd15f410c7bb0",
                    "decimals": 8,
                },
                {
                    "description": "USDC / USD",
                    "role": "quote_feed_1",
                    "proxy_address": "0x7e860098f58bbfc8648a4311b374b1d669a2bc6b",
                    "underlying_aggregator": "0x68be4c50235205ede361ac8244b1ee221cdda5e2",
                    "decimals": 8,
                },
            ],
            "feed_addresses": {
                "0x71041dddad3595f9ced3dccfbe3d1f4b0a16bb70".lower(),
                "0x05c84a58fe042275b37db038baacd15f410c7bb0".lower(),
                "0x7e860098f58bbfc8648a4311b374b1d669a2bc6b".lower(),
                "0x68be4c50235205ede361ac8244b1ee221cdda5e2".lower(),
            },
        },
        "0x7dc02ff6c536b1d49d7fba770438d79f5bd1f1c78884629b7d1aaee19675782b": {
            "market_name": "SOL/USDC",
            "collateral_symbol": "SOL",
            "collateral_decimals": 9,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0xE9725430f3A72611ac72EdDc650625bce4F45DC7",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "SOL / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0x975043adbb80fc32276cbf9bbcfd4a601a12462d",
                    "underlying_aggregator": "0x57b823541ab83ecdcd0b25a23d8fd572764d4ad9",
                    "decimals": 8,
                }
            ],
            "feed_addresses": {
                "0x975043adbb80fc32276cbf9bbcfd4a601a12462d".lower(),
                "0x57b823541ab83ecdcd0b25a23d8fd572764d4ad9".lower(),
            },
        },
        "0x0ca10126f6c94cbd9cf0a48cc9516ae5e3dec5aa68303e6d988ee37c5149bf0d": {
            "market_name": "cbETH/USDC",
            "collateral_symbol": "cbETH",
            "collateral_decimals": 18,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0x97FF9CbD7E77348b2B8FfBB883bF29452aD18295",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "CBETH / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0xd7818272b9e248357d13057aab0b417af31e817d",
                    "underlying_aggregator": "0x71e021bc2e8a709b72ac7b6036e5b2bf30f263d0",
                    "decimals": 8,
                }
            ],
            "feed_addresses": {
                "0xd7818272b9e248357d13057aab0b417af31e817d".lower(),
                "0x71e021bc2e8a709b72ac7b6036e5b2bf30f263d0".lower(),
            },
        },
        "0x9125d0fa03c3137166df68bcc72283477830de2a4a5536512374c573ad4583c3": {
            "market_name": "cbLTC/USDC",
            "collateral_symbol": "cbLTC",
            "collateral_decimals": 8,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0x47f961E6653423A77b1EF8Fb680eE53bf7d8a00d",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "LTC / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0x206a34e47093125fbf4c75b7c7e88b84c6a77a69",
                    "underlying_aggregator": "0xd175aa4ed3aeccd03266c2bbbb16b0b419d005aa",
                    "decimals": 8,
                }
            ],
            "feed_addresses": {
                "0x206a34e47093125fbf4c75b7c7e88b84c6a77a69".lower(),
                "0xd175aa4ed3aeccd03266c2bbbb16b0b419d005aa".lower(),
            },
        },
        "0xd7520ad198b497b6eb75bc690268f4597630dbc12e305e9d4105843bab36e41d": {
            "market_name": "cbADA/USDC",
            "collateral_symbol": "cbADA",
            "collateral_decimals": 6,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0x35D87a743D1F2f7CaFb42D855dC1c5Df857Ce45f",
            "oracle_type": ORACLE_TYPE_CHAINLINK,
            "is_chainlink": True,
            "aggregators": [
                {
                    "description": "ADA / USD",
                    "role": "base_feed_1",
                    "proxy_address": "0x34cd971a092d5411bd69c10a5f0a7eef72c69041",
                    "underlying_aggregator": "0x540e67a10128a32bd7dee10067fd6e9c528201d3",
                    "decimals": 8,
                }
            ],
            "feed_addresses": {
                "0x34cd971a092d5411bd69c10a5f0a7eef72c69041".lower(),
                "0x540e67a10128a32bd7dee10067fd6e9c528201d3".lower(),
            },
        },
        "0x09276541cfecb6920a80679a1deced4dde3ae64bf5fc2c9c1f9c21e0c152e1a5": {
            "market_name": "JitoSOL/USDC",
            "collateral_symbol": "JitoSOL",
            "collateral_decimals": 9,
            "loan_symbol": "USDC",
            "loan_decimals": 6,
            "oracle_address": "0x78F772F5Fcc03256260cC1165e34Da9bb3f9BE1C",
            "oracle_type": ORACLE_TYPE_UNKNOWN,
            "is_chainlink": False,
            "aggregators": [],
            "feed_addresses": set(),
        },
    }

    @classmethod
    def resolve(cls, market_id: str) -> dict[str, Any]:
        """Resolve market ID to its oracle and aggregator specifications.
        Returns resolution dict or raises/returns UNKNOWN.
        """
        mid = market_id.lower()
        if mid in cls.REGISTRY:
            return cls.REGISTRY[mid]
        return {
            "market_name": "UNKNOWN_UNREGISTERED",
            "oracle_address": "UNKNOWN",
            "oracle_type": ORACLE_TYPE_UNKNOWN,
            "is_chainlink": False,
            "aggregators": [],
            "feed_addresses": set(),
        }


class AnswerUpdatedDecoder:
    """Decodes Chainlink Aggregator AnswerUpdated event logs."""

    @staticmethod
    def decode(log: dict[str, Any]) -> dict[str, Any]:
        """Decode AnswerUpdated log entry.
        
        event AnswerUpdated(int256 indexed current, uint256 indexed roundId, uint256 updatedAt)
        """
        topics = log.get("topics", [])
        if not topics or topics[0].lower() != ANSWER_UPDATED_TOPIC.lower():
            raise ValueError(f"Not an AnswerUpdated topic0: {topics[0] if topics else None}")

        if len(topics) < 3:
            raise ValueError(f"Insufficient topics for AnswerUpdated: {len(topics)}")

        # topics[1] = current price (int256)
        raw_current = int(topics[1], 16)
        if raw_current >= 2**255:
            current_price = raw_current - 2**256
        else:
            current_price = raw_current

        # topics[2] = roundId (uint256)
        round_id = int(topics[2], 16)

        # data = updatedAt (uint256)
        data_str = log.get("data", "0x")
        updated_at = int(data_str, 16) if data_str != "0x" else 0

        address = str(log.get("address", "")).lower()
        block_number = int(log["blockNumber"], 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber")
        tx_hash = str(log.get("transactionHash", "")).lower()

        return {
            "aggregator_address": address,
            "current_price_raw": current_price,
            "round_id": round_id,
            "updated_at": updated_at,
            "block_number": block_number,
            "tx_hash": tx_hash,
        }


class MorphoHealthFactorCalculator:
    """Exact integer arithmetic for Morpho Blue position Health Factor."""

    @staticmethod
    def compute_borrowed_assets(
        borrow_shares: int,
        total_borrow_assets: int,
        total_borrow_shares: int,
    ) -> int:
        """Morpho to_assets_up with VIRTUAL_ASSETS and VIRTUAL_SHARES."""
        if borrow_shares == 0:
            return 0
        return (
            borrow_shares * (total_borrow_assets + VIRTUAL_ASSETS)
            + (total_borrow_shares + VIRTUAL_SHARES - 1)
        ) // (total_borrow_shares + VIRTUAL_SHARES)

    @staticmethod
    def compute_hf(
        collateral: int,
        borrow_shares: int,
        total_borrow_assets: int,
        total_borrow_shares: int,
        lltv: int,
        oracle_price: int,
    ) -> tuple[float, int, int]:
        """Compute Health Factor (HF), max_borrow, and borrowed_assets.
        
        Formula:
          collateral_quoted = (collateral * oracle_price) // ORACLE_PRICE_SCALE
          max_borrow = (collateral_quoted * lltv) // WAD
          borrowed = to_assets_up(borrow_shares)
          hf = max_borrow / borrowed
        """
        if borrow_shares == 0:
            return float("inf"), 0, 0

        borrowed = MorphoHealthFactorCalculator.compute_borrowed_assets(
            borrow_shares, total_borrow_assets, total_borrow_shares
        )
        if borrowed == 0:
            return float("inf"), 0, 0

        collateral_quoted = (collateral * oracle_price) // ORACLE_PRICE_SCALE
        max_borrow = (collateral_quoted * lltv) // WAD
        hf = max_borrow / borrowed
        return round(hf, 6), max_borrow, borrowed


class SchemeAEvaluator:
    """Evaluates whether a Morpho Blue position is discoverable and liquidatable under Scheme (a)."""

    def __init__(self, resolver: type[MarketOracleResolver] = MarketOracleResolver):
        self.resolver = resolver

    def evaluate_block(
        self,
        market_id: str,
        borrower: str,
        block_b: int,
        answer_updated_logs_b: list[dict[str, Any]],
        answer_updated_logs_b_prev: list[dict[str, Any]],
        position_snapshot_b_prev: dict[str, Any],
        market_snapshot_b_prev: dict[str, Any],
        oracle_price_b: Optional[int],
        oracle_price_b_prev: Optional[int],
    ) -> dict[str, Any]:
        """Full evaluation for a sample row at block B and B+1 timepoints."""
        mid = market_id.lower()
        res = self.resolver.resolve(mid)

        if not res["is_chainlink"]:
            return {
                "market_id": mid,
                "borrower": borrower.lower(),
                "block_b": block_b,
                "market_name": res["market_name"],
                "oracle_type": res["oracle_type"],
                "scheme_a_status": "UNKNOWN",
                "scheme_a_recalled": False,
                "trigger_channel": "none",
                "reason": "NON_CHAINLINK_ORACLE_CANNOT_EVALUATE_SCHEME_A",
                "timepoint_b": {"has_answer_updated": False, "hf": "UNKNOWN", "is_liquidatable": "UNKNOWN"},
                "timepoint_b_plus_1": {"has_answer_updated_b_prev": False, "hf": "UNKNOWN", "is_liquidatable": "UNKNOWN"},
            }

        target_feeds = res["feed_addresses"]

        # Check AnswerUpdated logs at block B
        matches_b = []
        for l in answer_updated_logs_b:
            addr = str(l.get("address", "")).lower()
            if addr in target_feeds:
                try:
                    dec = AnswerUpdatedDecoder.decode(l)
                    matches_b.append(dec)
                except Exception:
                    pass

        # Check AnswerUpdated logs at block B-1 (for B+1 evaluation)
        matches_b_prev = []
        for l in answer_updated_logs_b_prev:
            addr = str(l.get("address", "")).lower()
            if addr in target_feeds:
                try:
                    dec = AnswerUpdatedDecoder.decode(l)
                    matches_b_prev.append(dec)
                except Exception:
                    pass

        has_feed_update_b = len(matches_b) > 0
        has_feed_update_b_prev = len(matches_b_prev) > 0

        # Extract snapshots
        col = position_snapshot_b_prev.get("collateral")
        shares = position_snapshot_b_prev.get("borrowShares")
        tot_assets = market_snapshot_b_prev.get("totalBorrowAssets")
        tot_shares = market_snapshot_b_prev.get("totalBorrowShares")
        lltv = res.get("lltv") or (860000000000000000 if "WETH" in res["market_name"] else 625000000000000000)

        # 1. Timepoint B evaluation: triggered by AnswerUpdated in block B
        tp_b = {
            "has_answer_updated": has_feed_update_b,
            "matching_events": len(matches_b),
            "oracle_price": oracle_price_b,
            "hf": "UNKNOWN",
            "is_liquidatable": False,
        }
        if has_feed_update_b and oracle_price_b and col is not None and shares is not None and tot_assets and tot_shares:
            hf_b, max_b, debt_b = MorphoHealthFactorCalculator.compute_hf(
                collateral=col,
                borrow_shares=shares,
                total_borrow_assets=tot_assets,
                total_borrow_shares=tot_shares,
                lltv=lltv,
                oracle_price=oracle_price_b,
            )
            tp_b["hf"] = hf_b
            tp_b["max_borrow"] = max_b
            tp_b["borrowed_assets"] = debt_b
            tp_b["is_liquidatable"] = hf_b < 1.0

        # 2. Timepoint B+1 evaluation: triggered by AnswerUpdated in block B-1 (清算在 B，即 B_prev + 1)
        # Note: When an aggregator updates in block B-1, the updated oracle price becomes fully effective entering block B.
        # Health factor at timepoint B+1 is evaluated using the updated price at block B against <=B-1 position snapshot.
        effective_price_b1 = oracle_price_b if oracle_price_b is not None else oracle_price_b_prev
        tp_b1 = {
            "has_answer_updated_b_prev": has_feed_update_b_prev,
            "matching_events": len(matches_b_prev),
            "oracle_price_b_prev": oracle_price_b_prev,
            "effective_price_at_b": effective_price_b1,
            "hf": "UNKNOWN",
            "is_liquidatable": False,
        }
        if has_feed_update_b_prev and effective_price_b1 and col is not None and shares is not None and tot_assets and tot_shares:
            hf_b1, max_b1, debt_b1 = MorphoHealthFactorCalculator.compute_hf(
                collateral=col,
                borrow_shares=shares,
                total_borrow_assets=tot_assets,
                total_borrow_shares=tot_shares,
                lltv=lltv,
                oracle_price=effective_price_b1,
            )
            tp_b1["hf"] = hf_b1
            tp_b1["max_borrow"] = max_b1
            tp_b1["borrowed_assets"] = debt_b1
            tp_b1["is_liquidatable"] = hf_b1 < 1.0

        # Scheme (a) overall recall in block B:
        # A position is recallable under Scheme (a) at block B if:
        # Either the aggregator updated in block B and made it liquidatable at block B (0-block delay),
        # OR the aggregator updated in block B-1 and it was liquidatable entering block B (1-block delay / B+1 timepoint).
        # In both cases, our engine at block B recognizes it as liquidatable prior to competitor execution!
        recalled_at_b = tp_b["is_liquidatable"] is True
        recalled_at_b1 = tp_b1["is_liquidatable"] is True
        scheme_a_recalled = recalled_at_b or recalled_at_b1

        status = "RECALLED" if scheme_a_recalled else "MISSED_OR_HEALTHY"

        return {
            "market_id": mid,
            "borrower": borrower.lower(),
            "block_b": block_b,
            "market_name": res["market_name"],
            "oracle_type": res["oracle_type"],
            "scheme_a_status": status,
            "scheme_a_recalled": scheme_a_recalled,
            "trigger_channel": "same_block_b" if recalled_at_b else ("prior_block_b_minus_1" if recalled_at_b1 else "none"),
            "timepoint_b": tp_b,
            "timepoint_b_plus_1": tp_b1,
        }
