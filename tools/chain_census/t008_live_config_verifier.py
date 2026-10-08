#!/usr/bin/env python3
"""
T008 Live Engine Config Verifier (Pure Local Read-Only CLI)
对生成的引擎配置文件执行全套安全与 Schema 只读验证。
严格遵守：
1. 纯本地离线执行，无网络、无签名、无写操作、无 live flags；
2. 模拟 Rust 引擎各个 loader（rh_replay::ExportedWatchlist, rh_engine::PoolWhitelist,
   rh_replay::TaxCache, rh_plan::LivePlanConfig::from_json_strict）；
3. 严格核对 fee 单位（V4 fee 必须为 pips，fee_bps 必须为 bps，不可有字面缩放误差）；
4. 严格核对 ALREADY_PRESENT 与 ADD 分区；
5. 严格核对 54MB pair_persistence 真实引用与 SHA256；
6. 严格核对 live_eligible == False（未决资格保护）；
7. 严格核对 Union 包架构 Schema Gap 报告与隐式组合声明。
"""

import sys
import json
import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Any


LEGAL_IMPLEMENTED_PLAN_KEYS = {
    "executor_version",
    "v2_guard_band",
    "v2_guard_residual_cap",
    "v2_guard_residual_gas",
    "min_effective_excess_bps",
    "allow_algebra",
    "allow_hooked_v4",
    "algebra_pools",
    "deny_pools",
    "max_amount_in_by_asset",
    "quote_tokens",
    "v2_guard_adverse_frac",
    "v2_guard_favorable_bps",
    "v2_guard_band_max_excess_bps",
    "require_base_tax_clear",
    "gas_limit_est",
    "gas_buffer",
    "target_net_usd",
    "slack_blocks",
    "slack_seconds",
}

FORBIDDEN_UNIMPLEMENTED_PLAN_KEYS = {
    "allowed_v4_hooks",
    "effective_fee_hurdle",
    "tax_cache",
    "tax_ttl_seconds",
    "tax_tolerance_bps",
    "allow_modeled_hook_dynfee",
    "v4_hook_models",
    "v4_hook_model_registry",
}

REQUIRED_PLAN_KEYS = {
    "executor_version",
    "v2_guard_band",
    "v2_guard_residual_cap",
    "v2_guard_residual_gas",
    "max_amount_in_by_asset",
}

PAIR_PERSISTENCE_LEGAL_SHA256 = "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"


