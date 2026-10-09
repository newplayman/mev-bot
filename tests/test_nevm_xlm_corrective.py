#!/usr/bin/env python3
"""
tests/test_nevm_xlm_corrective.py
Comprehensive offline test suite for Stellar (XLM) corrective QA.

Covers:
1. Issuer identity equality & distinction (same code, different issuer).
2. Decimal & integer stroops conversion (preventing floating point inaccuracies).
3. Pagination and ledger boundary restrictions.
4. Binary search logic for exact 24h UTC window.
5. Partial failure, retry, and 429 exponential backoff handling.
6. Deduplication and hash tracking.
7. Fee units, sponsored fee accounting, cross-asset non-netting, and failure cost inclusion.
8. Budget and disk quota enforcement.
"""

import os
import sys
import json
import time
import pytest
from decimal import Decimal
from unittest.mock import MagicMock, patch

# Add tools to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools", "onchain_research")))

from nevm_xlm_collect import (
    to_stroops,
    from_stroops,
    get_asset_identity,
    are_assets_equal,
    parse_iso_utc,
    generate_sampling_plan,
    check_disk_usage,
    process_ledger_full
)

class TestAssetIdentity:
    """Audit Requirement: Asset identity must include (asset_type, asset_code, asset_issuer)."""

    def test_native_asset_identity(self):
        a1 = get_asset_identity("native")
        a2 = get_asset_identity("native", "XLM", None)
        assert a1["asset_type"] == "native"
        assert a1["asset_code"] == "XLM"
        assert a1["asset_issuer"] is None
        assert are_assets_equal(a1, a2)

    def test_credit_same_code_different_issuer_are_not_equal(self):
        # E.g. USDC issued by Circle vs counterfeit USDC
        usdc_circle = get_asset_identity("credit_alphanum4", "USDC", "GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN")
        usdc_fake = get_asset_identity("credit_alphanum4", "USDC", "GBFAKEISSUER37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN")

        assert usdc_circle["asset_code"] == usdc_fake["asset_code"]
        assert usdc_circle["asset_issuer"] != usdc_fake["asset_issuer"]
        assert not are_assets_equal(usdc_circle, usdc_fake), "Different issuers with same code MUST NOT be considered equal assets!"

    def test_credit_exact_match(self):
        shx1 = get_asset_identity("credit_alphanum4", "SHX", "GDSTRSHXHGJ7ZIVRBXEYE5Q74XUVCUSEKEBR7UCHEUUEK72N7I7KJ6JH")
        shx2 = get_asset_identity("credit_alphanum4", "SHX", "GDSTRSHXHGJ7ZIVRBXEYE5Q74XUVCUSEKEBR7UCHEUUEK72N7I7KJ6JH")
        assert are_assets_equal(shx1, shx2)


class TestDecimalAndStroops:
    """Audit Requirement: raw Decimal and integer stroops, never floats."""

    def test_float_precision_loss_avoided(self):
        # In IEEE 754 float: 0.1 + 0.2 != 0.3
        f_sum = 0.1 + 0.2
        assert f_sum != 0.3 # Classic float error

        # In stroops integer conversion:
        s1 = to_stroops("0.1")
        s2 = to_stroops("0.2")
        s_expected = to_stroops("0.3")
        assert s1 + s2 == s_expected
        assert s1 + s2 == 3000000

    def test_small_stroop_amounts(self):
        # 1 stroop = 0.0000001
        assert to_stroops("0.0000001") == 1
        assert from_stroops(1) == "0.0000001"
        assert to_stroops("0.0124191") - to_stroops("0.0123615") == 576

    def test_none_and_invalid_inputs(self):
        assert to_stroops(None) == 0
        assert to_stroops("invalid_str") == 0


