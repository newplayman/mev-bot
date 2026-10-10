#!/usr/bin/env python3
"""R045b2 bounded on-chain census and liquidation scanner for RH (4663).

Executes reproducible, bounded on-chain deployment and liquidation measurement
for the 4 candidate protocols: LENDS, ArrowLend, Liquidium WTF, and Gage.
Strictly respects rate limits (<=0.5 rps), element budget (<=1500), and quota latches.
"""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from Crypto.Hash import keccak

# Pinned Constants
CHAIN_ID = 4663
CHAIN_ID_HEX = "0x1237"
RPC_ALIAS = "rh_pocket"
RPC_URL = "https://robinhood.api.pocket.network"
SECONDARY_ALIAS = "rh_drpc"
SECONDARY_URL = "https://robinhood.drpc.org"

MAX_ELEMENTS = 1500
BASELINE_PRIOR_CALLS = 21
TIMEOUT_S = 15
MIN_INTERVAL_S = 2.05  # Ensures <= 0.5 rps

ALLOWED_METHODS = {
    "eth_chainId",
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getCode",
    "eth_getLogs",
    "eth_getTransactionReceipt",
    "eth_getTransactionByHash",
    "eth_call",
}

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045b2-luna-medium/data")
SOURCE_DIR = Path("/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045b2/data/sources")
REPORT_PATH = Path("ops/t2/liq/REPORT-R045B2.md")

CANDIDATES = [
    {
        "protocol": "LENDS",
        "address": "0x1d8Ed34e0c8E98443a0839B38a43AE2A4E8EdBc6",
        "source_file": "lends_README.md",
        "source_url": "https://raw.githubusercontent.com/LendsProtocol/contracts/main/README.md",
        "official_role": "Morpho vault wrapper / Lending protocol",
        "is_independent_lending": False,
        "note": "LENDS官方是Morpho vault，不能当独立借贷协议；无独立借贷清算ABI。",
    },
    {
        "protocol": "ArrowLend",
        "address": "0x562ac0d6d140b6e285ACbe2ad642C8c32E1D7dA6",
        "source_file": "arrowlend_README.md",
        "source_url": "https://raw.githubusercontent.com/Arrowlend/arrowlend/main/README.md",
        "official_role": "ArrowLend Pool (aUSDG)",
        "is_independent_lending": True,
        "event_kind": "liquidation",
        "note": "官方冻结材料确认候选地址；事件声明文件缺失，topic与事件分类保持UNKNOWN。",
    },
    {
        "protocol": "Liquidium WTF",
        "address": "0x853918Ed9f97944ed50Dc50f3C9Fc50469ba7B02",
        "implementation": "0x24C19ebC293B3DAF977404d26a9e0b03A60d5055",
        "source_file": "liquidium_contracts.html",
        "source_url": "https://liquidium.wtf/contracts",
        "official_role": "Loan proxy",
        "is_independent_lending": True,
        "note": "官方资料列出claimDefault(uint256)；属于违约claim，不能自动混为抵押清算；缺verified ABI JSON，topic UNKNOWN。",
    },
    {
        "protocol": "Gage",
        "address": "0x3D979740785ABd8b7Dd5c2Ff7Bf100CBe86fcBDF",
        "source_file": "gage_4663.json",
        "source_url": "https://raw.githubusercontent.com/DebenLabs/gage-protocol/main/launch/live/4663.json",
        "official_role": "DealVault",
        "is_independent_lending": True,
        "note": "官方DealVault为挂单借贷/拍卖市场；包含违约Claimed(uint256)事件。",
    },
]


