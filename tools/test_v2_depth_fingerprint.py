#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_depth_fingerprint.py: Zero-network coverage for R14-V2DEPTH's
"v2_depth_rule_version" resume guard.

The depth-gate RULE changed semantics (one-side-priced pools are no longer discarded),
not just a threshold VALUE — so a partial checkpoint written under the old rule must
never be silently resumed under the new one (a candidate the old rule marked
UNSUPPORTED_V2_DEPTH_UNPRICED would not be reconsidered as ONE_SIDE_PRICED-quotable on
resume, silently mixing two different quoting regimes into one report). This is
enforced by folding a "v2_depth_rule_version" field into the same quote_params fingerprint
group used for v2_min_depth_usd (see tools/test_v2_depth_gate.py and
tools/radar_full_scanner.py's compute_sampling_fingerprint/validate_resume_consistency).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tools.radar_full_scanner import (
    V2_DEPTH_RULE_VERSION,
    ResumeMismatchError,
    compute_sampling_fingerprint,
    validate_resume_consistency,
    write_sampling_meta,
)


def _fp(v2_depth_rule_version: int, v2_min_depth_usd: float = 1000.0):
    return compute_sampling_fingerprint(
        [{"episode_id": "a"}],
        tail_count=1,
        body_strata_count=0,
        samples_per_stratum=0,
        random_seed=42,
        max_freshness_blocks=50,
        quote_params={"v2_min_depth_usd": v2_min_depth_usd, "v2_depth_rule_version": v2_depth_rule_version},
    )


def test_identical_depth_rule_version_resumes_fine():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(V2_DEPTH_RULE_VERSION))
        # Must not raise.
        validate_resume_consistency(ck, _fp(V2_DEPTH_RULE_VERSION))


def test_differing_depth_rule_version_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(1))  # simulates a checkpoint from before this fix
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(V2_DEPTH_RULE_VERSION))


def test_partial_missing_depth_rule_version_field_entirely_refuses_resume():
    """Simulates a genuinely pre-R14-V2DEPTH checkpoint whose quote_params dict never
    had a "v2_depth_rule_version" key at all (not just a different value) — the dict
    equality check in validate_resume_consistency must still catch this."""
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        old_meta = compute_sampling_fingerprint(
            [{"episode_id": "a"}],
            tail_count=1,
            body_strata_count=0,
            samples_per_stratum=0,
            random_seed=42,
            max_freshness_blocks=50,
            quote_params={"v2_min_depth_usd": 1000.0},  # no v2_depth_rule_version key
        )
        write_sampling_meta(ck, old_meta)
        with pytest.raises(ResumeMismatchError, match="quote_params"):
            validate_resume_consistency(ck, _fp(V2_DEPTH_RULE_VERSION))