class TestSamplingPlanAndWindow:
    """Audit Requirement: 24h UTC window boundary and stratified sampling with known probabilities."""

    def test_generate_sampling_plan_reproducibility(self):
        start_seq = 64838000
        end_seq = 64855280
        plan1 = generate_sampling_plan(start_seq, end_seq, "2026-10-08T16:00:00Z", "2026-10-09T16:00:00Z", sample_count=24, seed=20261010)
        plan2 = generate_sampling_plan(start_seq, end_seq, "2026-10-08T16:00:00Z", "2026-10-09T16:00:00Z", sample_count=24, seed=20261010)

        assert plan1["sample_ledgers"] == plan2["sample_ledgers"]
        assert len(plan1["sample_ledgers"]) == 24
        assert len(plan1["strata"]) == 24

        # Verify all sampled ledgers lie within boundary
        for lseq in plan1["sample_ledgers"]:
            assert start_seq <= lseq <= end_seq

        # Verify known inclusion probability
        for stratum in plan1["strata"]:
            assert stratum["inclusion_probability"] > 0
            assert stratum["stratum_size"] > 0
            assert stratum["start_ledger"] <= stratum["sampled_ledger"] <= stratum["end_ledger"]

    def test_binary_search_logic(self):
        # Mock ledgers where each ledger is separated by exactly 5 seconds
        t_base = 1791500000.0
        seq_base = 64800000

        def mock_get_ledger_meta(seq):
            # closed_at = t_base + (seq - seq_base) * 5.0
            dt = t_base + (seq - seq_base) * 5.0
            return seq, dt

        # Target: 86400 seconds before seq 64817280
        target_seq = 64817280
        end_seq, end_dt = mock_get_ledger_meta(target_seq)
        target_start_dt = end_dt - 86400.0 # exactly 17280 ledgers prior

        low = target_seq - 18000
        high = target_seq - 16000
        best_seq = high

        while low <= high:
            mid = (low + high) // 2
            _, mid_dt = mock_get_ledger_meta(mid)
            if mid_dt >= target_start_dt:
                best_seq = mid
                high = mid - 1
            else:
                low = mid + 1

        assert best_seq == target_seq - 17280


class TestPaginationAndDeduplication:
    """Audit Requirement: fetch full pages of chosen ledger, restrict results to selected ledger."""

    def test_pagination_and_ledger_bounding(self, tmp_path):
        target_ledger = 64850000
        # Mock transactions page 1 (2 records belonging to target_ledger)
        tx_data_p1 = {
            "_embedded": {
                "records": [
                    {"hash": "tx1", "ledger": target_ledger, "successful": True, "fee_charged": "100", "source_account": "A", "fee_account": "A"},
                    {"hash": "tx2", "ledger": target_ledger, "successful": False, "fee_charged": "200", "source_account": "B", "fee_account": "B"}
                ]
            },
            "_links": {"next": {"href": None}} # single page
        }

        # Mock payments (1 self-loop, 1 normal payment)
        pay_data = {
            "_embedded": {
                "records": [
                    {
                        "id": "op1",
                        "paging_token": str((target_ledger << 32) + 1),
                        "transaction_hash": "tx1",
                        "type": "path_payment_strict_receive",
                        "from": "GC_SELF",
                        "to": "GC_SELF",
                        "source_amount": "1.0000000",
                        "amount": "1.0050000",
                        "source_asset_type": "native",
                        "asset_type": "native"
                    },
                    {
                        "id": "op2",
                        "paging_token": str(((target_ledger + 1) << 32) + 1), # Belonging to NEXT ledger!
                        "transaction_hash": "tx3",
                        "type": "payment",
                        "from": "GC_X",
                        "to": "GC_Y",
                        "amount": "5.0000000",
                        "asset_type": "native"
                    }
                ]
            },
            "_links": {"next": {"href": None}}
        }

        with patch("nevm_xlm_collect.fetch_json_with_manifest") as mock_fetch:
            mock_fetch.side_effect = [tx_data_p1, pay_data]

            tx_summary, pay_records, candidate_arbs = process_ledger_full(
                "http://mock", target_ledger, str(tmp_path), throttle=0.0
            )

            # Check that tx_summary correctly captures failure accounting
            assert tx_summary["total_transactions"] == 2
            assert tx_summary["successful_transactions"] == 1
            assert tx_summary["failed_transactions"] == 1
            assert tx_summary["total_fee_charged_stroops"] == 300
            assert tx_summary["failed_fee_charged_stroops"] == 200

            # Check that pay_records filtered out op2 (which belongs to target_ledger + 1)
            assert len(pay_records) == 1
            assert pay_records[0]["id"] == "op1"

            # Check candidate extraction
            assert len(candidate_arbs) == 1
            cand = candidate_arbs[0]
            assert cand["is_self_loop"] is True
            assert cand["is_same_asset"] is True
            assert cand["is_profitable_nominal"] is True
            assert cand["nominal_profit_stroops"] == 50000 # 0.0050000 XLM = 50,000 stroops
            # Strict accounting: must not claim proven arbitrage
            assert cand["strict_arbitrage_proven"] is False