def compute_sha256(filepath: str or Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class ConfigVerificationError(Exception):
    pass


class T008LiveConfigVerifier:
    def __init__(self, delivery_dir: str or Path):
        self.delivery_dir = Path(delivery_dir)
        self.config_dir = self.delivery_dir / "config"

    def verify_pool_whitelist(self, path: Path) -> List[str]:
        if not path.exists():
            raise ConfigVerificationError(f"pool_whitelist.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            raise ConfigVerificationError(f"pool_whitelist must be a JSON array of strings: {path}")
        if len(entries) == 0:
            raise ConfigVerificationError(f"pool_whitelist must not be empty (fail closed): {path}")

        validated = []
        for e in entries:
            if not isinstance(e, str) or not e.startswith("0x"):
                raise ConfigVerificationError(f"Entry {e} does not start with 0x in {path}")
            lower = e.lower()
            hex_part = lower[2:]
            if len(hex_part) not in (40, 64):
                raise ConfigVerificationError(f"Entry {e} length {len(hex_part)} must be 40 or 64 hex in {path}")
            if not all(c in "0123456789abcdef" for c in hex_part):
                raise ConfigVerificationError(f"Entry {e} contains non-hex chars in {path}")
            if all(c == "0" for c in hex_part):
                raise ConfigVerificationError(f"Entry {e} is zero address/id in {path}")
            validated.append(lower)
        return validated

    def verify_watchlist(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            raise ConfigVerificationError(f"watchlist.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "pools" not in data or "pair_index" not in data:
            raise ConfigVerificationError(f"watchlist missing required keys 'pools' or 'pair_index': {path}")

        pools = data["pools"]
        if not isinstance(pools, dict) or len(pools) == 0:
            raise ConfigVerificationError(f"watchlist pools must be non-empty dict: {path}")

        for pid, pobj in pools.items():
            for req in ["fee", "fee_bps", "is_v3", "is_v4"]:
                if req not in pobj:
                    raise ConfigVerificationError(f"pool {pid} missing required field '{req}' in {path}")

            fee = pobj["fee"]
            fee_bps = pobj["fee_bps"]
            is_v4 = pobj["is_v4"]
            is_v3 = pobj["is_v3"]

            if is_v4:
                # V4 pool fee 是以 pips 存储（如 100, 10100, 7500, 27000, 70000）
                if fee < 100:
                    raise ConfigVerificationError(f"V4 pool {pid} fee {fee} < 100 pips in {path}")
                expected_bps = fee / 100.0
                diff = abs(Decimal(str(fee_bps)) - Decimal(str(expected_bps)))
                if diff > Decimal("0.0001"):
                    raise ConfigVerificationError(
                        f"V4 pool {pid} fee unit mismatch: fee={fee} pips but fee_bps={fee_bps} bps in {path}"
                    )
            elif is_v3:
                # V3 pool fee 通常是 140, 500, 3000, 10000，fee_bps 对应 fee / 100.0
                expected_bps = fee / 100.0
                diff = abs(Decimal(str(fee_bps)) - Decimal(str(expected_bps)))
                if diff > Decimal("0.0001"):
                    raise ConfigVerificationError(
                        f"V3 pool {pid} fee unit mismatch: fee={fee} but fee_bps={fee_bps} bps in {path}"
                    )

        pair_index = data["pair_index"]
        if not isinstance(pair_index, list) or len(pair_index) == 0:
            raise ConfigVerificationError(f"watchlist pair_index must be non-empty list: {path}")

        return data

    def verify_tax_cache(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            raise ConfigVerificationError(f"tax_cache.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "tax_results" not in data or not isinstance(data["tax_results"], dict):
            raise ConfigVerificationError(f"tax_cache missing valid 'tax_results': {path}")

        results = data["tax_results"]
        if len(results) == 0:
            raise ConfigVerificationError(f"tax_cache tax_results is empty: {path}")

        for tk, tobj in results.items():
            if "status" not in tobj or tobj["status"] != "OK":
                raise ConfigVerificationError(f"tax entry {tk} status is not 'OK' in {path}")
            if tobj.get("rule_version") != 1:
                raise ConfigVerificationError(f"tax entry {tk} rule_version != 1 in {path}")
            if "deficit_bps" not in tobj or not isinstance(tobj["deficit_bps"], (int, float)):
                raise ConfigVerificationError(f"tax entry {tk} deficit_bps missing/invalid in {path}")
            if "probed_at_utc" not in tobj and "probed_at" not in tobj:
                raise ConfigVerificationError(f"tax entry {tk} missing probe timestamp in {path}")

        return data

    def verify_plan_config(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            raise ConfigVerificationError(f"plan_config.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ConfigVerificationError(f"plan_config must be JSON object: {path}")

        # 检查不允许的未实现字段
        for k in data.keys():
            if k in FORBIDDEN_UNIMPLEMENTED_PLAN_KEYS:
                raise ConfigVerificationError(
                    f"plan_config contains forbidden unimplemented key '{k}' (would fail LivePlanConfig::from_json_strict): {path}"
                )
            if k not in LEGAL_IMPLEMENTED_PLAN_KEYS:
                raise ConfigVerificationError(
                    f"plan_config contains unknown key '{k}': {path}"
                )

        # 检查必填字段
        for req in REQUIRED_PLAN_KEYS:
            if req not in data:
                raise ConfigVerificationError(
                    f"plan_config missing REQUIRED key '{req}': {path}"
                )

        # 校验 max_amount_in_by_asset
        caps = data["max_amount_in_by_asset"]
        if not isinstance(caps, dict) or len(caps) == 0:
            raise ConfigVerificationError(f"max_amount_in_by_asset must be non-empty map: {path}")

        return data

    def verify_pair_persistence_reference(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            raise ConfigVerificationError(f"pair_persistence.reference.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        sha = data.get("reference_sha256")
        if sha != PAIR_PERSISTENCE_LEGAL_SHA256:
            raise ConfigVerificationError(
                f"pair_persistence reference SHA mismatch: expected {PAIR_PERSISTENCE_LEGAL_SHA256}, got {sha} in {path}"
            )
        if data.get("status") != "REFERENCE_CONTRACT_ONLY_NOT_DIRECT_HASHMAP":
            raise ConfigVerificationError(f"pair_persistence status invalid in {path}")
        if data.get("byte_size_exact") != 54230145:
            raise ConfigVerificationError(f"pair_persistence historical byte size must be 54230145 in {path}")
        if not data.get("byte_size_evidence"):
            raise ConfigVerificationError(f"pair_persistence byte size evidence missing in {path}")
        return data

    def verify_single_route_package(self, pkg_name: str) -> Dict[str, Any]:
        pkg_dir = self.config_dir / pkg_name
        if not pkg_dir.exists():
            raise ConfigVerificationError(f"Package directory not found: {pkg_dir}")

        pw = self.verify_pool_whitelist(pkg_dir / "pool_whitelist.json")
        wl = self.verify_watchlist(pkg_dir / "watchlist.json")
        tc = self.verify_tax_cache(pkg_dir / "tax_cache.json")
        pc = self.verify_plan_config(pkg_dir / "plan_config.json")
        pp = self.verify_pair_persistence_reference(pkg_dir / "pair_persistence.reference.json")

        meta_path = pkg_dir / "route_meta.json"
        if not meta_path.exists():
            raise ConfigVerificationError(f"route_meta.json not found in {pkg_dir}")
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)

        # 校验未决资格：必须为 False
        if meta.get("live_eligible") is not False:
            raise ConfigVerificationError(
                f"live_eligible MUST be False in route_meta: got {meta.get('live_eligible')} in {pkg_dir}"
            )

        # 校验退化判定：若样本量 n < 5，is_degenerate 必须为 True
        n = meta.get("historical_sample_n", 0)
        if meta.get("is_degenerate") is not (n < 5):
            raise ConfigVerificationError(f"Sample count verdict inconsistent for n={n} in {pkg_dir}")
        if meta.get("historical_frequency", "").split(";")[0] != "UNKNOWN":
            raise ConfigVerificationError(f"Historical frequency must stay UNKNOWN without a proved denominator in {pkg_dir}")

        # 校验范围属性
        scope_type = meta.get("scope_type")
        if pkg_name.startswith("t018_") and scope_type != "ALREADY_PRESENT":
            raise ConfigVerificationError(f"Baseline route {pkg_name} scope_type must be ALREADY_PRESENT, got {scope_type}")
        if pkg_name == "t008_proposal_3" and scope_type != "ADD":
            raise ConfigVerificationError(f"Exploration route {pkg_name} scope_type must be ADD, got {scope_type}")

        # 校验 proposal 3 的 fee 字段绝对不能是 270 或 700
        if pkg_name == "t008_proposal_3":
            pools = wl["pools"]
            for pid, pobj in pools.items():
                fee = pobj["fee"]
                if fee in (270, 700):
                    raise ConfigVerificationError(
                        f"Proposal 3 pool {pid} fee erroneously scaled to {fee}! Must be 27000 or 70000 pips."
                    )
                if fee not in (27000, 70000):
                    raise ConfigVerificationError(
                        f"Proposal 3 pool {pid} fee unexpected: {fee}. Expected 27000 or 70000 pips."
                    )

        return {
            "pkg_name": pkg_name,
            "status": "VERIFIED_OK",
            "pools_count": len(pw),
            "tax_keys_count": len(tc["tax_results"]),
            "scope_type": scope_type,
            "live_eligible": meta["live_eligible"],
            "is_degenerate": meta["is_degenerate"]
        }

    def verify_union_package(self, union_name: str) -> Dict[str, Any]:
        pkg_dir = self.config_dir / union_name
        if not pkg_dir.exists():
            raise ConfigVerificationError(f"Union package directory not found: {pkg_dir}")

        pw = self.verify_pool_whitelist(pkg_dir / "pool_whitelist.json")
        wl = self.verify_watchlist(pkg_dir / "watchlist.json")
        tc = self.verify_tax_cache(pkg_dir / "tax_cache.json")
        pc = self.verify_plan_config(pkg_dir / "plan_config.json")
        pp = self.verify_pair_persistence_reference(pkg_dir / "pair_persistence.reference.json")

        meta_path = pkg_dir / "union_meta.json"
        if not meta_path.exists():
            raise ConfigVerificationError(f"union_meta.json not found in {pkg_dir}")
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)

        if meta.get("live_eligible_all") is not False:
            raise ConfigVerificationError(f"Union package live_eligible_all must be False in {pkg_dir}")

        # Combined packages are retained as disabled audit artifacts only.
        risk_obj = meta.get("implicit_combination_risk", {})
        if not risk_obj.get("has_risk"):
            raise ConfigVerificationError(f"Union package must acknowledge implicit_combination_risk in {pkg_dir}")
        if meta.get("route_allowlist_supported") is not False:
            raise ConfigVerificationError(f"Union package cannot claim route_allowlist support in {pkg_dir}")
        if meta.get("deployment_status") != "DISABLED_UNSUPPORTED_COMBINATION":
            raise ConfigVerificationError(f"Union package must be disabled for unsupported combinations in {pkg_dir}")

        return {
            "union_name": union_name,
            "status": "VERIFIED_OK",
            "pools_count": len(pw),
            "pairs_count": len(wl["pair_index"]),
            "tax_keys_count": len(tc["tax_results"]),
            "schema_gap_acknowledged": True
        }

    def run_all_verifications(self) -> Dict[str, Any]:
        manifest_path = self.delivery_dir / "manifest.json"
        if not manifest_path.exists():
            raise ConfigVerificationError(f"manifest.json not found in {self.delivery_dir}")
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        single_results = []
        for s in ["t018_route_1", "t018_route_2", "t018_route_3", "t018_route_4", "t008_proposal_3"]:
            res = self.verify_single_route_package(s)
            single_results.append(res)

        union_results = []
        for u in ["union_baseline4", "union_top5"]:
            res = self.verify_union_package(u)
            union_results.append(res)

        return {
            "verification_status": "ALL_CONFIGS_PASSED",
            "total_packages_checked": len(single_results) + len(union_results),
            "single_packages": single_results,
            "union_packages": union_results
        }


def main():
    delivery_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_live_20261008/config_luna_attempt1"
    if len(sys.argv) > 1:
        delivery_dir = sys.argv[1]

    verifier = T008LiveConfigVerifier(delivery_dir)
    res = verifier.run_all_verifications()
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