def sha256_file(path: Path) -> str:
    """Compute sha256 digest of a local file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def calc_keccak256_topic(canonical_signature: str) -> str:
    """Calculate Ethereum keccak256 topic for a canonical event signature."""
    k = keccak.new(digest_bits=256)
    k.update(canonical_signature.encode("utf-8"))
    return "0x" + k.hexdigest()


def canonical_event_signature(event: Dict[str, Any]) -> str:
    """Canonicalize a frozen ABI event object, including tuple components."""
    def typ(item: Dict[str, Any]) -> str:
        t = item["type"]
        if not t.startswith("tuple"):
            return t
        return "(" + ",".join(typ(c) for c in item["components"]) + ")" + t[len("tuple"):]
    if event.get("type") != "event" or not isinstance(event.get("inputs"), list):
        raise ValueError("not an ABI event")
    return event["name"] + "(" + ",".join(typ(i) for i in event["inputs"]) + ")"


def abi_topic_map(abi_bytes: bytes) -> Dict[str, Dict[str, Any]]:
    """Build runtime topics from ABI bytes."""
    abi = json.loads(abi_bytes)
    if not isinstance(abi, list):
        raise ValueError("ABI root must be an array")
    out: Dict[str, Dict[str, Any]] = {}
    for event in (x for x in abi if isinstance(x, dict) and x.get("type") == "event"):
        sig = canonical_event_signature(event)
        topic = calc_keccak256_topic(sig)
        if topic in out:
            raise ValueError("duplicate ABI event signature")
        out[topic] = {"signature": sig, "event": event}
    return out


def event_layout_valid(log: Dict[str, Any], event: Dict[str, Any]) -> bool:
    """Validate indexed topic count and static ABI data word count."""
    try:
        inputs = event["inputs"]
        if len(log.get("topics", [])) != 1 + sum(bool(x.get("indexed")) for x in inputs):
            return False
        data = log.get("data", "0x")
        if not isinstance(data, str) or not data.startswith("0x") or len(data[2:]) % 64:
            return False
        nonindexed = [x for x in inputs if not x.get("indexed")]
        if any(x.get("type", "").startswith(("tuple", "bytes", "string")) for x in nonindexed):
            return True
        return len(data[2:]) == 64 * len(nonindexed)
    except (KeyError, TypeError):
        return False


def coverage_from_query_outcomes(target: Tuple[int, int], outcomes: List[Dict[str, Any]], address: str) -> Dict[str, Any]:
    """Derive coverage for one address only from successful array-filter RPC outcomes."""
    spans = []
    key = address.lower()
    for item in outcomes:
        filt = item.get("filter", {})
        addrs = filt.get("address", [])
        if isinstance(addrs, str):
            addrs = [addrs]
        if item.get("success") is True and isinstance(item.get("result"), list) and any(str(a).lower() == key for a in addrs):
            spans.append((int(filt["fromBlock"], 16), int(filt["toBlock"], 16)))
    return interval_coverage(target, spans)


def execution_net_usd(transfers: List[Dict[str, Any]], execution_addresses: List[str], gas_used: Optional[int], gas_price_wei: Optional[int], usd_per_eth: Optional[float], native_trace_complete: bool = False) -> Tuple[Optional[float], str]:
    """Compute transfer net less gas only when all valuation evidence is present."""
    if gas_used is None or gas_price_wei is None or usd_per_eth is None:
        return None, "UNKNOWN: gas or same-block USD price missing"
    if not native_trace_complete:
        return None, "UNKNOWN: native trace completeness not established"
    accounts = {a.lower() for a in execution_addresses}
    if any(tx.get("usd_value") is None for tx in transfers if tx.get("from", "").lower() in accounts or tx.get("to", "").lower() in accounts):
        return None, "UNKNOWN: token USD values missing"
    token_net = 0.0
    for tx in transfers:
        value = float(tx.get("usd_value", 0.0))
        if tx.get("from", "").lower() in accounts:
            token_net -= value
        if tx.get("to", "").lower() in accounts:
            token_net += value
    # Native balance changes require trace evidence; do not infer them from tx.value.
    if any(tx.get("token") == "NATIVE" for tx in transfers):
        return None, "UNKNOWN: native trace required"
    gas_usd = gas_used * gas_price_wei / 1e18 * usd_per_eth
    return token_net - gas_usd, "CALCULATED"


def receipt_matches_log(receipt: Any, log: Dict[str, Any]) -> bool:
    """Require successful receipt identity and exact address/logIndex/topic match."""
    if not isinstance(receipt, dict) or receipt.get("status") != "0x1":
        return False
    if str(receipt.get("transactionHash", "")).lower() != str(log.get("transactionHash", "")).lower():
        return False
    if str(receipt.get("blockNumber", "")).lower() != str(log.get("blockNumber", "")).lower():
        return False
    return any(
        isinstance(x, dict)
        and str(x.get("address", "")).lower() == str(log.get("address", "")).lower()
        and str(x.get("logIndex", "")).lower() == str(log.get("logIndex", "")).lower()
        and x.get("topics") == log.get("topics")
        for x in receipt.get("logs", [])
    )


def replay_raw_evidence(data_dir: Path, report_path: Optional[Path] = None) -> Dict[str, Any]:
    """Rebuild coverage, deployments and unknown address-log CSV from saved raw bytes only."""
    raw_path = data_dir / "raw_rpc_log.jsonl"
    rows = [json.loads(line) for line in raw_path.read_text().splitlines() if line.strip()]
    by_count = {int(row["count"]): row for row in rows}
    responses: Dict[int, Any] = {}
    for count, row in by_count.items():
        path = row.get("response_path")
        if not path or not Path(path).is_file():
            continue
        raw = Path(path).read_bytes()
        if row.get("response_sha256") and hashlib.sha256(raw).hexdigest() != row["response_sha256"]:
            raise ValueError(f"response SHA mismatch at count={count}")
        try:
            responses[count] = json.loads(raw)
        except json.JSONDecodeError:
            continue
        request_path=row.get("request_path")
        if not request_path or not Path(request_path).is_file():
            raise ValueError(f"request bytes missing at count={count}")
        request=json.loads(Path(request_path).read_bytes())
        if request.get("method")!=row.get("method") or request.get("params")!=row.get("params") or request.get("id")!=count:
            raise ValueError(f"request bytes do not match raw log at count={count}")
    def result(row: Dict[str, Any]) -> Any:
        response = responses.get(int(row["count"]))
        return response.get("result") if isinstance(response, dict) and "error" not in response else None
    chain = next((result(r) for r in rows if r["method"] == "eth_chainId" and result(r) is not None), None)
    head_hex = next((result(r) for r in rows if r["method"] == "eth_blockNumber" and result(r) is not None), None)
    head_number = int(head_hex, 16) if isinstance(head_hex, str) else None
    head_row = next((r for r in rows if r["method"] == "eth_getBlockByNumber" and r.get("params", [None])[0] == head_hex), None)
    head_obj = result(head_row) if head_row else None
    deployments = []
    for candidate in CANDIDATES:
        row = next((r for r in rows if r["method"] == "eth_getCode" and r.get("params", [None])[0].lower() == candidate["address"].lower()), None)
        code = result(row) if row else None
        status, _, nbytes = verify_deployment_code(code)
        deployments.append({"protocol": candidate["protocol"], "address": candidate["address"], "status": status, "bytecode_bytes": nbytes})
    log_rows = [r for r in rows if r["method"] == "eth_getLogs"]
    spans = []
    all_logs = []
    per_address: Dict[str, List[Tuple[int,int]]] = {c["address"].lower(): [] for c in CANDIDATES}
    for row in log_rows:
        filt = row.get("params", [{}])[0]
        addresses = filt.get("address", [])
        if isinstance(addresses, str): addresses = [addresses]
        payload = result(row)
        if not isinstance(payload, list): continue
        a,b=int(filt["fromBlock"],16),int(filt["toBlock"],16)
        spans.append((a,b))
        for address in addresses:
            if address.lower() in per_address:
                per_address[address.lower()].append((a,b))
        all_logs.extend(payload)
    if log_rows:
        filters=[r.get("params", [{}])[0] for r in log_rows]
        target=(min(int(f["fromBlock"],16) for f in filters), max(int(f["toBlock"],16) for f in filters))
    else: target=(0,-1)
    unique={}
    for log in all_logs:
        key=(str(log.get("transactionHash","")).lower(),str(log.get("logIndex"," ")).lower())
        unique[key]=log
    event_rows=[]
    sample_checks=[]
    for log in unique.values():
        address=str(log.get("address","")).lower()
        candidate=next((c for c in CANDIDATES if c["address"].lower()==address),None)
        if candidate:
            event_rows.append({"protocol":candidate["protocol"],"type":"UNKNOWN_ABI_OR_ADDRESS_MAPPING","tx_hash":log.get("transactionHash"),"block_number":int(log.get("blockNumber","0"),16),"log_index":int(log.get("logIndex","0"),16),"topic0":(log.get("topics") or ["UNKNOWN"])[0],"liquidator":"UNKNOWN"})
    for log in list(unique.values())[:3]:
        receipt_row=next((r for r in rows if r["method"]=="eth_getTransactionReceipt" and r.get("params")==[log.get("transactionHash")]),None)
        receipt=result(receipt_row) if receipt_row else None
        sample_checks.append({"tx_hash":log.get("transactionHash"),"address":log.get("address"),"block_number":log.get("blockNumber"),"log_index":log.get("logIndex"),"receipt_status":receipt.get("status") if isinstance(receipt,dict) else "UNKNOWN","gas_used":receipt.get("gasUsed") if isinstance(receipt,dict) else "UNKNOWN","receipt_log_match":receipt_matches_log(receipt,log)})
    coverage=interval_coverage(target,spans)
    inherited=min((int(r["count"]) for r in rows),default=1)-1
    current=max((int(r["count"]) for r in rows),default=inherited)-inherited
    verdict, reason=assemble_g015_verdict(coverage.get("coverage_pct"),None,None)
    mapping={"LENDS":"OFFICIAL_VAULT_ADDRESS_CONFIRMED_MORPHO_NOT_INDEPENDENT_ABI_UNKNOWN","ArrowLend":"OFFICIAL_CANDIDATE_ADDRESS_CONFIRMED_EVENT_ABI_UNKNOWN","Liquidium WTF":"CANDIDATE_ADDRESS_CONFIRMED_PROXY_IMPLEMENTATION_AND_ABI_UNKNOWN","Gage":"OFFICIAL_4663_MANIFEST_ADDRESS_CONFIRMED_EVENT_ABI_UNKNOWN"}
    boundary_row=next((r for r in rows if r["method"]=="eth_getBlockByNumber" and r.get("params",[None])[0]==hex(target[0])),None)
    boundary=result(boundary_row) if boundary_row else None
    budget_path=data_dir/"rpc_budget_state.json"
    budget_state=json.loads(budget_path.read_text()) if budget_path.is_file() else {}
    summary={"chain_id":int(chain,16) if isinstance(chain,str) else None,"head":{"block_number":head_number,"timestamp":int(head_obj["timestamp"],16) if isinstance(head_obj,dict) else None},"window_start":{"block_number":target[0],"timestamp":int(boundary["timestamp"],16) if isinstance(boundary,dict) else None},"target_interval":target,"target_7d_status":"NOT_SCANNED_BUDGET_PRIORITIZED_24H","deployments":deployments,"abi_address_mapping_status":mapping,"coverage":coverage,"coverage_by_address":{c["protocol"]:interval_coverage(target,per_address[c["address"].lower()]) for c in CANDIDATES},"unique_unknown_address_logs":len(event_rows),"receipt_sample_checks":sample_checks,"rpc":{"new_raw_calls":len(rows),"inherited_prior_b2_calls":inherited,"b2_cumulative_calls":inherited+len(rows),"persisted_total_lower_bound":int(budget_state.get("persisted_total_calls",inherited+len(rows))),"quota_latched":bool(budget_state.get("rate_limited_latched",False)),"errors_in_raw":sum(1 for r in rows if "jsonrpc_error" in r or r.get("status")=="error")},"events":{"verified_liquidation":0,"verified_default_claim":0,"verified_auction":0,"unknown_abi_logs":len(event_rows),"unique_liquidators":"UNKNOWN","top1_share":"UNKNOWN","samples_degenerate":0<2},"economics":{"net_usd_per_day":"UNKNOWN","cost_usd_per_day":"UNKNOWN","reason":"execution-address Transfer linkage, native trace, same-block USD price, minimum capital and active-debt accounting unavailable"},"verdict":verdict,"verdict_reason":reason,"rpc_rows":len(rows),"response_sha_verified":len(responses)}
    replay_dir=data_dir/"replay"
    replay_dir.mkdir(parents=True,exist_ok=True)
    (replay_dir/"summary.json").write_text(json.dumps(summary,indent=2,ensure_ascii=False))
    ledger={"target_interval":target,"coverage":coverage,"attempted":[(int(r.get("params",[{}])[0]["fromBlock"],16),int(r.get("params",[{}])[0]["toBlock"],16)) for r in log_rows],"successful":spans}
    (replay_dir/"ledger.json").write_text(json.dumps(ledger,indent=2,ensure_ascii=False))
    with (replay_dir/"events.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=["protocol","type","tx_hash","block_number","log_index","topic0","liquidator"]);writer.writeheader();writer.writerows(event_rows)
    retrieval=SOURCE_DIR/"source_retrieval.json"
    if retrieval.is_file():
        retrieval_items=json.loads(retrieval.read_text())
        summary["official_frozen_sources"]={"path":str(retrieval),"sha256":sha256_file(retrieval),"bytes":retrieval.stat().st_size,"ABI_files_available": all((SOURCE_DIR/name).is_file() for name in ("ArrowLendPool.sol","IDealVault.sol")),"files":[{"name":x["name"],"url":x["url"],"retrieved_utc":x["retrieved_utc"],"declared_sha256":x["sha256"],"actual_sha256":sha256_file(retrieval.parent/x["name"])} for x in retrieval_items if (retrieval.parent/x["name"]).is_file()]}
    summary["unknown_logs_by_protocol"]={c["protocol"]:sum(1 for e in event_rows if e["protocol"]==c["protocol"]) for c in CANDIDATES}
    summary_path=replay_dir/"summary.json"
    summary_path.write_text(json.dumps(summary,indent=2,ensure_ascii=False))
    summary["rpc"].update({"endpoint":RPC_ALIAS,"element_cap":MAX_ELEMENTS,"remaining_budget":max(0,MAX_ELEMENTS-summary["rpc"]["b2_cumulative_calls"]),"other_B_history_lower_bound":21})
    summary["rpc"]["json_rpc_error_codes"]={}
    for row in rows:
        response=responses.get(int(row["count"]),{})
        error=response.get("error") if isinstance(response,dict) else None
        if error is not None:
            code=str(error.get("code","UNKNOWN"));summary["rpc"]["json_rpc_error_codes"][code]=summary["rpc"]["json_rpc_error_codes"].get(code,0)+1
    summary_path.write_text(json.dumps(summary,indent=2,ensure_ascii=False))
    if report_path is not None:
        write_replay_report(summary, report_path)
    artifact_paths=[summary_path,replay_dir/"ledger.json",replay_dir/"events.csv"]
    if report_path is not None: artifact_paths.append(report_path)
    for name in ("commands.txt","commands.stdout.txt","tests.stdout.txt","replay.stdout.txt","watchdog.json","rpc_budget_state.json"):
        candidate=data_dir/name
        if candidate.is_file(): artifact_paths.append(candidate)
    manifest={"mode":"offline_replay_no_network","source_raw_log":{"path":str(raw_path),"sha256":sha256_file(raw_path),"rows":len(rows)},"raw_payloads":[{"count":int(r["count"]),"request_path":r.get("request_path"),"request_sha256":sha256_file(Path(r["request_path"])),"response_path":r.get("response_path"),"response_sha256":sha256_file(Path(r["response_path"]))} for r in rows if r.get("request_path") and r.get("response_path")],"code_sha256":sha256_file(Path(__file__)),"replay_outputs":[{"path":str(p),"sha256":sha256_file(p),"bytes":p.stat().st_size} for p in (summary_path,replay_dir/"ledger.json",replay_dir/"events.csv")]}
    commit=subprocess.run(["git","rev-parse","HEAD"],capture_output=True,text=True,check=False).stdout.strip()
    manifest["code_commit"]=commit or "UNKNOWN"
    manifest["artifacts"]=[{"path":str(p),"sha256":sha256_file(p),"bytes":p.stat().st_size} for p in artifact_paths]
    (replay_dir/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False))
    (data_dir/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False))
    return summary


def write_replay_report(summary: Dict[str, Any], path: Path) -> None:
    """Render the bounded decision report from replay-derived variables."""
    rpc=summary["rpc"]; cov=summary["coverage"]
    entries=["[DONE] R045b2 replay-derived bounded report",
             f"- Chain={summary['chain_id']} frozen head={summary['head']['block_number']} timestamp={summary['head']['timestamp']}.",
             f"- UTC window start={datetime.fromtimestamp(summary['window_start']['timestamp'],timezone.utc).isoformat() if summary['window_start']['timestamp'] else 'UNKNOWN'}; end={datetime.fromtimestamp(summary['head']['timestamp'],timezone.utc).isoformat() if summary['head']['timestamp'] else 'UNKNOWN'}.",
             f"- Raw evidence interval=[{summary['target_interval'][0]},{summary['target_interval'][1]}]; coverage={cov['covered_blocks']}/{cov['target_blocks']} ({cov['coverage_pct']}%); gaps={len(cov['gaps'])}.",
             f"- RPC={rpc['endpoint']}; old carried B2 calls={rpc['inherited_prior_b2_calls']}; this run new raw calls={rpc['new_raw_calls']}; B2 cumulative={rpc['b2_cumulative_calls']}/1500; remaining={rpc['remaining_budget']}; persisted lower bound={rpc['persisted_total_lower_bound']}; other B history≥{rpc['other_B_history_lower_bound']}; JSON-RPC errors={rpc['errors_in_raw']} {rpc['json_rpc_error_codes']}; quota latch={rpc['quota_latched']}."]
    for d in summary["deployments"]:
        entries.append(f"- {d['protocol']} {d['address']} getCode={d['status']} bytes={d['bytecode_bytes']}; ABI/address mapping={summary['abi_address_mapping_status'][d['protocol']]}.")
    for name,c in summary["coverage_by_address"].items():
        entries.append(f"- {name} coverage={c['covered_blocks']}/{c['target_blocks']} ({c['coverage_pct']}%); gaps={len(c['gaps'])}.")
    ev=summary["events"]
    entries.append(f"- ABI-classified verified events: liquidation={ev['verified_liquidation']}; default-claim={ev['verified_default_claim']}; auction={ev['verified_auction']}; UNKNOWN ABI logs={ev['unknown_abi_logs']}; liquidators/top1=UNKNOWN.")
    entries.append(f"- Liquidium claimDefault semantic class is not derived from candidate address alone; deployment ABI mapping remains {summary['abi_address_mapping_status']['Liquidium WTF']}.")
    entries.append(f"- 7d target={summary['target_7d_status']}; this 24h-bounded measurement is not an exhaustive RH market census.")
    entries.append("- Event-type denominators are UNKNOWN where official frozen ABI bytes and exact event mapping are absent; address-log coverage is not event-type proof.")
    missing_abi_sources=[name for name in ("ArrowLendPool.sol","IDealVault.sol") if name not in {x.get("name") for x in summary.get("official_frozen_sources",{}).get("files",[])}]
    entries.append(f"- Frozen bundle missing event declarations={missing_abi_sources}; official liquidation/claim topic tests and decoding remain UNKNOWN.")
    entries.append(f"- UNKNOWN address logs by candidate={summary['unknown_logs_by_protocol']}.")
    for s in summary["receipt_sample_checks"]:
        entries.append(f"- Raw case tx={s['tx_hash']} block={s['block_number']} log={s['log_index']} receipt_status={s['receipt_status']} gasUsed={s['gas_used']} receipt_log_match={s['receipt_log_match']}.")
    entries.append(f"- Economics: net={summary['economics']['net_usd_per_day']} USD/day; cost={summary['economics']['cost_usd_per_day']} USD/day; reason={summary['economics']['reason']}.")
    entries.append(f"- Degeneracy: {'DEGENERATE' if summary['events']['samples_degenerate'] else 'SAMPLE_COUNT_AT_LEAST_2'}; removed from total decision; verdict={summary['verdict']}; {summary['verdict_reason']}")
    entries.append(f"- Zero verified event counts can reflect ABI/mapping uncertainty or {cov['coverage_pct']}% block coverage; they do not show zero chain opportunity.")
    entries.append(f"- Replay evidence: data/replay/summary.json, ledger.json, events.csv, manifest.json; frozen-source inventory SHA={summary.get('official_frozen_sources',{}).get('sha256','UNKNOWN')}.")
    entries.append("- 结论为负是可接受、甚至预期的结果；没有可达净利与同尺度成本证据时保持低成本待命。")
    if len(entries)>30: raise ValueError(f"report has {len(entries)} lines")
    path.write_text("\n".join(entries)+"\n",encoding="utf-8")


class ControlledRPCClient:
    """Durable, rate-limited, quota-latched RPC client for Robinhood Chain."""

    def __init__(
        self,
        rpc_url: str = RPC_URL,
        alias: str = RPC_ALIAS,
        max_elements: int = MAX_ELEMENTS,
        min_interval_s: float = MIN_INTERVAL_S,
        state_path: Optional[Path] = None,
        raw_log_path: Optional[Path] = None,
        custom_opener: Optional[Callable] = None,
        baseline_prior_calls: int = BASELINE_PRIOR_CALLS,
    ):
        if alias != RPC_ALIAS or rpc_url != RPC_URL:
            raise ValueError(f"Collector is pinned to {RPC_ALIAS}; endpoint rotation is prohibited")
        self.rpc_url = rpc_url
        self.alias = alias
        self.max_elements = max_elements
        self.min_interval_s = min_interval_s
        self.custom_opener = custom_opener
        self.state_path = state_path or OUT_DIR / "rpc_budget_state.json"
        self.raw_log_path = raw_log_path or OUT_DIR / "raw_rpc_log.jsonl"
        self.raw_dir = self.raw_log_path.parent / "raw_rpc"

        self.last_call_time = 0.0
        self.next_allowed_epoch = 0.0
        self.baseline_prior_calls = baseline_prior_calls
        self.this_run_requests = 0
        self.persisted_total_calls = baseline_prior_calls
        self.rate_limited_latched = False
        self.latch_reason: Optional[str] = None
        self.chain_verified = False
        self.errors = 0
        self.consecutive_errors = 0

        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text())
                self.persisted_total_calls = int(state.get("persisted_total_calls", baseline_prior_calls))
                self.this_run_requests = int(state.get("this_run_requests", 0))
                self.rate_limited_latched = bool(state.get("rate_limited_latched", False))
                self.latch_reason = state.get("latch_reason")
                self.errors = int(state.get("errors", 0))
                self.consecutive_errors = int(state.get("consecutive_errors", 0))
                self.next_allowed_epoch = float(state.get("next_allowed_epoch", 0.0))
            except Exception as e:
                raise RuntimeError(f"Unreadable durable RPC budget file ({e}); refusing calls")
        else:
            self._save_state()

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "alias": self.alias,
            "rpc_url": self.rpc_url,
            "max_elements": self.max_elements,
            "baseline_prior_calls": self.baseline_prior_calls,
            "this_run_requests": self.this_run_requests,
            "persisted_total_calls": self.persisted_total_calls,
            "rate_limited_latched": self.rate_limited_latched,
            "latch_reason": self.latch_reason,
            "errors": self.errors,
            "consecutive_errors": self.consecutive_errors,
            "next_allowed_epoch": self.next_allowed_epoch,
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(self.state_path)

    def _record_log(self, entry: Dict[str, Any]) -> None:
        self.raw_log_path.parent.mkdir(parents=True, exist_ok=True)
        if hasattr(self, "current_request_path"):
            entry.setdefault("request_path", str(self.current_request_path))
            entry.setdefault("request_sha256", self.current_request_sha256)
        with self.raw_log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    @staticmethod
    def _is_quota_error(text: str) -> bool:
        t = text.lower()
        return any(
            x in t
            for x in (
                "429",
                "quota",
                "rate limit",
                "rate-limit",
                "too many requests",
                "limit exceeded",
                "exceeded its compute",
            )
        )

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in ALLOWED_METHODS:
            raise ValueError(f"Method not allowed: {method}")
        if self.rate_limited_latched:
            raise RuntimeError(f"RPC quota latch is set: {self.latch_reason}")
        if self.consecutive_errors >= 10:
            raise RuntimeError(f"Too many consecutive RPC errors ({self.consecutive_errors}); stopping")
        if not self.chain_verified and method != "eth_chainId":
            raise RuntimeError("eth_chainId 4663 verification must precede every other RPC method")
        if self.this_run_requests + 1 > self.max_elements:
            raise RuntimeError(f"Task element budget exhausted ({self.max_elements})")

        # Durable pre-increment before dispatch
        self.persisted_total_calls += 1
        self.this_run_requests += 1
        self._save_state()

        dispatch_epoch = max(time.time(), self.next_allowed_epoch)
        delay = dispatch_epoch - time.time()
        self.next_allowed_epoch = dispatch_epoch + self.min_interval_s
        self._save_state()

        if delay > 0:
            time.sleep(delay)

        body = json.dumps({
            "jsonrpc": "2.0",
            "id": self.this_run_requests,
            "method": method,
            "params": params,
        }).encode("utf-8")

        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "r045b2-collector/1.0",
            },
        )

        start = time.monotonic()
        started_utc = datetime.now(timezone.utc).isoformat()
        count = self.this_run_requests
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        req_path = self.raw_dir / f"{count:06d}.request.json"
        req_path.write_bytes(body)
        self.current_request_path = req_path
        self.current_request_sha256 = hashlib.sha256(body).hexdigest()
        try:
            if self.custom_opener:
                response = self.custom_opener(req)
                raw_b = response.read()
                status = getattr(response, "status", 200)
            else:
                with urllib.request.urlopen(req, timeout=TIMEOUT_S) as response:
                    status, raw_b = response.status, response.read()

            raw_text = raw_b.decode("utf-8", "replace")
            response_path = self.raw_dir / f"{count:06d}.response.json"
            response_path.write_bytes(raw_b)
            digest = hashlib.sha256(raw_b).hexdigest()
            duration_s = round(time.monotonic() - start, 3)

            if status == 429:
                self.rate_limited_latched = True
                self.latch_reason = "HTTP 429 response"
                self.errors += 1
                self.consecutive_errors += 1
                self._record_log({
                    "count": count, "utc": started_utc, "monotonic_start": start,
                    "method": method,
                    "params": params,
                    "http_status": status,
                    "duration_s": duration_s,
                    "response_sha256": digest,
                    "response_bytes": len(raw_b),
                    "request_path": str(req_path), "response_path": str(response_path),
                })
                self._save_state()
                raise RuntimeError("RPC HTTP 429; permanently latched")

            parsed = json.loads(raw_text)
            err = parsed.get("error") if isinstance(parsed, dict) else None

            quota_check_str = f"HTTP {status} {err if err is not None else ''} {raw_text if status == 429 else ''}"
            if self._is_quota_error(quota_check_str):
                self.rate_limited_latched = True
                self.latch_reason = "JSON-RPC quota / rate limit response"
                self.errors += 1
                self.consecutive_errors += 1
                self._record_log({
                    "count": count, "utc": started_utc, "monotonic_start": start,
                    "method": method,
                    "params": params,
                    "http_status": status,
                    "duration_s": duration_s,
                    "response_sha256": digest,
                    "response_bytes": len(raw_b),
                    "request_path": str(req_path), "response_path": str(response_path),
                    "jsonrpc_error": err,
                })
                self._save_state()
                raise RuntimeError("RPC quota response; permanently latched")

            if err is not None:
                self.errors += 1
                self.consecutive_errors += 1
                self._record_log({
                    "count": count, "utc": started_utc, "monotonic_start": start,
                    "method": method,
                    "params": params,
                    "http_status": status,
                    "duration_s": duration_s,
                    "response_sha256": digest,
                    "response_bytes": len(raw_b),
                    "request_path": str(req_path), "response_path": str(response_path),
                    "jsonrpc_error": err,
                })
                self._save_state()
                raise RuntimeError(f"RPC error: {err}")

            # Successful response
            self.consecutive_errors = 0
            self._record_log({
                "count": count, "utc": started_utc, "monotonic_start": start,
                "method": method,
                "params": params,
                "http_status": status,
                "duration_s": duration_s,
                "response_sha256": digest,
                "response_bytes": len(raw_b),
                "request_path": str(req_path), "response_path": str(response_path),
            })
            self._save_state()

            if method == "eth_chainId":
                chain_res = parsed.get("result")
                if not isinstance(chain_res, str) or int(chain_res, 16) != CHAIN_ID:
                    raise RuntimeError(f"ChainId mismatch: expected {CHAIN_ID}, got {chain_res}")
                self.chain_verified = True

            return parsed.get("result")

        except Exception as e:
            if not self.rate_limited_latched:
                err_msg = str(e)
                body_text = ""
                if isinstance(e, urllib.error.HTTPError):
                    try:
                        body_text = e.read().decode("utf-8", "replace")
                    except Exception:
                        body_text = "<body unreadable>"
                if self._is_quota_error(err_msg) or self._is_quota_error(body_text):
                    self.rate_limited_latched = True
                    self.latch_reason = "Transport quota error"
                already_recorded = err_msg.startswith("RPC error:")
                if not already_recorded:
                    self.errors += 1
                    self.consecutive_errors += 1
                if not already_recorded:
                    self._record_log({
                    "count": self.this_run_requests,
                    "method": method,
                    "status": "error",
                    "duration_s": round(time.monotonic() - start, 3),
                    "error": err_msg,
                    "error_sha256": hashlib.sha256(err_msg.encode()).hexdigest(),
                    "http_error_body": body_text,
                    })
                self._save_state()
            raise


def verify_deployment_code(code_res: Any, rpc_error: Optional[str] = None) -> Tuple[str, str, int]:
    """Determine deployed status based on code result and rpc error."""
    if rpc_error is not None:
        return "UNKNOWN_RPC_ERROR", f"RPC错误不能证明未部署 ({rpc_error})", 0
    if not isinstance(code_res, str):
        return "UNKNOWN", "getCode结果格式异常", 0
    if code_res in ("0x", "0x0", ""):
        return "NOT_DEPLOYED", "该head区块无部署字节码（空code）", 0
    code_bytes_len = (len(code_res) - 2) // 2
    return "DEPLOYED", f"链上已部署代码，字节码长度={code_bytes_len}字节", code_bytes_len


def binary_search_block_by_timestamp(
    target_ts: int,
    lo_block: int,
    hi_block: int,
    client: ControlledRPCClient,
    max_steps: int = 15,
) -> int:
    """Bounded binary search to find block closest to target timestamp."""
    lo, hi = lo_block, hi_block
    best_block = hi

    # Fetch hi timestamp
    hi_blk = client.call("eth_getBlockByNumber", [hex(hi), False])
    hi_ts = int(hi_blk["timestamp"], 16)
    if target_ts >= hi_ts:
        return hi

    lo_blk = client.call("eth_getBlockByNumber", [hex(lo), False])
    lo_ts = int(lo_blk["timestamp"], 16)
    if target_ts <= lo_ts:
        return lo

    step = 0
    while lo <= hi and step < max_steps:
        step += 1
        # Linear interpolation estimate
        if hi_ts > lo_ts:
            ratio = (target_ts - lo_ts) / float(hi_ts - lo_ts)
            mid = lo + int(ratio * (hi - lo))
            mid = max(lo, min(hi, mid))
        else:
            mid = (lo + hi) // 2

        blk = client.call("eth_getBlockByNumber", [hex(mid), False])
        mid_ts = int(blk["timestamp"], 16)

        if mid_ts >= target_ts:
            best_block = mid
            hi = mid - 1
            hi_ts = mid_ts
        else:
            lo = mid + 1
            lo_ts = mid_ts

        if abs(mid_ts - target_ts) < 15:  # within 15 seconds
            best_block = mid
            break

    return best_block


def slice_block_ranges(from_block: int, to_block: int, max_span: int = 5000) -> List[Tuple[int, int]]:
    """Slice block interval [from_block, to_block] into chunks <= max_span."""
    if to_block < from_block:
        return []
    chunks = []
    curr = from_block
    while curr <= to_block:
        nxt = min(curr + max_span - 1, to_block)
        chunks.append((curr, nxt))
        curr = nxt + 1
    return chunks


def interval_coverage(
    target: Tuple[int, int],
    successful_slices: List[Tuple[int, int]],
) -> Dict[str, Any]:
    """Calculate covered blocks, gap intervals, and coverage percentage."""
    lo, hi = target
    target_blocks = max(0, hi - lo + 1)
    if target_blocks == 0:
        return {
            "covered_blocks": 0,
            "target_blocks": 0,
            "coverage_pct": "UNKNOWN",
            "gaps": [],
            "status": "DEGENERATE",
        }

    valid_slices = sorted((max(lo, a), min(hi, b)) for a, b in successful_slices if b >= lo and a <= hi and b >= a)
    covered = 0
    end = lo - 1
    gaps = []

    for a, b in valid_slices:
        if a > end + 1:
            gaps.append((end + 1, a - 1))
        effective_start = max(a, end + 1)
        if b >= effective_start:
            covered += (b - effective_start + 1)
            end = max(end, b)

    if end < hi:
        gaps.append((end + 1, hi))

    pct = round(covered / target_blocks * 100, 6)
    status = "SUFFICIENT" if pct >= 95.0 else ("UNCOVERED_OR_UNKNOWN" if covered == 0 else "PARTIAL_INSUFFICIENT")
    return {
        "covered_blocks": covered,
        "target_blocks": target_blocks,
        "coverage_pct": pct,
        "gaps": gaps,
        "status": status,
    }


def check_degeneracy(sample_count: int, denominator: Optional[float]) -> Tuple[bool, str]:
    """Report degeneracy when sample count < 2 or denominator is near zero."""
    if sample_count < 2 or denominator is None or abs(denominator) < 1e-12:
        return True, "DEGENERATE；样本数不足2笔或分母接近0，排除出总判"
    return False, "VALID"


def assemble_g015_verdict(
    coverage_pct: Optional[float],
    proven_daily_net_usd: Optional[float],
    daily_infra_cost_usd: Optional[float] = None,
) -> Tuple[str, str]:
    """Assemble 3-tier G015 decision variables without hardcoded conclusion."""
    if coverage_pct is None or proven_daily_net_usd is None or daily_infra_cost_usd is None:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        reason = (
            f"coverage={coverage_pct if coverage_pct is not None else 'UNKNOWN'}; "
            f"net={proven_daily_net_usd if proven_daily_net_usd is not None else 'UNKNOWN'} USD/day; "
            f"infrastructure_cost={daily_infra_cost_usd if daily_infra_cost_usd is not None else 'UNKNOWN'} USD/day; "
            "缺项导致经济判据不可计算。"
        )
        return verdict, reason

    degenerate, flag = check_degeneracy(2, daily_infra_cost_usd)
    if degenerate:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        reason = f"coverage={coverage_pct}%; net={proven_daily_net_usd} USD/day; cost denominator={daily_infra_cost_usd}; {flag}"
        return verdict, reason

    diff = proven_daily_net_usd - daily_infra_cost_usd
    if coverage_pct >= 95.0 and diff > 0:
        verdict = "PUSH (推进)"
        reason = f"coverage={coverage_pct}%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; difference={diff:.6f} USD/day。"
    elif coverage_pct >= 95.0:
        verdict = "ABANDON (放弃)"
        reason = f"coverage={coverage_pct}%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; difference={diff:.6f} USD/day。"
    else:
        verdict = "STANDBY_LOW_COST (低成本待命)"
        reason = f"coverage={coverage_pct}%; threshold=95%; net={proven_daily_net_usd:.6f} USD/day; cost={daily_infra_cost_usd:.6f} USD/day; 覆盖率未达95%无完整覆盖不能放弃。"
    return verdict, reason


def run_collection_and_analysis(
    rpc_client: Optional[ControlledRPCClient] = None,
    target_window_hours: int = 24,
    max_scan_chunks: Optional[int] = 200,
) -> Dict[str, Any]:
    """Main execution entrypoint for R045b2."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    client = rpc_client or ControlledRPCClient()

    # Step 1: Pre-flight eth_chainId
    chain_id_hex = client.call("eth_chainId", [])
    if int(chain_id_hex, 16) != CHAIN_ID:
        raise RuntimeError(f"Wrong chainId {chain_id_hex}")

    # Step 2: Head block & timestamp
    head_hex = client.call("eth_blockNumber", [])
    head_num = int(head_hex, 16)
    head_blk = client.call("eth_getBlockByNumber", [head_hex, False])
    head_ts = int(head_blk["timestamp"], 16)
    head_time_utc = datetime.fromtimestamp(head_ts, timezone.utc).isoformat()

    # Step 3: Deployment check for all 4 candidates at frozen head
    deployment_results = []
    for cand in CANDIDATES:
        addr = cand["address"]
        code_res = client.call("eth_getCode", [addr, head_hex])
        status, reason, length = verify_deployment_code(code_res)
        deployment_results.append({
            "protocol": cand["protocol"],
            "address": addr,
            "deployed_status": status,
            "bytecode_bytes": length,
            "status_reason": reason,
            "official_role": cand["official_role"],
            "is_independent_lending": cand["is_independent_lending"],
            "note": cand["note"],
        })

    # Step 4: Window boundary location via bounded binary search
    target_start_ts_24h = head_ts - 86400
    target_start_ts_7d = head_ts - (7 * 86400)

    # Estimate block height for 24h using a sample 10000 blocks back
    p_num = head_num - 10000
    p_blk = client.call("eth_getBlockByNumber", [hex(p_num), False])
    p_ts = int(p_blk["timestamp"], 16)
    delta_t = max(1, head_ts - p_ts)
    blocks_per_sec = 10000.0 / delta_t
    est_blocks_24h = int(86400 * blocks_per_sec)
    est_lo_24h = max(1, head_num - int(est_blocks_24h * 1.05))
    est_hi_24h = min(head_num, head_num - int(est_blocks_24h * 0.95))

    start_block_24h = binary_search_block_by_timestamp(
        target_ts=target_start_ts_24h,
        lo_block=est_lo_24h,
        hi_block=est_hi_24h,
        client=client,
        max_steps=10,
    )
    start_blk_24h_meta = client.call("eth_getBlockByNumber", [hex(start_block_24h), False])
    start_ts_24h = int(start_blk_24h_meta["timestamp"], 16)
    start_time_24h_utc = datetime.fromtimestamp(start_ts_24h, timezone.utc).isoformat()

    # Step 5: Slicing and scanning
    all_addresses = [c["address"] for c in CANDIDATES]
    target_interval = (start_block_24h, head_num)
    slices = slice_block_ranges(start_block_24h, head_num, max_span=5000)

    if max_scan_chunks is not None and len(slices) > max_scan_chunks:
        active_slices = slices[-max_scan_chunks:]
    else:
        active_slices = slices

    attempted_intervals: List[Tuple[int, int]] = []
    successful_intervals: List[Tuple[int, int]] = []
    collected_logs: List[Dict[str, Any]] = []
    outcomes: List[Dict[str, Any]] = []

    # Frozen primary sources lack exact ABI bytes and deployed implementation mappings.
    arrow_liq_topic = None
    gage_claim_topic = None

    for from_b, to_b in active_slices:
        attempted_intervals.append((from_b, to_b))
        try:
            params = [{"fromBlock": hex(from_b), "toBlock": hex(to_b), "address": all_addresses}]
            logs_res = client.call("eth_getLogs", params)
            outcomes.append({"filter": params[0], "success": isinstance(logs_res, list), "result": logs_res})
            if isinstance(logs_res, list):
                successful_intervals.append((from_b, to_b))
                if logs_res:
                    for log_entry in logs_res:
                        collected_logs.append(log_entry)
        except RuntimeError as e:
            outcomes.append({"filter": {"fromBlock": hex(from_b), "toBlock": hex(to_b), "address": all_addresses}, "success": False, "result": None, "error": str(e)})
            if "latched" in str(e).lower() or "quota" in str(e).lower():
                break
            if client.consecutive_errors >= 10:
                break

    # Coverage ledger
    coverage = interval_coverage(target_interval, successful_intervals)
    coverage_by_address = {c["protocol"]: coverage_from_query_outcomes(target_interval, outcomes, c["address"]) for c in CANDIDATES}

    # Event analysis strictly categorized
    categorized_events: Dict[str, List[Dict[str, Any]]] = {
        "liquidation": [],
        "auction": [],
        "default_claim": [],
        "unverified_address_logs": [],
    }

    arrow_addr_lower = CANDIDATES[1]["address"].lower()
    liquidium_addr_lower = CANDIDATES[2]["address"].lower()
    gage_addr_lower = CANDIDATES[3]["address"].lower()
    lends_addr_lower = CANDIDATES[0]["address"].lower()

    for log in collected_logs:
        l_addr = log.get("address", "").lower()
        topics = log.get("topics", [])
        top0 = topics[0] if topics else ""

        if l_addr in {arrow_addr_lower, gage_addr_lower, liquidium_addr_lower, lends_addr_lower}:
            # No exact frozen ABI/address mapping is available for this candidate.
            categorized_events["unverified_address_logs"].append({
                "protocol": next((x["protocol"] for x in CANDIDATES if x["address"].lower() == l_addr), "UNKNOWN"),
                "type": "UNKNOWN_ABI_OR_ADDRESS_MAPPING",
                "tx_hash": log.get("transactionHash"),
                "address": l_addr,
                "block_number": int(log.get("blockNumber", "0"), 16),
                "rpc_block_number": log.get("blockNumber"),
                "log_index": int(log.get("logIndex", "0"), 16),
                "rpc_log_index": log.get("logIndex"),
                "topic0": top0,
                "topics": topics,
                "liquidator": "UNKNOWN",
            })

    # Cross-verify 3 sample receipts for captured logs
    verified_samples: List[Dict[str, Any]] = []
    sample_pool = (
        categorized_events["liquidation"]
        + categorized_events["default_claim"]
        + categorized_events["unverified_address_logs"]
    )
    for sample in sample_pool[:3]:
        tx_hash = sample.get("tx_hash")
        if tx_hash:
            try:
                receipt = client.call("eth_getTransactionReceipt", [tx_hash])
                source_log = next((z for z in collected_logs if str(z.get("transactionHash", "")).lower() == str(tx_hash).lower() and int(z.get("logIndex", "0"), 16) == int(sample.get("log_index", -1))), {})
                verified_samples.append({
                    "protocol": sample.get("protocol"),
                    "type": sample.get("type"),
                    "tx_hash": tx_hash,
                    "block_number": sample.get("block_number"),
                    "receipt_status": receipt.get("status") if isinstance(receipt, dict) else "UNKNOWN",
                    "gas_used": int(receipt.get("gasUsed", "0"), 16) if isinstance(receipt, dict) else "UNKNOWN",
                    "effective_gas_price": int(receipt.get("effectiveGasPrice", "0"), 16) if isinstance(receipt, dict) and "effectiveGasPrice" in receipt else "UNKNOWN",
                    "receipt_log_match": receipt_matches_log(receipt, source_log),
                })
            except Exception:
                verified_samples.append({**sample, "receipt_status": "RPC_QUERY_SKIPPED"})

    total_verified_liquidations = len(categorized_events["liquidation"])
    total_verified_default_claims = len(categorized_events["default_claim"])
    total_auctions = len(categorized_events["auction"])
    total_unverified_logs = len(categorized_events["unverified_address_logs"])
    total_verified_events = total_verified_liquidations + total_verified_default_claims + total_auctions

    unique_liquidators = list({
        e["liquidator"]
        for e in (categorized_events["liquidation"] + categorized_events["default_claim"])
        if e["liquidator"] != "UNKNOWN"
    })

    # Economic metrics
    if total_verified_events == 0:
        net_usd_per_day = "UNKNOWN"
        infra_cost_usd_per_day = "UNKNOWN"
        degeneracy_status = "DEGENERATE"
        degeneracy_reason = f"已验证清算与违约样本数={total_verified_events}；样本不足2笔，排除出经济总判"
    else:
        net_usd_per_day = "UNKNOWN"
        infra_cost_usd_per_day = "UNKNOWN"
        is_deg, deg_msg = check_degeneracy(total_verified_events, None)
        degeneracy_status = "DEGENERATE" if is_deg else "VALID"
        degeneracy_reason = deg_msg

    verdict, verdict_reason = assemble_g015_verdict(
        coverage_pct=coverage["coverage_pct"] if isinstance(coverage["coverage_pct"], (int, float)) else None,
        proven_daily_net_usd=None,
        daily_infra_cost_usd=None,
    )

    summary: Dict[str, Any] = {
        "task": "R045b2",
        "chain_id": CHAIN_ID,
        "rpc": {
            "alias": client.alias,
            "url": client.rpc_url,
            "requests_this_run": client.this_run_requests,
            "prior_consumption_lower_bound": client.baseline_prior_calls,
            "total_persisted_calls": client.persisted_total_calls,
            "element_cap": client.max_elements,
            "rate_limited_latched": client.rate_limited_latched,
            "latch_reason": client.latch_reason,
            "errors": client.errors,
        },
        "frozen_head": {
            "block_number": head_num,
            "timestamp": head_ts,
            "time_utc": head_time_utc,
        },
        "target_window_24h": {
            "start_block": start_block_24h,
            "end_block": head_num,
            "start_timestamp": start_ts_24h,
            "end_timestamp": head_ts,
            "start_time_utc": start_time_24h_utc,
            "end_time_utc": head_time_utc,
            "target_blocks": target_interval[1] - target_interval[0] + 1,
        },
        "target_window_7d": {
            "note": "7d扫描估算需约1186个分片请求（超40分钟），依据规则优先保24h完整样本交付，7d标不足照实写",
            "coverage_pct": "UNKNOWN_INSUFFICIENT_TIME_BUDGET",
        },
        "deployments": deployment_results,
        "coverage_ledger": coverage,
        "coverage_by_address": coverage_by_address,
        "events_summary": {
            "verified_liquidation_count": total_verified_liquidations,
            "verified_default_claim_count": total_verified_default_claims,
            "verified_auction_count": total_auctions,
            "unverified_address_logs_retained": total_unverified_logs,
            "unique_liquidators_count": len(unique_liquidators),
            "top1_liquidator_share": "UNKNOWN" if not unique_liquidators else "DEGENERATE",
            "cross_verified_samples": verified_samples,
        },
        "economic_metrics": {
            "net_usd_per_day": net_usd_per_day,
            "infrastructure_cost_usd_per_day": infra_cost_usd_per_day,
            "missing_evidence": [
                "execution address transfer net cashflow minus gas",
                "block-level USD price feed",
                "borrower debt accounting fields",
            ],
        },
        "degeneracy": {
            "status": degeneracy_status,
            "reason": degeneracy_reason,
        },
        "verdict": verdict,
        "verdict_reason": verdict_reason,
    }

    # Save summary.json
    summary_path = OUT_DIR / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    # Save ledger.json
    ledger_data = {
        "target_window": summary["target_window_24h"],
        "coverage": coverage,
        "attempted_intervals": attempted_intervals,
        "successful_intervals": successful_intervals,
    }
    (OUT_DIR / "ledger.json").write_text(json.dumps(ledger_data, indent=2, ensure_ascii=False))

    # Save protocols_summary.csv
    csv_path = OUT_DIR / "protocols_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "protocol",
            "address",
            "deployed_status",
            "bytecode_bytes",
            "official_role",
            "is_independent_lending",
            "coverage_pct",
            "verified_liquidations_24h",
            "unverified_logs_24h",
        ]
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for dep in deployment_results:
            p_name = dep["protocol"]
            w.writerow({
                "protocol": p_name,
                "address": dep["address"],
                "deployed_status": dep["deployed_status"],
                "bytecode_bytes": dep["bytecode_bytes"],
                "official_role": dep["official_role"],
                "is_independent_lending": dep["is_independent_lending"],
                "coverage_pct": coverage["coverage_pct"],
                "verified_liquidations_24h": total_verified_liquidations if p_name == "ArrowLend" else 0,
                "unverified_logs_24h": total_unverified_logs if p_name == "Liquidium WTF" else 0,
            })

    # Save events.csv
    events_csv_path = OUT_DIR / "events.csv"
    with events_csv_path.open("w", newline="", encoding="utf-8") as f:
        fieldnames = ["protocol", "type", "tx_hash", "block_number", "log_index", "topic0", "liquidator"]
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for e in (
            categorized_events["liquidation"]
            + categorized_events["default_claim"]
            + categorized_events["unverified_address_logs"]
        ):
            w.writerow({
                "protocol": e.get("protocol"),
                "type": e.get("type"),
                "tx_hash": e.get("tx_hash"),
                "block_number": e.get("block_number"),
                "log_index": e.get("log_index"),
                "topic0": e.get("topic0", "UNKNOWN"),
                "liquidator": e.get("liquidator", "UNKNOWN"),
            })

    # Save commands.txt
    commands_path = OUT_DIR / "commands.txt"
    commands_path.write_text(
        "python3 tools/onchain_research/r045b2_collector.py\n"
        "python3 -m unittest -v tests/test_r045b2_collector.py\n"
    )

    # Save manifest.json
    manifest_outputs = [
        summary_path,
        OUT_DIR / "ledger.json",
        csv_path,
        events_csv_path,
        commands_path,
    ]
    manifest = {
        "task": "R045b2",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": CHAIN_ID,
        "rpc": summary["rpc"],
        "head": summary["frozen_head"],
        "window_24h": summary["target_window_24h"],
        "coverage": coverage,
        "outputs": [
            {
                "path": str(p),
                "sha256": sha256_file(p),
                "bytes": p.stat().st_size,
            }
            for p in manifest_outputs
        ],
    }
    manifest_path = OUT_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False))

    # Assemble dynamic sample string
    if total_verified_events == 0:
        sample_str = f"已验证清算与违约样本=0笔；未验证地址日志={total_unverified_logs}笔保留（按规则不标清算）；判据退化={degeneracy_status} ({degeneracy_reason})。"
    else:
        sample_str = f"已验证样本={total_verified_events}笔；判据退化={degeneracy_status} ({degeneracy_reason})。"

    cov_pct_str = f"{coverage['coverage_pct']}%" if isinstance(coverage['coverage_pct'], (int, float)) else str(coverage['coverage_pct'])
    report_lines = [
        f"[{verdict.split()[0]}] R045b2 链上部署与清算测量报告",
        f"- 口径：RH chainId={CHAIN_ID}；冻结Head Block={head_num} (ts={head_ts}, {head_time_utc})。",
        f"- 窗口：24h基准=[{start_block_24h}, {head_num}] ({start_time_24h_utc}至{head_time_utc})；7d超耗时预算实测不足照实列。",
        f"- RPC端点：{client.alias} ({client.rpc_url})；本轮请求数={client.this_run_requests}；历史消耗≥{client.baseline_prior_calls}；上限={client.max_elements}；锁存状态={client.rate_limited_latched}。",
        f"- 候选合约部署测量（eth_getCode at head）：",
    ]
    for d in deployment_results:
        report_lines.append(
            f"  - {d['protocol']} ({d['address']}): status={d['deployed_status']} (len={d['bytecode_bytes']}B) / role={d['official_role']} / 独立借贷={d['is_independent_lending']}。"
        )
    report_lines.extend([
        f"- ABI身份：LENDS=无独立借贷清算ABI；Arrow/Gage/Liquidium deployed ABI与implementation mapping=UNKNOWN。",
        f"- 覆盖Ledger：尝试切片={len(attempted_intervals)}；成功切片={len(successful_intervals)}；覆盖块数={coverage['covered_blocks']}/{coverage['target_blocks']}；覆盖率={cov_pct_str}；状态={coverage['status']}。",
        f"- 地址覆盖：" + "; ".join(f"{name}={v['covered_blocks']}/{v['target_blocks']} ({v['coverage_pct']}%)" for name,v in coverage_by_address.items()) + ".",
        f"- 链上事件测量：verified liquidation={total_verified_liquidations}；verified default claim={total_verified_default_claims}；auction={total_auctions}；UNKNOWN ABI logs={total_unverified_logs}。",
        f"- 样本与交叉核验：{sample_str}",
        f"- Receipt：查询返回={len(verified_samples)}；样本是否匹配receipt logs未核实则不计verified事件。",
        f"- 经济估值：净收益={net_usd_per_day} USD/day；基建成本={infra_cost_usd_per_day} USD/day；缺执行地址Transfer全量净额、gas归属、native trace及同块USD价格。",
        f"- 零值归因变量：verified events={total_verified_events}；UNKNOWN logs={total_unverified_logs}；coverage={cov_pct_str}；不据此推断无机会。",
        f"- G015裁决：{verdict}；{verdict_reason}",
        f"- 产物快照：manifest SHA256={sha256_file(manifest_path)}；summary SHA256={sha256_file(summary_path)}。",
        f"- 可复跑指令：见 {commands_path}。",
    ])

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    if len(report_lines) > 30:
        raise RuntimeError(f"Report line count exceeded 30 lines: {len(report_lines)}")

    return summary


if __name__ == "__main__":
    import sys
    if "--replay" in sys.argv:
        replay = replay_raw_evidence(OUT_DIR, report_path=REPORT_PATH)
        print(f"R045b2 replay: chain={replay['chain_id']} head={replay['head']['block_number']} rpc_rows={replay['rpc_rows']} coverage={replay['coverage']['coverage_pct']}")
        raise SystemExit(0)
    s = run_collection_and_analysis()
    print(f"R045b2 complete: head={s['frozen_head']['block_number']}, requests={s['rpc']['requests_this_run']}, verdict={s['verdict']}")