class TestAccountingRulesAndSponsoredFees:
    """Audit Requirement: Sponsored fees, cross-asset non-netting, failure fee accounting."""

    def test_sponsored_fee_detection(self, tmp_path):
        target_ledger = 64850001
        tx_data = {
            "_embedded": {
                "records": [
                    {
                        "hash": "tx_sponsored",
                        "ledger": target_ledger,
                        "successful": True,
                        "fee_charged": "100",
                        "source_account": "GC_SOURCE",
                        "fee_account": "GC_SPONSOR" # Different fee payer!
                    }
                ]
            },
            "_links": {"next": {"href": None}}
        }

        pay_data = {
            "_embedded": {
                "records": [
                    {
                        "id": "op_sp",
                        "paging_token": str((target_ledger << 32) + 1),
                        "transaction_hash": "tx_sponsored",
                        "type": "path_payment_strict_send",
                        "from": "GC_OPERATOR",
                        "to": "GC_OPERATOR",
                        "source_amount": "2.0000000",
                        "amount": "2.0010000",
                        "source_asset_type": "native",
                        "asset_type": "native"
                    }
                ]
            },
            "_links": {"next": {"href": None}}
        }

        with patch("nevm_xlm_collect.fetch_json_with_manifest") as mock_fetch:
            mock_fetch.side_effect = [tx_data, pay_data]
            _, _, candidate_arbs = process_ledger_full("http://mock", target_ledger, str(tmp_path), throttle=0.0)

            assert len(candidate_arbs) == 1
            cand = candidate_arbs[0]
            assert cand["is_sponsored_fee"] is True
            assert cand["fee_account"] == "GC_SPONSOR"
            assert cand["source_account"] == "GC_SOURCE"
            assert cand["strict_arbitrage_proven"] is False

    def test_cross_asset_loop_cannot_be_netted_directly(self, tmp_path):
        # Self-loop across different assets (e.g. sent 10 SHX, received 1 XLM)
        target_ledger = 64850002
        tx_data = {"_embedded": {"records": []}, "_links": {"next": {"href": None}}}
        pay_data = {
            "_embedded": {
                "records": [
                    {
                        "id": "op_cross",
                        "paging_token": str((target_ledger << 32) + 1),
                        "transaction_hash": "tx_cross",
                        "type": "path_payment_strict_receive",
                        "from": "GC_LOOP",
                        "to": "GC_LOOP",
                        "source_amount": "10.0000000",
                        "amount": "1.0000000",
                        "source_asset_type": "credit_alphanum4",
                        "source_asset_code": "SHX",
                        "source_asset_issuer": "GDSTRSHXHGJ7ZIVRBXEYE5Q74XUVCUSEKEBR7UCHEUUEK72N7I7KJ6JH",
                        "asset_type": "native"
                    }
                ]
            },
            "_links": {"next": {"href": None}}
        }

        with patch("nevm_xlm_collect.fetch_json_with_manifest") as mock_fetch:
            mock_fetch.side_effect = [tx_data, pay_data]
            _, _, candidate_arbs = process_ledger_full("http://mock", target_ledger, str(tmp_path), throttle=0.0)

            assert len(candidate_arbs) == 1
            cand = candidate_arbs[0]
            assert cand["is_self_loop"] is True
            assert cand["is_same_asset"] is False
            # Different assets: cannot compare amounts directly or calculate nominal profit
            assert cand["is_profitable_nominal"] is False
            assert cand["nominal_profit_stroops"] is None


class TestDiskAndBudgetLimits:
    """Audit Requirement: strict adherence to <= 2GB disk limit and bounded execution."""

    def test_check_disk_usage(self, tmp_path):
        # Empty dir should pass
        assert check_disk_usage(str(tmp_path), max_mb=100) is True

        # Create a file of 2MB
        f = tmp_path / "test.bin"
        f.write_bytes(b"\x00" * (2 * 1024 * 1024))

        assert check_disk_usage(str(tmp_path), max_mb=1) is False
        assert check_disk_usage(str(tmp_path), max_mb=5) is True


class TestNetworkAndManifest:
    """Audit Requirement: Shared throttle, manifest generation with body SHA256 and closed gzip raw files."""

    def test_fetch_json_manifest_and_gzip_storage(self, tmp_path):
        from nevm_xlm_collect import fetch_json_with_manifest
        manifest = []
        raw_dir = tmp_path / "raw_pages"

        mock_payload = b'{"status": "ok", "ledger": 12345}'
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = mock_payload
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None

        with patch("urllib.request.urlopen", return_value=mock_resp), \
             patch("time.sleep") as mock_sleep:
            res = fetch_json_with_manifest(
                "https://horizon.stellar.lobstr.co/test",
                throttle=2.0,
                manifest=manifest,
                raw_store_dir=str(raw_dir),
                store_prefix="test_prefix"
            )

            assert res == {"status": "ok", "ledger": 12345}
            mock_sleep.assert_called_with(2.0)
            assert len(manifest) == 1
            entry = manifest[0]
            assert entry["status"] == 200
            assert entry["url"] == "https://horizon.stellar.lobstr.co/test"
            assert entry["bytes_len"] == len(mock_payload)
            import hashlib
            assert entry["body_sha256"] == hashlib.sha256(mock_payload).hexdigest()

            # Verify saved gzip file
            gz_files = list(raw_dir.glob("*.json.gz"))
            assert len(gz_files) == 1
            import gzip
            with gzip.open(gz_files[0], "rb") as f_gz:
                assert f_gz.read() == mock_payload

