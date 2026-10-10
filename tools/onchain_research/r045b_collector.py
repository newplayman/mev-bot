#!/usr/bin/env python3
"""Reproducible, evidence-bound R045b lending/CDP census for RH (4663).

The default run is offline. It parses frozen public-source snapshots and records
unknown metrics as UNKNOWN; it does not make RPC requests or infer absence.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045b-luna-medium/data")
OUT_DIR.mkdir(parents=True, exist_ok=True)
SOURCE_DIR = OUT_DIR / "sources"
RPC_ALIAS = "rh_drpc"
RPC_URL = "https://robinhood.drpc.org"
MAX_ELEMENTS = 1500
BASELINE_MIN = 21
TIMEOUT_S = 15
MIN_INTERVAL_S = 2.0
ALLOWED_METHODS = {"eth_chainId", "eth_blockNumber", "eth_getLogs", "eth_getBlockByNumber", "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_call"}
ASSIGNMENT_UTC = "2026-10-10T20:45:00Z"
REPORT_PATH = Path("ops/t2/liq/REPORT-R045b.md")
COMPARISON_PATHS = {
    "wsnet_liquidator_spec": Path("docs/onchain-research/20261009/SPEC_L1_WSNET_LIQUIDATOR_CN.md"),
    "wsnet_research": Path("docs/onchain-research/20261009/T8_RH_WSNET_LIQ_DEEPDIVE_CN.md"),
    "morpho_newchains": Path("docs/onchain-research/20261009/T5_MORPHO_LIQ_NEWCHAINS_CN.md"),
    "g015_policy": Path("ops/t2/gen/REPORT-T016-G015-POLICY.md"),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


class ControlledRPCClient:
    """Optional one-shot RPC transport with durable pre-increment and quota latch."""
    def __init__(self, rpc_url: str = RPC_URL, alias: str = RPC_ALIAS, max_elements: int = MAX_ELEMENTS,
                 min_interval_s: float = MIN_INTERVAL_S, state_path: Optional[Path] = None,
                 raw_log_path: Optional[Path] = None, custom_opener: Optional[Callable] = None,
                 initial_baseline_calls: int = BASELINE_MIN):
        if alias != RPC_ALIAS or rpc_url != RPC_URL:
            raise ValueError("R045b is pinned to rh_drpc; endpoint rotation is prohibited")
        self.rpc_url, self.alias, self.max_elements = rpc_url, alias, max_elements
        self.min_interval_s, self.custom_opener = min_interval_s, custom_opener
        self.state_path = state_path or OUT_DIR / "rpc_budget_state.json"
        self.raw_log_path = raw_log_path or OUT_DIR / "raw_rpc_log.jsonl"
        self.last_call_time = 0.0
        self.next_allowed_epoch = 0.0
        self.persisted_count = initial_baseline_calls
        self.rate_limited_latched = False
        self.latch_reason = None
        self.chain_verified = False
        self.errors = 0
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text())
                self.persisted_count = max(initial_baseline_calls, int(state.get("persisted_count", initial_baseline_calls)))
                self.rate_limited_latched = bool(state.get("rate_limited_latched", False))
                self.latch_reason = state.get("latch_reason")
                self.errors = int(state.get("errors", 0))
                self.next_allowed_epoch = float(state.get("next_allowed_epoch", 0.0))
            except (ValueError, OSError, TypeError):
                raise RuntimeError("Unreadable durable RPC budget; refusing calls")
        else:
            self._save_state()

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {"alias": self.alias, "rpc_url": self.rpc_url, "max_elements": self.max_elements,
                 "persisted_count": self.persisted_count, "rate_limited_latched": self.rate_limited_latched,
                 "latch_reason": self.latch_reason, "errors": self.errors,
                 "next_allowed_epoch": self.next_allowed_epoch,
                 "updated_utc": datetime.now(timezone.utc).isoformat()}
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, indent=2)); tmp.replace(self.state_path)

    def _record(self, entry: dict[str, Any]) -> None:
        self.raw_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.raw_log_path.open("a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    @staticmethod
    def _quota(text: str) -> bool:
        t = text.lower()
        return any(x in t for x in ("429", "quota", "rate limit", "rate-limit", "too many requests", "limit exceeded"))

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in ALLOWED_METHODS:
            raise ValueError(f"method not allowed: {method}")
        if self.rate_limited_latched:
            raise RuntimeError(f"RPC quota latch is set: {self.latch_reason}")
        if not self.chain_verified and method != "eth_chainId":
            raise RuntimeError("eth_chainId 4663 verification must precede every other RPC method")
        if self.persisted_count + 1 > self.max_elements:
            raise RuntimeError("RPC element budget exhausted")
        self.persisted_count += 1
        self._save_state()  # durable before every network attempt
        dispatch_epoch = max(time.time(), self.next_allowed_epoch)
        delay = dispatch_epoch - time.time()
        self.next_allowed_epoch = dispatch_epoch + self.min_interval_s + max(0.01, self.min_interval_s * 0.01)
        self._save_state()
        if delay > 0: time.sleep(delay)
        body = json.dumps({"jsonrpc": "2.0", "id": self.persisted_count, "method": method, "params": params}).encode()
        req = urllib.request.Request(self.rpc_url, data=body, headers={"Content-Type": "application/json", "User-Agent": "R045b-read-only"})
        start = time.monotonic(); self.last_call_time = start
        try:
            if self.custom_opener:
                response = self.custom_opener(req)
                raw_b = response.read()
                status = getattr(response, "status", 200)
            else:
                with urllib.request.urlopen(req, timeout=TIMEOUT_S) as response:
                    status, raw_b = response.status, response.read()
            raw = raw_b.decode("utf-8", "replace")
            digest = hashlib.sha256(raw_b).hexdigest()
            if status == 429:
                self._record({"count": self.persisted_count, "method": method, "http_status": status,
                              "duration_s": round(time.monotonic()-start, 3), "response_sha256": digest,
                              "response_bytes": len(raw_b), "response_body": raw})
                self.rate_limited_latched = True; self.latch_reason = "HTTP 429 response"
                self.errors += 1; self._save_state()
                raise RuntimeError("RPC HTTP 429; permanently latched")
            parsed = json.loads(raw)
            err = parsed.get("error") if isinstance(parsed, dict) else None
            quota_text = f"HTTP {status} {err if err is not None else ''} {raw if status == 429 else ''}"
            self._record({"count": self.persisted_count, "method": method, "http_status": status,
                          "duration_s": round(time.monotonic()-start, 3), "response_sha256": digest,
                          "response_bytes": len(raw_b), "jsonrpc_error": err})
            if self._quota(quota_text):
                self.rate_limited_latched = True; self.latch_reason = "HTTP/JSON-RPC quota response"
                self.errors += 1; self._save_state()
                raise RuntimeError("RPC 429/quota response; permanently latched")
            if err is not None:
                self.errors += 1; self._save_state()
                raise RuntimeError(f"RPC error: {err}")
            if method == "eth_chainId":
                chain = parsed.get("result") if isinstance(parsed, dict) else None
                if not isinstance(chain, str) or int(chain, 16) != 4663:
                    raise RuntimeError("RPC chainId did not verify 4663; no further RPC calls allowed")
                self.chain_verified = True
            return parsed
        except Exception as e:
            if not self.rate_limited_latched:
                message = str(e)
                body_text = ""
                if isinstance(e, urllib.error.HTTPError):
                    try: body_text = e.read().decode("utf-8", "replace")
                    except Exception: body_text = "<HTTP error body unreadable>"
                self._record({"count": self.persisted_count, "method": method, "status": "error",
                              "duration_s": round(time.monotonic()-start, 3), "error": message,
                              "error_sha256": hashlib.sha256(message.encode()).hexdigest(),
                              "http_error_body": body_text,
                              "http_error_body_sha256": hashlib.sha256(body_text.encode()).hexdigest() if body_text else None})
                self.errors += 1
                if self._quota(message):
                    self.rate_limited_latched = True; self.latch_reason = "HTTP/transport quota error"
                self._save_state()
            raise


def verify_deployment_tier(protocol_id: str, official_chain_confirmed: bool,
                           semantic_call_success: bool, rpc_returned_error: bool) -> tuple[str, str]:
    if official_chain_confirmed:
        return "OFFICIAL_SOURCE_ADDRESS_CHAIN_EVIDENCE", "官方冻结来源给出chainId 4663与该地址；链上当前状态未由本函数核验。"
    if semantic_call_success:
        return "SEMANTIC_CALL_VERIFIED", "成功 ABI 语义读取；仍需官方部署资料核对。"
    reason = "RPC错误不能证明部署。" if rpc_returned_error else "缺少官方4663地址或成功语义读取。"
    return "UNKNOWN", reason


def official_source_address_chain_match(raw_text: str, address: str) -> bool:
    """Require both the exact address and explicit RH chainId evidence in frozen source bytes."""
    return "4663" in raw_text and address.lower() in raw_text.lower()


def interval_coverage(target: tuple[int, int], ledger: list[tuple[int, int]]) -> dict[str, Any]:
    lo, hi = target
    if hi <= lo:
        return {"covered_blocks": 0, "target_blocks": max(0, hi-lo), "coverage_pct": "UNKNOWN", "status": "DEGENERATE"}
    clips = sorted((max(lo, a), min(hi, b)) for a, b in ledger if b > lo and a < hi and b > a)
    covered = 0; end = lo
    for a, b in clips:
        a = max(a, end)
        if b > a: covered += b-a; end = b
    pct = round(covered/(hi-lo)*100, 8)
    return {"covered_blocks": covered, "target_blocks": hi-lo, "coverage_pct": pct,
            "status": "SUFFICIENT" if pct >= 95 else ("UNCOVERED_OR_UNKNOWN" if covered == 0 else "INSUFFICIENT_UNKNOWN")}


def evaluate_active_debt(raw_path: Optional[Path], json_path: Optional[str], address: Optional[str],
                         source_sha256: Optional[str], unit: Optional[str]) -> tuple[Any, str]:
    if not all((raw_path, json_path, address, source_sha256, unit)) or not raw_path.exists():
        return "UNKNOWN", "冻结原始响应/字段路径/地址/时间单位证据不齐。"
    try:
        raw = json.loads(raw_path.read_text())
        value: Any = raw
        for part in json_path.split("."):
            value = value[int(part)] if isinstance(value, list) else value[part]
        if sha256_file(raw_path) != source_sha256 or not isinstance(value, (int, float)):
            return "UNKNOWN", "原始响应SHA或数值字段验证失败。"
        return value, f"source_sha256={source_sha256}; path={json_path}; address={address}; unit={unit}"
    except (ValueError, KeyError, IndexError, TypeError, OSError):
        return "UNKNOWN", "原始字段无法解析。"


def check_degeneracy(sample_count: int, denominator: Optional[float]) -> tuple[bool, str]:
    if sample_count < 2 or denominator is None or abs(denominator) < 1e-12:
        return True, "DEGENERATE；该档不纳入总判。"
    return False, "VALID"


def assemble_g015_verdict(coverage_pct: Optional[float], proven_daily_net_usd: Optional[float],
                          daily_infra_cost_usd: Optional[float] = None,
                          has_unverified_candidates: bool = True) -> tuple[str, str]:
    # Missing evidence can never be converted to zero or a negative conclusion.
    if coverage_pct is None or proven_daily_net_usd is None or daily_infra_cost_usd is None:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        return verdict, f"coverage={coverage_pct if coverage_pct is not None else 'UNKNOWN'}; net={proven_daily_net_usd if proven_daily_net_usd is not None else 'UNKNOWN'} USD/day; infrastructure_cost={daily_infra_cost_usd if daily_infra_cost_usd is not None else 'UNKNOWN'} USD/day; 缺项导致经济判据不可计算。"
    degenerate, flag = check_degeneracy(2, daily_infra_cost_usd)
    if degenerate:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        return verdict, f"coverage={coverage_pct}%; net={proven_daily_net_usd} USD/day; cost denominator={daily_infra_cost_usd}; {flag}"
    if coverage_pct >= 95 and proven_daily_net_usd > daily_infra_cost_usd:
        verdict = "PUSH (推进)"
        reason = f"coverage={coverage_pct}%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; difference={proven_daily_net_usd-daily_infra_cost_usd:.6f} USD/day."
    elif coverage_pct >= 95:
        verdict = "ABANDON (放弃)"
        reason = f"coverage={coverage_pct}%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; difference={proven_daily_net_usd-daily_infra_cost_usd:.6f} USD/day."
    else:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        reason = f"coverage={coverage_pct}%; threshold=95%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; insufficient event coverage."
    return verdict, reason


def parse_official_candidates() -> list[dict[str, Any]]:
    retrieval = json.loads((SOURCE_DIR / "source_retrieval.json").read_text())
    by_name = {x["name"]: x for x in retrieval if x.get("sha256")}
    result = []
    for name, protocol, address in [
        ("lends_README.md", "LENDS", "0x1d8Ed34e0c8E98443a0839B38a43AE2A4E8EdBc6"),
        ("arrowlend_README.md", "ArrowLend", "0x562ac0d6d140b6e285ACbe2ad642C8c32E1D7dA6"),
        ("liquidium_contracts.html", "Liquidium WTF", "0x853918Ed9f97944ed50Dc50f3C9Fc50469ba7B02"),
    ]:
        meta = by_name.get(name); status = "UNKNOWN"
        chain_evidence = False
        if meta:
            raw = (SOURCE_DIR / name).read_bytes().decode("utf-8", "replace")
            chain_evidence = official_source_address_chain_match(raw, address)
            status = "OFFICIAL_SOURCE_CHAIN_CONFIRMED" if chain_evidence else "UNKNOWN"
        result.append({"protocol": protocol, "address": address if chain_evidence else "UNKNOWN",
                       "chain_id_evidence": 4663 if chain_evidence else "UNKNOWN",
                       "official_address_evidence": "VERIFIED_IN_OFFICIAL_SOURCE" if chain_evidence else "UNKNOWN",
                       "deployed_status": "UNKNOWN_ONCHAIN_STATE_NOT_CHECKED",
                       "source_url": meta.get("url") if meta else "UNKNOWN",
                       "retrieved_utc": meta.get("retrieved_utc") if meta else "UNKNOWN",
                       "source_sha256": meta.get("sha256") if meta else "UNKNOWN",
                       "source_file": name if meta else "UNKNOWN",
                       "scope_note": "官方自述/发布资料；本次未进行链上当前状态验证。"})
    gage_meta = by_name.get("gage_4663.json")
    gage_address = "UNKNOWN"
    gage_chain = False
    if gage_meta:
        try:
            gage_raw = json.loads((SOURCE_DIR / "gage_4663.json").read_text())
            gage_chain = gage_raw.get("chainId") == 4663 and isinstance(gage_raw.get("DealVault"), str)
            if gage_chain: gage_address = gage_raw["DealVault"]
        except (ValueError, OSError, TypeError):
            pass
    result.append({"protocol": "Gage", "address": gage_address if gage_chain else "UNKNOWN",
                   "chain_id_evidence": 4663 if gage_chain else "UNKNOWN",
                   "official_address_evidence": "VERIFIED_IN_OFFICIAL_SOURCE" if gage_chain else "UNKNOWN",
                   "deployed_status": "UNKNOWN_ONCHAIN_STATE_NOT_CHECKED",
                   "source_url": gage_meta.get("url") if gage_meta else "UNKNOWN",
                   "retrieved_utc": gage_meta.get("retrieved_utc") if gage_meta else "UNKNOWN",
                   "source_sha256": gage_meta.get("sha256") if gage_meta else "UNKNOWN",
                   "source_file": "gage_4663.json" if gage_meta else "UNKNOWN",
                   "json_field_path": "$.DealVault", "scope_note": "项目公开部署快照；本次未进行链上当前状态验证。"})
    for x in result:
        x.update({"events_7d": "UNKNOWN", "liquidators_7d": "UNKNOWN", "active_debt_usd": "UNKNOWN",
                  "net_cashflow_minus_gas_usd": "UNKNOWN", "minimum_participation_capital_usd": "UNKNOWN",
                  "coverage_pct": 0.0, "coverage_status": "UNCOVERED_OR_UNKNOWN"})
    result[2]["liquidation_scope"] = "官方资料描述到期违约claimDefault；未证实为抵押率触发式清算，事件数不纳入已验证样本。"
    result[1]["liquidation_scope"] = "官方README提及每市场清算阈值；未核验链上参数或事件。"
    result[0]["morpho_relationship"] = "同一官方README列出Morpho vault地址；该Lending protocol与Morpho的执行关系未核清。"
    return result


def run_collection_and_analysis(offline_mode: bool = True, rpc_client: Optional[ControlledRPCClient] = None) -> dict[str, Any]:
    # No online collection is enabled by this deliverable. The injection point supports isolated fake-opener tests.
    if not offline_mode:
        raise ValueError("This run is frozen offline; separate RPC authorization and window freeze are required")
    client = rpc_client or ControlledRPCClient()
    candidates = parse_official_candidates()
    coverage = interval_coverage((0, 0), [])
    # No non-Morpho getLogs intervals exist in the frozen evidence ledger.
    coverage = {"target_window_utc": "2026-10-03T20:45:00Z/2026-10-10T20:45:00Z",
                "target_blocks": "UNKNOWN", "ledger_intervals": [], "covered_blocks": 0,
                "coverage_pct": 0.0, "status": "UNCOVERED_OR_UNKNOWN",
                "evidence": "本次没有非Morpho eth_getLogs区间记录；未测跨度限制。"}
    verdict, verdict_reason = assemble_g015_verdict(0.0, None, None)
    source_facts = []
    for f in sorted(SOURCE_DIR.iterdir()):
        if f.is_file() and f.name != "source_retrieval.json":
            source_facts.append({"path": str(f), "sha256": sha256_file(f), "bytes": f.stat().st_size})
    # Imported Morpho data are cited as historical comparison inputs, not recalculated or asserted as this window's evidence.
    morpho_sources = []
    for p in [Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002/reconciled_morpho_liquidations.json"),
              Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002/last7d_morpho_liq_events.json")]:
        time_range: dict[str, Any] = {"timestamp_min_utc": "UNKNOWN", "timestamp_max_utc": "UNKNOWN"}
        if p.exists():
            try:
                items = json.loads(p.read_text()); timestamps = [x.get("timestamp") for x in items if isinstance(x, dict) and isinstance(x.get("timestamp"), (int, float))]
                if timestamps:
                    time_range = {"timestamp_min_utc": datetime.fromtimestamp(min(timestamps), timezone.utc).isoformat(),
                                  "timestamp_max_utc": datetime.fromtimestamp(max(timestamps), timezone.utc).isoformat()}
            except (ValueError, OSError, TypeError):
                pass
        morpho_sources.append({"path": str(p), "exists": p.exists(), "sha256": sha256_file(p) if p.exists() else "UNKNOWN",
                               "bytes": p.stat().st_size if p.exists() else "UNKNOWN", **time_range,
                               "role": "historical Morpho/wsNET comparison only; not R045b non-Morpho samples"})
    comparison_sources = [{"id": key, "path": str(path), "sha256": sha256_file(path) if path.exists() else "UNKNOWN",
                           "exists": path.exists(), "bytes": path.stat().st_size if path.exists() else "UNKNOWN"}
                          for key, path in COMPARISON_PATHS.items()]
    summary = {"task": "R045b-luna-medium", "chain_id": 4663, "assignment_utc": ASSIGNMENT_UTC,
               "scope_anomaly": {"status": "ESCALATE", "detail": "一次初始宽域rg地址搜索读取并命中R029-phase2/rpc_raw/alchemy.jsonl；该内容未用于研究指标或证据，后续排除。"},
               "window_utc": {"start_inclusive": "2026-10-03T20:45:00Z", "end_exclusive": ASSIGNMENT_UTC,
                              "target_seconds": 604800, "observed_head": "UNKNOWN", "observed_start_block": "UNKNOWN"},
               "rpc": {"alias": client.alias, "request_count_this_run": 0, "persisted_count_lower_bound": client.persisted_count,
                       "minimum_prior_consumption": BASELINE_MIN, "actual_prior_consumption": "UNKNOWN",
                       "element_cap": client.max_elements, "max_rps": 0.5, "timeout_seconds": TIMEOUT_S,
                       "rate_limited_latched": client.rate_limited_latched},
               "protocol_candidates": candidates,
               "non_morpho_metrics": {"events_7d": "UNKNOWN", "liquidators": "UNKNOWN", "net_cashflow_minus_gas_usd": "UNKNOWN",
                                      "minimum_participation_capital_usd": "UNKNOWN", "active_debt": "UNKNOWN",
                                      "real_samples_count": 0, "real_samples": []},
               "coverage_ledger": coverage,
               "morpho_wsnet_comparison_inputs": morpho_sources,
               "comparison_documents": comparison_sources,
               "economic_comparison": {"net_usd_per_day": "UNKNOWN", "infrastructure_cost_usd_per_day": "UNKNOWN",
                                       "difference_usd_per_day": "UNKNOWN", "ratio": "UNKNOWN"},
               "verdict": verdict, "verdict_reason": verdict_reason,
               "degeneracy": {"status": "DEGENERATE", "reason": "非Morpho事件样本数0；覆盖率及经济总判不满足判据。"},
               "official_source_snapshots": source_facts}
    summary_path = OUT_DIR / "summary.json"; summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    with (OUT_DIR / "protocols_summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["protocol", "address", "chain_id_evidence", "official_address_evidence", "deployed_status", "events_7d", "liquidators_7d", "active_debt_usd", "net_cashflow_minus_gas_usd", "minimum_participation_capital_usd", "coverage_pct", "coverage_status", "source_url", "retrieved_utc", "source_sha256"]); w.writeheader()
        w.writerows([{k: c.get(k) for k in w.fieldnames} for c in candidates])
    detail = {"candidates": candidates, "non_morpho_samples": [], "missing_evidence": ["bounded event scan", "active debt reads", "per-tx cashflow/gas", "minimum executable capital", "same-scale infra cost"]}
    (OUT_DIR / "protocols_manifest.json").write_text(json.dumps(detail, indent=2, ensure_ascii=False))
    # Manifest records frozen inputs including capture metadata and exact source SHA values.
    inputs = []
    for p in [SOURCE_DIR / "source_retrieval.json", *[x for x in SOURCE_DIR.iterdir() if x.is_file()], *[Path(x["path"]) for x in morpho_sources if x["exists"]], *[Path(x["path"]) for x in comparison_sources if x["exists"]]]:
        if p.exists() and all(x["path"] != str(p) for x in inputs):
            inputs.append({"path": str(p), "sha256": sha256_file(p), "bytes": p.stat().st_size,
                           "modified_utc": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()})
    outputs = [summary_path, OUT_DIR / "protocols_summary.csv", OUT_DIR / "protocols_manifest.json"]
    manifest = {"task": "R045b-luna-medium", "generated_utc": datetime.now(timezone.utc).isoformat(),
                "source_retrieval": json.loads((SOURCE_DIR / "source_retrieval.json").read_text()), "inputs": inputs,
                "window": summary["window_utc"], "coverage_ledger": coverage,
                "rpc_counter": {"alias": client.alias, "state_path": str(client.state_path), "persisted_count_lower_bound": client.persisted_count,
                                "baseline_minimum": BASELINE_MIN, "state_sha256": sha256_file(client.state_path) if client.state_path.exists() else "UNKNOWN"},
                "outputs": [{"path": str(p), "sha256": sha256_file(p), "bytes": p.stat().st_size} for p in outputs]}
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    report_lines = [
        f"[{summary['scope_anomaly']['status']}] R045b 有界借贷/CDP清算证据审计",
        f"- 口径：RH chainId={summary['chain_id']}；任务截止={summary['assignment_utc']}；窗口={summary['window_utc']['start_inclusive']}至{summary['window_utc']['end_exclusive']}。",
        "- 范围有限，不声称穷尽全链；本轮离线运行，RPC请求数=0，rh_drpc历史消耗≥21、实际值UNKNOWN。",
        f"- 安全范围记录：{summary['scope_anomaly']['detail']}",
        f"- 官方候选地址与部署来源：{len(candidates)}项；地址仅在官方原文含4663和地址时列为确认：",
    ]
    for x in candidates:
        report_lines.append(f"  - {x['protocol']}: {x['address']} / official chainId={x['chain_id_evidence']} address={x['official_address_evidence']} / live={x['deployed_status']} / {x['source_url']} / SHA256={x['source_sha256']} / retrieved={x['retrieved_utc']}")
    report_lines.extend([
        f"- 范围限制：LENDS={candidates[0].get('morpho_relationship','UNKNOWN')}；ArrowLend={candidates[1].get('liquidation_scope','UNKNOWN')}；Liquidium={candidates[2].get('liquidation_scope','UNKNOWN')}。",
        f"- 非Morpho七日事件、清算者、净现金流减gas、最小资金、活跃负债：均UNKNOWN；真实样本={summary['non_morpho_metrics']['real_samples_count']}，因此无txhash/block/log索引案例可列。",
        f"- 覆盖ledger：实际区间={len(coverage['ledger_intervals'])}；覆盖={coverage['covered_blocks']}/{coverage['target_blocks']} blocks；覆盖率={coverage['coverage_pct']}%；状态={coverage['status']}。跨度限额未测，UNKNOWN。",
        f"- Morpho/wsNET仅对照既有机制与研究边界，未重算/未引作本次样本：{', '.join(x['path'] for x in comparison_sources[:3])}；SHA见manifest。",
        f"- Morpho归档输入时间戳范围（只核覆盖）：{morpho_sources[0]['timestamp_min_utc']}至{morpho_sources[0]['timestamp_max_utc']}；未覆盖本任务截止时的实时状态。",
        f"- 经济比较：净利={summary['economic_comparison']['net_usd_per_day']} USD/day；基建成本={summary['economic_comparison']['infrastructure_cost_usd_per_day']} USD/day；差额/比率UNKNOWN。",
        f"- 判据退化={summary['degeneracy']['status']}：{summary['degeneracy']['reason']}",
        f"- G015裁决：{summary['verdict']}；{summary['verdict_reason']}",
        "- 补证条件：冻结任务窗口的非Morpho日志区间、债务语义读取与逐笔receipt现金流/gas；成本同按日折算后重判。",
        f"- 可复跑：python3 tools/onchain_research/r045b_collector.py；单测：python3 -m unittest -v tools.onchain_research.test_r045b_collector。",
        f"- manifest SHA256={sha256_file(OUT_DIR / 'manifest.json')}; summary SHA256={sha256_file(summary_path)}。",
    ])
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(report_lines) + "\n")
    if len(report_lines) > 30:
        raise RuntimeError(f"Generated report exceeds 30 lines: {len(report_lines)}")
    return summary


if __name__ == "__main__":
    s = run_collection_and_analysis()
    print(f"R045b offline analysis complete; candidates={len(s['protocol_candidates'])}; nonMorpho_samples={s['non_morpho_metrics']['real_samples_count']}; coverage={s['coverage_ledger']['coverage_pct']}%; verdict={s['verdict']}")
