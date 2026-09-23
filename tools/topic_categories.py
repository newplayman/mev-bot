#!/usr/bin/env python3
"""
Topic Categories and Semantic Classification Module (Audit 13 Task R13-F2).

Single authoritative source of truth for mapping topic keys and hashes to their
semantic categories: 'swaps', 'liquidity', 'pools', 'reserves', 'lending'.

Rule:
Category classification is strictly inferred by key name prefix / pattern,
regardless of physical section placement in config/topics.toml (which groups
events into [swaps], [liquidity], [pools] for compatibility with deployed Rust binaries).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOPICS_PATH = ROOT / "config" / "topics.toml"

ALL_CATEGORIES: List[str] = [
    "swaps",
    "liquidity",
    "pools",
    "reserves",
    "lending",
]


def classify_topic_key(key: str) -> str:
    """
    Infers the semantic category of an event topic from its key name prefix/pattern.

    - morpho_*               -> 'lending'
    - univ2_sync / *_sync    -> 'reserves'
    - *_swap                 -> 'swaps'
    - *_mint / *_burn / *_modify_liquidity -> 'liquidity'
    - *_pool_created / *_initialize        -> 'pools'
    """
    norm_key = key.strip().lower()
    if norm_key.startswith("morpho_"):
        return "lending"
    if norm_key.startswith("univ2_sync") or norm_key.endswith("_sync") or "sync" in norm_key:
        return "reserves"
    if norm_key.endswith("_swap") or "swap" in norm_key:
        return "swaps"
    if norm_key.endswith(("_mint", "_burn", "modify_liquidity")):
        return "liquidity"
    if norm_key.endswith(("_pool_created", "_initialize")):
        return "pools"
    return "unknown"


def load_topics_and_categories(
    topics_path: Optional[Path] = None,
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """
    Loads config/topics.toml and maps each topic hash (lowercase hex) to its inferred category.

    Returns:
      topic_to_category: { '0x...': 'reserves', '0x...': 'lending', ... }
      categories: { 'swaps': ['univ3_swap', ...], 'reserves': ['univ2_sync'], 'lending': [...], ... }
    """
    path = topics_path if topics_path is not None else DEFAULT_TOPICS_PATH
    if not path.exists():
        raise FileNotFoundError(f"Topics config not found at: {path}")

    with open(path, "rb") as f:
        data = tomllib.load(f)

    topic_to_category: Dict[str, str] = {}
    categories: Dict[str, List[str]] = {cat: [] for cat in ALL_CATEGORIES}

    for section_name, entries in data.items():
        if not isinstance(entries, dict):
            continue
        for key_name, topic_hex in entries.items():
            if isinstance(topic_hex, str) and topic_hex.startswith("0x"):
                norm_hex = topic_hex.strip().lower()
                cat = classify_topic_key(key_name)
                topic_to_category[norm_hex] = cat
                if cat not in categories:
                    categories[cat] = []
                categories[cat].append(key_name)

    return topic_to_category, categories


def get_topic_to_key_map(topics_path: Optional[Path] = None) -> Dict[str, str]:
    """Maps topic hash (lowercase hex) -> key name."""
    path = topics_path if topics_path is not None else DEFAULT_TOPICS_PATH
    if not path.exists():
        raise FileNotFoundError(f"Topics config not found at: {path}")

    with open(path, "rb") as f:
        data = tomllib.load(f)

    topic_to_key: Dict[str, str] = {}
    for section_name, entries in data.items():
        if not isinstance(entries, dict):
            continue
        for key_name, topic_hex in entries.items():
            if isinstance(topic_hex, str) and topic_hex.startswith("0x"):
                topic_to_key[topic_hex.strip().lower()] = key_name
    return topic_to_key


def get_key_to_topic_map(topics_path: Optional[Path] = None) -> Dict[str, str]:
    """Maps key name -> topic hash (lowercase hex)."""
    path = topics_path if topics_path is not None else DEFAULT_TOPICS_PATH
    if not path.exists():
        raise FileNotFoundError(f"Topics config not found at: {path}")

    with open(path, "rb") as f:
        data = tomllib.load(f)

    key_to_topic: Dict[str, str] = {}
    for section_name, entries in data.items():
        if not isinstance(entries, dict):
            continue
        for key_name, topic_hex in entries.items():
            if isinstance(topic_hex, str) and topic_hex.startswith("0x"):
                key_to_topic[key_name] = topic_hex.strip().lower()
    return key_to_topic


def get_category_for_topic_hash(
    topic_hash: str, topics_path: Optional[Path] = None
) -> Optional[str]:
    """Returns semantic category for a given topic hash."""
    topic_to_cat, _ = load_topics_and_categories(topics_path)
    return topic_to_cat.get(topic_hash.strip().lower())
