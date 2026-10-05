#!/usr/bin/env python3
"""
tools/shadow/unsupported_variants.py -- R20-LQ2: static allow/deny list of V3-style variants the local
prescreen cannot model (config/unsupported_v3_variants.toml). Stdlib only (shared by local_quote.py and
analyze_local_audit.py). The list is hand-maintained: nothing in the runtime ever adds to it.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional

DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "unsupported_v3_variants.toml"


@dataclass(frozen=True)
class UnsupportedV3Variants:
    factories: FrozenSet[str] = field(default_factory=frozenset)
    pools: FrozenSet[str] = field(default_factory=frozenset)

    def match(self, pool_meta: Dict[str, Any]) -> Optional[str]:
        """The factory (preferred) or pool address that matched, else None. Only V3-style pools
        (is_v3, not V4) are ever matched."""
        if not pool_meta.get("is_v3") or pool_meta.get("is_v4"):
            return None
        factory = str(pool_meta.get("factory") or "").strip().lower()
        if factory and factory in self.factories:
            return factory
        pool = str(pool_meta.get("pool") or "").strip().lower()
        if pool and pool in self.pools:
            return pool
        return None

    def has_pool(self, pool: Any) -> bool:
        return str(pool or "").strip().lower() in self.pools

    def is_unsupported(self, pool: Any) -> bool:
        """Alias for has_pool."""
        return self.has_pool(pool)


def _addrs(values: Any, what: str) -> FrozenSet[str]:
    if values is None:
        return frozenset()
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"unsupported_v3_variants: `{what}` must be a list of addresses")
    out = set()
    for v in values:
        s = str(v).strip().lower()
        if not (s.startswith("0x") and len(s) == 42):
            raise ValueError(f"unsupported_v3_variants: bad address in `{what}`: {v!r}")
        out.add(s)
    return frozenset(out)


def load_unsupported_v3_variants(path: Optional[Path] = None) -> UnsupportedV3Variants:
    p = Path(path) if path is not None else DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH
    with open(p, "rb") as f:
        data = tomllib.load(f)
    return UnsupportedV3Variants(factories=_addrs(data.get("factories"), "factories"),
                                 pools=_addrs(data.get("pools"), "pools"))
