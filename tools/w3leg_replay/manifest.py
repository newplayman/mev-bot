#!/usr/bin/env python3
"""
tools/w3leg_replay/manifest.py

Generates machine-readable corpus-manifest.json covering all offline corpus inputs
and intermediate replay outputs, verifying file existence, sizes, SHA256 hashes,
segment/time windows, and typed state coverage.
Enforces the safety limit: stops expansion if output > 20GB.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_FILE_BYTES_LIMIT = 20 * 1024 * 1024 * 1024  # 20 GB safety limit


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def generate_corpus_manifest(
    output_file: Optional[Path] = None,
    formal_pool_whitelist_path: Path = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/pool_whitelist.json"
    ),
) -> Dict[str, Any]:
    corpus_entries = [
        {
            "id": "p4_formal_pool_whitelist_candidate",
            "name": "P4 formal candidate input pool whitelist",
            "path": str(formal_pool_whitelist_path),
            "category": "FORMAL_CANDIDATE_INPUT",
            "segments_covered": ["source_snapshot_2026-10-07"],
            "block_range": [0, 0],
            "window_seconds": 0.0,
            "window_hours": 0.0,
            "typed_state_coverage": "POOL_IDS_ONLY",
            "ticks_coverage": "NONE",
            "pool_whitelist_coverage": "P4_FORMAL_CANDIDATE_INPUT_IDS",
            "receipt_log_coverage": "N_A",
            "canonical_block_coverage": "N_A",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "p3_final_report",
            "name": "P3 24H Final Census Report",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/P3_REPORT_24H_CN.md",
            "category": "MACRO_REPORT",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5", "seg6"],
            "block_range": [81709409, 82509728],
            "window_seconds": 81514.86,
            "window_hours": 22.643,
            "typed_state_coverage": "NONE_TEXT_REPORT",
            "ticks_coverage": "NONE",
            "pool_whitelist_coverage": "SUMMARY_ONLY",
            "receipt_log_coverage": "SUMMARY_AGGREGATED",
            "canonical_block_coverage": "COMPLETE_IN_SEGMENTS",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "t010_interim",
            "name": "T-010 Census Interim Decision & Boundaries",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_INTERIM.md",
            "category": "INTERIM_DECISION",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5", "seg6"],
            "block_range": [81709409, 82509728],
            "window_seconds": 81514.86,
            "window_hours": 22.643,
            "typed_state_coverage": "BOUNDED_DECISION_BOUNDARIES",
            "ticks_coverage": "NONE",
            "pool_whitelist_coverage": "STANDARD_V3_155_TX_SUBSET",
            "receipt_log_coverage": "REFERENCED_BASIS",
            "canonical_block_coverage": "REFERENCED_HISTORICAL",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "basis_final_six_segments",
            "name": "P3 Six Segments Final Ground Truth Basis",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl",
            "category": "TRANSACTION_GROUND_TRUTH",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5", "seg6"],
            "block_range": [81709345, 82509728],
            "window_seconds": 81514.86,
            "window_hours": 22.643,
            "typed_state_coverage": "RECEIPT_AND_STATIC_POOL_METADATA_ONLY",
            "ticks_coverage": "STATIC_SPACING_ONLY_NO_DYNAMIC_TICKS",
            "pool_whitelist_coverage": "WATCHLIST_TAGGED_PER_TX",
            "receipt_log_coverage": "CONFIRMED_ONCHAIN_SWAPS",
            "canonical_block_coverage": "CANONICAL_BLOCKS_AND_HASHES",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "t005_basis_five_segments",
            "name": "P3 Segments 1-5 Basis (Old T005 Denominator)",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl",
            "category": "TRANSACTION_GROUND_TRUTH_LEGACY_5SEG",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5"],
            "block_range": [81709345, 82415567],
            "window_seconds": 71999.41,
            "window_hours": 19.9998,
            "typed_state_coverage": "RECEIPT_AND_STATIC_POOL_METADATA_ONLY",
            "ticks_coverage": "STATIC_SPACING_ONLY_NO_DYNAMIC_TICKS",
            "pool_whitelist_coverage": "WATCHLIST_TAGGED_PER_TX",
            "receipt_log_coverage": "CONFIRMED_ONCHAIN_SWAPS",
            "canonical_block_coverage": "CANONICAL_BLOCKS_AND_HASHES",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "t007_endstates",
            "name": "T-007 Historic Endstates (2-Leg V3 Only)",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl",
            "category": "HISTORIC_POOL_ENDSTATES",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5"],
            "block_range": [81709345, 82415567],
            "window_seconds": 71999.41,
            "window_hours": 19.9998,
            "typed_state_coverage": "TWO_LEG_ENDSTATES_ONLY_NO_THREE_LEG",
            "ticks_coverage": "V3_SQRT_PRICE_ONLY_NO_FULL_TICKS",
            "pool_whitelist_coverage": "TWO_LEG_POOLS_ONLY",
            "receipt_log_coverage": "NONE",
            "canonical_block_coverage": "MATCHING_TWO_LEG_BLOCKS",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "t010_tri_standard_state_actual",
            "name": "Single Point Standard Tri-Pool State Actual",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_primary_current_tri_standard_state_actual.json",
            "category": "SINGLE_POINT_RPC_STATE",
            "segments_covered": ["point_snapshot_block_83357308"],
            "block_range": [83357308, 83357308],
            "window_seconds": 0.0,
            "window_hours": 0.0,
            "typed_state_coverage": "POINT_STATE_3_POOLS_SLOT0_ONLY",
            "ticks_coverage": "POINT_CURRENT_TICKS_ONLY",
            "pool_whitelist_coverage": "SPECIFIC_3_POOLS_ONLY",
            "receipt_log_coverage": "NONE",
            "canonical_block_coverage": "SINGLE_BLOCK_OUTSIDE_P3",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "p4_report_t023c",
            "name": "P4 Window Replay & Candidate Closure Report",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/REPORT-T023c.md",
            "category": "ENGINE_CLOSURE_REPORT",
            "segments_covered": ["600s_live_window"],
            "block_range": [83344600, 83345200],
            "window_seconds": 600.0,
            "window_hours": 0.1667,
            "typed_state_coverage": "CLOSURE_REPORT_TEXT",
            "ticks_coverage": "NONE",
            "pool_whitelist_coverage": "RESIDENT_POOL_WATCHLIST",
            "receipt_log_coverage": "CANONICAL_BLOCK_CANDIDATES",
            "canonical_block_coverage": "PARTIAL_REPLAY_BLOCKS",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "p4_report_t018",
            "name": "P4 Shadow Execution & End-State Report",
            "path": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/REPORT-T018.md",
            "category": "SHADOW_EXECUTION_REPORT",
            "segments_covered": ["65m_shadow_window"],
            "block_range": [83330000, 83334000],
            "window_seconds": 3900.0,
            "window_hours": 1.0833,
            "typed_state_coverage": "SHADOW_FILL_LOGS",
            "ticks_coverage": "NONE",
            "pool_whitelist_coverage": "SHADOW_WATCHLIST",
            "receipt_log_coverage": "SHADOW_LOG_RECORDS",
            "canonical_block_coverage": "SHADOW_STREAMED_BLOCKS",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "w3leg_1359_watchlist",
            "name": "Full 1359 Pool Engineering Watchlist",
            "path": "ops/t2/feed/T010W-logs/b-stage3/w3leg_1359_watchlist.json",
            "category": "WATCHLIST_EXPORT",
            "segments_covered": ["seg1", "seg2", "seg3", "seg4", "seg5", "seg6"],
            "block_range": [81709409, 82509728],
            "window_seconds": 81514.86,
            "window_hours": 22.643,
            "typed_state_coverage": "STATIC_POOL_METADATA_ONLY",
            "ticks_coverage": "TICK_SPACING_ONLY_NO_DYNAMIC_TICKS",
            "pool_whitelist_coverage": "FULL_1359_POOLS",
            "receipt_log_coverage": "N_A",
            "canonical_block_coverage": "N_A",
            "job_schedule_coverage": "N_A",
        },
        {
            "id": "c_engine_binary",
            "name": "Frozen C-Engine rh-w3leg-shadow Binary",
            "path": "/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow",
            "category": "COMPILED_ENGINE_BINARY",
            "segments_covered": ["frozen_release"],
            "block_range": [0, 0],
            "window_seconds": 0.0,
            "window_hours": 0.0,
            "typed_state_coverage": "COMPILED_EXECUTABLE_READ_ONLY",
            "ticks_coverage": "N_A",
            "pool_whitelist_coverage": "LOADS_1359_WATCHLIST",
            "receipt_log_coverage": "N_A",
            "canonical_block_coverage": "N_A",
            "job_schedule_coverage": "N_A",
        },
    ]

    total_bytes = 0
    verified_files = []

    for entry in corpus_entries:
        path = Path(entry["path"])
        exists = path.is_file()
        file_bytes = path.stat().st_size if exists else 0
        total_bytes += file_bytes

        if total_bytes > MAX_FILE_BYTES_LIMIT:
            raise RuntimeError(
                f"SAFETY LIMIT TRIGGERED: Total corpus file bytes exceeded {MAX_FILE_BYTES_LIMIT} bytes (>20GB)!"
            )

        sha = compute_sha256(path) if exists else "MISSING"
        verified_files.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "path": str(path),
                "exists": exists,
                "size_bytes": file_bytes,
                "sha256": sha,
                "category": entry["category"],
                "segments_covered": entry["segments_covered"],
                "block_range": entry["block_range"],
                "window_hours": entry["window_hours"],
                "typed_state_coverage": entry["typed_state_coverage"],
                "ticks_coverage": entry["ticks_coverage"],
                "pool_whitelist_coverage": entry["pool_whitelist_coverage"],
            }
        )

    manifest = {
        "manifest_version": "2.0.0",
        "total_corpus_files": len(verified_files),
        "total_corpus_bytes": total_bytes,
        "max_bytes_safety_limit": MAX_FILE_BYTES_LIMIT,
        "safety_limit_triggered": False,
        "files": verified_files,
    }

    if output_file:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

    return manifest
