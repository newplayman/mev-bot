#!/usr/bin/env python3
"""
tools/live/verify_arbplan_calldata.py -- R20-ARBPLAN-ETHCALL: read-only verifier
for the ArbPlan/executeArb calldata the shadow pipeline (PR #63,
tools/live/arbplan.py's build_arb_plan / encode_execute_arb_calldata, wired into
tools/shadow/pipeline.py's ShadowOrder.arb_executor_v1_calldata /
ShadowOrder.arb_plan) already builds off-chain for every shadow order, checked
against the REAL ArbExecutorV1 contract (contracts/ArbExecutorV1.sol) via
exactly ONE eth_call per plan, with a state override injecting its compiled
RUNTIME bytecode at a fixed placeholder address
(tools.exec_verify_candidates.TARGET_OVERRIDE_ADDR, "0x...4663" --
never deployed for real, only ever injected via eth_call's third
state-override parameter).

Nothing here signs, broadcasts, or deploys anything: no Account object, no
private key, no eth_sendRawTransaction/eth_sendTransaction/eth_sign call
anywhere in this file (tools.shadow.provider.JsonRpcHttpClient.call_raw
additionally runs every method through tools.shadow.safety.guard_rpc_method,
which hard-refuses those methods at the transport layer as a second,
independent backstop).

Precedent REUSED, not reimplemented (per this task's own instruction):
  - tools.exec_verify_candidates.{TARGET_OVERRIDE_ADDR, BudgetedRpcClient,
    BudgetExhaustedError, decode_revert_data, compute_selector} -- the exact
    placeholder-address/budget/revert-decoding machinery
    tools/exec0_verify_round2.py, tools/exec0_verify_f1.py and
    tools/exec_verify_v4.py already use against real ArbExecutorV1/
    ExecSimArb eth_calls.
  - tools.exec0_verify_replay.{slot_hex, owner_slot0_value, OWNER_ADDR} --
    the exact owner/paused (slot 0) and _locked/OZ-reentrancy-sentinel
    (slot 1, value 1 == OpenZeppelin's _NOT_ENTERED, NOT a boolean 0/1 --
    see contracts/ArbExecutorV1_NOTES.md section (g) storage-layout note)
    state-override values every prior ArbExecutorV1 eth_call script in this
    repo already uses; slots 0/1 are confirmed unchanged by every fix round
    documented in that NOTES.md file through the F1/F2/F5 follow-up.
  - tools.live.arbplan.EXECUTE_ARB_SELECTOR -- compared against, never
    recomputed here, so a drift in that module's own selector computation
    would show up as a decode mismatch in THIS tool too, not be silently
    hidden by re-deriving the "expected" value the same (possibly buggy) way.
  - tools.shadow.provider.{load_provider_config, JsonRpcHttpClient} -- the
    shadow pipeline's own env-var-only RPC endpoint resolution (never a CLI
    flag, never logged; ProviderConfig.__repr__/__str__ are hard-overridden
    to redact the URL) instead of a second, independently-written endpoint
    resolver that could drift from that module's safety guarantees.
  - tools.shadow.shadow_order.read_shadow_orders +
    tools.shadow.sensitivity.discover_run_files -- the exact rotated-JSONL-
    aware session/run-directory readers tools/shadow/daily_report.py and
    tools/shadow/sensitivity.py already use, rather than a third
    independently-written directory walker.

The calldata DECODER below (decode_execute_arb_calldata) is deliberately its
own from-scratch ABI parser, NOT a call into tools.live.arbplan.encode_execute_arb
run in reverse or diffed byte-for-byte against a re-encode: round-tripping
through the exact same (possibly buggy) encoder some ShadowOrder used to build
`arb_executor_v1_calldata` in the first place would make an encoder bug
invisible to this check by construction. Decoding independently and then
comparing field-by-field against the record's own `arb_plan` dict is what
makes an encoding bug distinguishable from "the eth_call reverted because the
opportunity closed" (this task's anti-fabrication requirement): the two are
tracked as two orthogonal axes per record (`decode_status` /
`decode_mismatches` vs `rpc_class`), never folded into one pass/fail bit.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.exec_verify_candidates import (  # noqa: E402
    BudgetedRpcClient,
    BudgetExhaustedError,
    TARGET_OVERRIDE_ADDR,
    decode_revert_data,
)
from tools.exec0_verify_replay import (  # noqa: E402
    OWNER_ADDR,
    owner_slot0_value,
    slot_hex,
)
from tools.live.arbplan import EXECUTE_ARB_SELECTOR  # noqa: E402
from tools.shadow.provider import JsonRpcHttpClient, load_provider_config  # noqa: E402
from tools.shadow.sensitivity import discover_run_files  # noqa: E402
from tools.shadow.shadow_order import read_shadow_orders  # noqa: E402

# ---------------------------------------------------------------------------
# RPC budget (hard rule from this task's spec): ONE eth_call per sampled
# plan, --max-calls default 20, HARD ceiling 50 that cannot be raised by any
# flag. Every JSON-RPC request this tool sends (there is exactly one kind:
# eth_call) counts against it -- this tool deliberately never issues an
# eth_blockNumber or any other "just to check" call, so the projected
# request count is always exactly len(sample), with no separate accounting
# needed for a shared/incidental call.
# ---------------------------------------------------------------------------
DEFAULT_MAX_CALLS = 20
HARD_MAX_CALLS = 50

# Below this many sampled records, a per-class eth_call outcome tally is
# statistically meaningless (see this task's anti-fabrication rule 3: a
# degenerate denominator must be reported and excluded from any overall
# verdict, never silently pooled in). Mirrors the same n<3 threshold
# tools/exec0_verify_replay.py's compute_percentiles already uses for the
# identical reason.
DEGENERATE_MIN_N = 3

# contracts/ArbExecutorV1_NOTES.md section (h): the F1-follow-up double-call
# reentrancy investigation found the RPC node's default eth_call gas limit
# insufficient for ArbExecutorV1's real nested-call depth, producing an
# EMPTY revert (out-of-gas) that is easily misread as "the guard we're
# testing didn't fire" when it is really just starvation. Every eth_call
# this tool sends carries the same explicit high gas limit those scripts
# settled on, for the same reason.
ARB_EXEC_GAS_HEX = hex(28_000_000)

PLAN_FIELD_ORDER: Tuple[str, ...] = (
    "legA",
    "legB",
    "tokenQuote",
    "tokenBase",
    "direction",
    "amountIn",
    "minProfit",
    "deadline",
    "maxBlockNumber",
)
NUM_ARBPLAN_MEMBERS = len(PLAN_FIELD_ORDER)


class VerifyArbplanError(RuntimeError):
    """Raised for any input/config problem this tool must fail loudly on
    (missing bytecode file, missing/malformed session dir, an over-cap
    request count) rather than silently degrade or send a partial batch."""


# ---------------------------------------------------------------------------
# Inputs: runtime bytecode file, session directory
# ---------------------------------------------------------------------------


def load_runtime_bytecode(path: Path) -> str:
    """Reads a real compiled ArbExecutorV1 RUNTIME bytecode hex file. This
    tool never invokes solc and never falls back to a placeholder -- if the
    file is missing, it fails clearly rather than silently skipping the
    state override or injecting something that is not actually
    ArbExecutorV1's code (per this task's CONTEXT: "if absent, fail
    clearly"; on the Ohio host such a file is expected under
    ~/rh/bytecode/, the same RH_BYTECODE_DIR convention
    tools/test_shadow_bytecode_dir.py already covers for other contracts,
    though this flag always takes an explicit file path, never a
    directory+naming-convention lookup)."""
    if not path.exists():
        raise VerifyArbplanError(
            f"--runtime-bytecode file not found: {path}. This tool builds its ArbExecutorV1 "
            f"eth_call state override from a REAL compiled runtime bytecode file and never "
            f"invokes solc itself. Compile one first "
            f"(solc --via-ir --optimize --bin-runtime contracts/ArbExecutorV1.sol) or point "
            f"--runtime-bytecode at an already-compiled file for the identical .sol source."
        )
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        raise VerifyArbplanError(f"--runtime-bytecode file is empty: {path}")
    bytecode = raw if raw.startswith("0x") else "0x" + raw
    try:
        bytes.fromhex(bytecode[2:])
    except ValueError as exc:
        raise VerifyArbplanError(f"--runtime-bytecode file {path} does not contain valid hex: {exc}") from exc
    return bytecode


def load_session_records(session_dir: Path) -> List[Dict[str, Any]]:
    """Loads every ShadowOrder JSON line out of `session_dir`, using the same
    rotated-JSONL-aware discovery tools/shadow/sensitivity.py and
    tools/shadow/daily_report.py already rely on (discover_run_files picks
    out the shadow-order base file(s) by the runner's own naming
    conventions; read_shadow_orders(base) globs in that base's rotated
    `.{unix_ts}.jsonl` siblings) -- never assumes a single fixed
    `shadow_orders.jsonl` name, since a run may have passed --out anything."""
    if not session_dir.exists() or not session_dir.is_dir():
        raise VerifyArbplanError(f"--session-dir not found or not a directory: {session_dir}")
    discovered = discover_run_files(session_dir)
    skipped = discovered.get("skipped_non_order_files") or []
    if skipped:
        print(f"[R20-DISCOVER] skipped non-order files under {session_dir}: {skipped}", file=sys.stderr)
    order_bases = discovered.get("order_bases") or []
    if not order_bases:
        present = sorted(p.name for p in session_dir.glob("*.jsonl"))
        raise VerifyArbplanError(
            f"No shadow-order JSONL base file found under {session_dir} "
            f"(tools.shadow.sensitivity.discover_run_files found none among *.jsonl present: {present}; "
            f"skipped_non_order_files: {skipped})"
        )
    records: List[Dict[str, Any]] = []
    for base in order_bases:
        records.extend(read_shadow_orders(base))
    return records


def filter_eligible(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Splits records into ones this tool can act on (non-empty
    arb_executor_v1_calldata AND a non-empty arb_plan dict -- both set
    together by tools/shadow/pipeline.py's SignalPipeline._finalize_quote_result,
    or both left at their default "" / {} when that order's own
    tools.live.arbplan.build_arb_plan call raised, recorded instead as that
    order's own `arbplan_error`) vs a skip count. A record with
    `arbplan_error` set is a KNOWN, already-explained gap in shadow's own
    arbplan coverage, not something this eth_call verifier can meaningfully
    check -- it is counted, never silently dropped, but excluded from every
    decode/eth_call tally below."""
    eligible: List[Dict[str, Any]] = []
    n_skipped = 0
    for rec in records:
        calldata = rec.get("arb_executor_v1_calldata") or ""
        plan = rec.get("arb_plan") or {}
        if not calldata or not plan:
            n_skipped += 1
            continue
        eligible.append(rec)
    return eligible, n_skipped


def select_sample(
    eligible: List[Dict[str, Any]], max_calls: int, mode: str = "first", seed: int = 0
) -> List[Dict[str, Any]]:
    """Picks which eligible records get an eth_call this run. "first"
    (default) is deterministic (the first N in file/append order); "random"
    draws a seeded sample for reproducibility across reruns of the same
    session with the same --seed."""
    n = min(len(eligible), max_calls)
    if n <= 0:
        return []
    if mode == "random":
        return random.Random(seed).sample(eligible, n)
    return eligible[:n]


# ---------------------------------------------------------------------------
# Calldata decoding (independent of tools.live.arbplan.encode_execute_arb --
# see module docstring for why)
# ---------------------------------------------------------------------------


def decode_execute_arb_calldata(calldata_hex: str) -> Dict[str, Any]:
    """From-scratch ABI decoder for
    executeArb((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256))
    calldata, mirroring the ENCODING tools.live.arbplan.encode_execute_arb
    produces (single dynamic-tuple parameter: one top-level offset word,
    then the tuple's own 9-word head, then its tail carrying legA/legB) --
    but written independently, never by calling that encoder and comparing
    bytes. Raises ValueError with a specific reason on any structurally
    invalid input (too short, offsets pointing past the end of the
    calldata, etc) rather than returning a partial/garbage result."""
    if not isinstance(calldata_hex, str) or not calldata_hex.startswith("0x"):
        raise ValueError(f"calldata must be a 0x-prefixed hex string, got {calldata_hex!r}")
    try:
        data = bytes.fromhex(calldata_hex[2:])
    except ValueError as exc:
        raise ValueError(f"calldata is not valid hex: {exc}") from exc

    if len(data) < 4:
        raise ValueError(f"calldata too short ({len(data)} bytes) for a 4-byte selector")
    selector = "0x" + data[:4].hex()
    body = data[4:]

    if len(body) < 32:
        raise ValueError("calldata missing the top-level tuple offset word")
    tuple_start = int.from_bytes(body[0:32], "big")
    head_size = NUM_ARBPLAN_MEMBERS * 32
    if len(body) < tuple_start + head_size:
        raise ValueError(
            f"calldata truncated: ArbPlan tuple head (needs {head_size} bytes at body offset "
            f"{tuple_start}) extends past calldata length {len(body)}"
        )
    head = body[tuple_start : tuple_start + head_size]

    def word(i: int) -> bytes:
        return head[i * 32 : (i + 1) * 32]

    def addr_from_word(w: bytes) -> str:
        return "0x" + w[12:].hex()

    offset_leg_a = int.from_bytes(word(0), "big")
    offset_leg_b = int.from_bytes(word(1), "big")
    token_quote = addr_from_word(word(2))
    token_base = addr_from_word(word(3))
    direction = int.from_bytes(word(4), "big")
    amount_in = int.from_bytes(word(5), "big")
    min_profit = int.from_bytes(word(6), "big")
    deadline = int.from_bytes(word(7), "big")
    max_block_number = int.from_bytes(word(8), "big")

    def decode_dynamic_bytes(rel_offset: int) -> bytes:
        abs_off = tuple_start + rel_offset
        if abs_off < 0 or len(body) < abs_off + 32:
            raise ValueError(f"dynamic bytes length word out of range at body offset {abs_off}")
        length = int.from_bytes(body[abs_off : abs_off + 32], "big")
        start = abs_off + 32
        if len(body) < start + length:
            raise ValueError(
                f"dynamic bytes payload (length {length} at body offset {start}) exceeds "
                f"calldata length {len(body)}"
            )
        return body[start : start + length]

    leg_a_bytes = decode_dynamic_bytes(offset_leg_a)
    leg_b_bytes = decode_dynamic_bytes(offset_leg_b)

    return {
        "selector": selector,
        "legA": "0x" + leg_a_bytes.hex(),
        "legB": "0x" + leg_b_bytes.hex(),
        "tokenQuote": token_quote,
        "tokenBase": token_base,
        "direction": direction,
        "amountIn": amount_in,
        "minProfit": min_profit,
        "deadline": deadline,
        "maxBlockNumber": max_block_number,
    }


def _norm(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(("0x", "0X")):
        return value.lower()
    return value


def compare_decoded_to_plan(decoded: Dict[str, Any], plan: Dict[str, Any]) -> List[str]:
    """Returns the ArbPlan field names where the value decoded straight out
    of the calldata bytes does NOT match the record's own `arb_plan` dict
    (tools.live.arbplan.ArbPlan.as_dict shape) -- empty means every field
    present in `plan` matched exactly. Only compares fields `plan` actually
    carries (a legacy/partial record degrades gracefully instead of
    crashing on a missing key)."""
    mismatches: List[str] = []
    for field in PLAN_FIELD_ORDER:
        if field not in plan:
            continue
        if _norm(decoded.get(field)) != _norm(plan.get(field)):
            mismatches.append(field)
    return mismatches


def verify_decode(record: Dict[str, Any]) -> Dict[str, Any]:
    """Runs the zero-RPC calldata self-consistency check for one eligible
    record: decode -> compare selector -> compare every ArbPlan field the
    record's own arb_plan carries. Never raises -- a decode failure is
    reported as decode_status="DECODE_ERROR", a field-value mismatch as
    decode_status="MISMATCH" (with the exact field names), so a caller can
    tell "the calldata is malformed" apart from "the calldata is well-formed
    ABI but encodes different values than the record claims" apart from
    "everything matches"."""
    calldata = record.get("arb_executor_v1_calldata", "")
    plan = record.get("arb_plan") or {}
    try:
        decoded = decode_execute_arb_calldata(calldata)
    except (ValueError, TypeError) as exc:
        return {
            "decode_status": "DECODE_ERROR",
            "decode_error": f"{type(exc).__name__}: {exc}",
            "decode_mismatches": [],
            "decoded_selector": None,
        }
    mismatches = compare_decoded_to_plan(decoded, plan)
    if decoded["selector"].lower() != EXECUTE_ARB_SELECTOR.lower():
        mismatches = ["selector"] + mismatches
    return {
        "decode_status": "OK" if not mismatches else "MISMATCH",
        "decode_error": "",
        "decode_mismatches": mismatches,
        "decoded_selector": decoded["selector"],
    }


# ---------------------------------------------------------------------------
# eth_call construction + classification
# ---------------------------------------------------------------------------


def build_block_ref(record: Dict[str, Any]) -> Tuple[Any, str]:
    """Picks the block reference for this record's ONE eth_call.

    ShadowOrder never carries a block HASH field (only the integer
    `quote_block_number_used` -- see tools/shadow/shadow_order.py), so a
    {"blockHash": ...} reference (the shape that requires archive-node
    support -- see tools/shadow/quote.py's build_eth_call_block_ref
    docstring, R17_SHADOW_403_RCA) is never attempted here, independent of
    the record's own `quote_block_ref_mode`. When the record captured a
    usable block number, {"blockNumber": hex(n)} is used (that shape does
    NOT require archive access for a recent block). When it did not (0 /
    missing), this falls back to "latest", flagged STATE_DRIFT_LATEST: the
    eth_call outcome at "latest" reflects CURRENT chain/pool state, not
    necessarily the state the opportunity was originally quoted against, so
    a revert or success there is evidence about the calldata's shape and
    about the contract's CURRENT-state behavior, not on its own evidence
    about whether the ORIGINAL opportunity would have succeeded."""
    raw = record.get("quote_block_number_used") or 0
    try:
        block_number_used = int(raw)
    except (TypeError, ValueError):
        block_number_used = 0
    if block_number_used > 0:
        return {"blockNumber": hex(block_number_used)}, "RECORD_BLOCK"
    return "latest", "STATE_DRIFT_LATEST"


def build_state_override(runtime_bytecode: str) -> Dict[str, Any]:
    """The exact owner/paused (slot 0) + _locked (slot 1, OpenZeppelin
    _NOT_ENTERED sentinel value 1) override every prior ArbExecutorV1
    eth_call script in this repo uses -- see module docstring."""
    return {
        TARGET_OVERRIDE_ADDR: {
            "code": runtime_bytecode,
            "stateDiff": {
                slot_hex(0): owner_slot0_value(OWNER_ADDR),
                slot_hex(1): slot_hex(1),
            },
        }
    }


def build_eth_call_request(record: Dict[str, Any], runtime_bytecode: str) -> Dict[str, Any]:
    block_ref, state_basis = build_block_ref(record)
    override = build_state_override(runtime_bytecode)
    tx = {
        "from": OWNER_ADDR,
        "to": TARGET_OVERRIDE_ADDR,
        "data": record.get("arb_executor_v1_calldata", ""),
        "gas": ARB_EXEC_GAS_HEX,
    }
    return {"method": "eth_call", "params": [tx, block_ref, override], "state_basis": state_basis}


def classify_rpc_error(error: Any) -> Tuple[str, str]:
    """Classifies a failed eth_call's error payload
    (tools.shadow.provider.JsonRpcHttpClient.call_raw's shape: a plain
    transport-level string for a connection/HTTP failure that never reached
    the JSON-RPC layer at all, or the node's own JSON-RPC `error` object
    {code, message, data?} for anything the node itself returned).

    Deliberately does NOT treat every non-ok response as a contract revert:
    a JSON-RPC error object with no revert-shaped `data`/`message` (e.g. an
    "unknown block"/"missing trie node"/archive-access-403-style provider
    error) is classified RPC_ERROR, never REVERT_OTHER -- folding the two
    together would make an unrelated node/provider failure indistinguishable
    from a genuine ArbExecutorV1 revert, which is exactly the conflation
    this task's anti-fabrication rules forbid (a calldata-encoding bug would
    show up as a REAL revert with an unexpected reason -- REVERT_OTHER --
    and must stay distinguishable from a node/transport problem that says
    nothing about the calldata at all)."""
    if isinstance(error, str):
        return "RPC_ERROR", error
    if isinstance(error, dict):
        message = str(error.get("message", ""))
        data = error.get("data")
        looks_like_revert = "revert" in message.lower() or (isinstance(data, str) and data.startswith("0x"))
        if not looks_like_revert:
            return "RPC_ERROR", message or json.dumps(error, sort_keys=True)
        _, decoded = decode_revert_data(error)
        # ArbExecutorV1.sol:371 -- the round trip did not even earn back the flash-loaned principal (out2 < amountIn):
        # the price gap is not there in the state that was simulated. Not an encoding problem -> own class.
        if "INSUFFICIENT_QUOTE_FOR_REPAY" in decoded or "ArbSkipped" in decoded or "ARB_SKIPPED" in decoded:
            return "REVERT_NO_EDGE", decoded
        if "INSUFFICIENT_PROFIT" in decoded:
            return "REVERT_MIN_PROFIT", decoded
        if "BLOCK_TOO_HIGH" in decoded:
            return "REVERT_MAX_BLOCK", decoded
        return "REVERT_OTHER", decoded
    return "RPC_ERROR", str(error)


# ---------------------------------------------------------------------------
# Per-record identity (for the JSONL output; never includes any RPC URL)
# ---------------------------------------------------------------------------


def record_identity(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "run_id": record.get("run_id", ""),
        "run_mode": record.get("run_mode", ""),
        "detected_at_block": record.get("detected_at_block"),
        "target_block": record.get("target_block"),
        "quote_block_number_used": record.get("quote_block_number_used"),
        "pool_cheap": record.get("pool_cheap", ""),
        "pool_expensive": record.get("pool_expensive", ""),
        "pair_token0": record.get("pair_token0", ""),
        "pair_token1": record.get("pair_token1", ""),
        "direction": record.get("direction"),
        "est_net_profit_usd": record.get("est_net_profit_usd"),
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def run_verification(
    records: List[Dict[str, Any]],
    runtime_bytecode: str,
    rpc_client: Optional[Any],
    max_calls: int,
    dry_run: bool,
    sample_mode: str = "first",
    seed: int = 0,
) -> Dict[str, Any]:
    """Runs the full decode + (sampled) eth_call pass over `records` and
    returns {"results": [...], "summary": {...}, "projected_request_count":
    int, "n_calls_sent": int}.

    Hard budget invariant: this function raises VerifyArbplanError, WITHOUT
    calling rpc_client.call_raw even once, if max_calls itself exceeds
    HARD_MAX_CALLS, or if the computed sample would (it never should, given
    select_sample's own min()-with-max_calls clamp, but this is checked
    again here rather than trusted implicitly) exceed either cap."""
    if max_calls > HARD_MAX_CALLS:
        raise VerifyArbplanError(
            f"--max-calls {max_calls} exceeds the hard ceiling of {HARD_MAX_CALLS}; refusing "
            f"to build a sample or send anything."
        )

    eligible, n_skipped_no_calldata = filter_eligible(records)
    sample = select_sample(eligible, max_calls, sample_mode, seed)
    projected_request_count = len(sample)
    if projected_request_count > max_calls or projected_request_count > HARD_MAX_CALLS:
        raise VerifyArbplanError(
            f"projected JSON-RPC request count {projected_request_count} exceeds cap "
            f"(--max-calls {max_calls}, hard ceiling {HARD_MAX_CALLS}) -- aborting before "
            f"sending anything."
        )

    sample_ids = {id(r) for r in sample}
    results: List[Dict[str, Any]] = []
    n_calls_sent = 0

    for rec in eligible:
        entry = record_identity(rec)
        entry.update(verify_decode(rec))
        is_sampled = id(rec) in sample_ids
        entry["sampled"] = is_sampled

        if not is_sampled:
            entry["rpc_class"] = "NOT_SAMPLED"
            entry["state_basis"] = ""
            entry["rpc_detail"] = ""
            results.append(entry)
            continue

        request = build_eth_call_request(rec, runtime_bytecode)
        entry["state_basis"] = request["state_basis"]

        if dry_run:
            entry["rpc_class"] = "DRY_RUN_NOT_SENT"
            entry["rpc_detail"] = ""
            entry["dry_run_request"] = {"method": request["method"], "params": request["params"]}
            results.append(entry)
            continue

        assert rpc_client is not None, "rpc_client must be provided when dry_run is False"
        try:
            res = rpc_client.call_raw(request["method"], request["params"])
        except BudgetExhaustedError as exc:
            entry["rpc_class"] = "RPC_ERROR"
            entry["rpc_detail"] = f"BudgetExhaustedError: {exc}"
            results.append(entry)
            continue
        except Exception as exc:  # noqa: BLE001 -- deliberate transport-boundary catch-all
            # tools.shadow.provider.JsonRpcHttpClient.call_raw only catches
            # HTTPError/URLError/TimeoutError/ConnectionError itself -- it does
            # NOT catch e.g. a json.JSONDecodeError from a 200-status response
            # body that is not actually JSON (a misbehaving proxy/rate-limiter
            # returning an HTML page), so that (or any other unclassified
            # exception at this exact network call site) would otherwise
            # propagate up and crash the whole run, silently discarding every
            # already-computed result for records already processed before it
            # (this run's own anti-silent-data-loss requirement forbids a
            # single bad response from doing that). Recorded as RPC_ERROR --
            # never REVERT_OTHER/REVERT_MIN_PROFIT/REVERT_MAX_BLOCK, since this
            # is not a contract revert at all -- with the exception's type and
            # message (never the RPC URL, which no exception raised by
            # provider.py's call path ever embeds) so it stays distinguishable
            # from a classified transport failure or a real revert.
            entry["rpc_class"] = "RPC_ERROR"
            entry["rpc_detail"] = f"UNEXPECTED_TRANSPORT_ERROR: {type(exc).__name__}: {exc}"
            results.append(entry)
            continue
        n_calls_sent += 1

        if res.get("ok"):
            entry["rpc_class"] = "OK_PROFIT"
            entry["rpc_detail"] = ""
        else:
            rpc_class, detail = classify_rpc_error(res.get("error"))
            entry["rpc_class"] = rpc_class
            entry["rpc_detail"] = detail
        results.append(entry)

    summary = build_summary(results, n_skipped_no_calldata, projected_request_count, max_calls, dry_run)
    return {
        "results": results,
        "summary": summary,
        "projected_request_count": projected_request_count,
        "n_calls_sent": n_calls_sent,
    }


def build_summary(
    results: List[Dict[str, Any]],
    n_skipped_no_calldata: int,
    projected_request_count: int,
    max_calls: int,
    dry_run: bool,
) -> Dict[str, Any]:
    sampled = [r for r in results if r.get("sampled")]
    n_sampled = len(sampled)

    rpc_class_counts: Dict[str, int] = {}
    state_basis_counts: Dict[str, int] = {}
    for r in sampled:
        rpc_class_counts[r["rpc_class"]] = rpc_class_counts.get(r["rpc_class"], 0) + 1
        basis = r.get("state_basis") or ""
        if basis:
            state_basis_counts[basis] = state_basis_counts.get(basis, 0) + 1

    n_eligible = len(results)
    n_decode_ok = sum(1 for r in results if r.get("decode_status") == "OK")
    n_decode_mismatch = sum(1 for r in results if r.get("decode_status") == "MISMATCH")
    n_decode_error = sum(1 for r in results if r.get("decode_status") == "DECODE_ERROR")
    mismatch_records = [
        {
            "run_id": r.get("run_id"),
            "target_block": r.get("target_block"),
            "decode_status": r.get("decode_status"),
            "decode_mismatches": r.get("decode_mismatches"),
            "decode_error": r.get("decode_error"),
        }
        for r in results
        if r.get("decode_status") in ("MISMATCH", "DECODE_ERROR")
    ]

    return {
        "n_total_records_in_session": n_eligible + n_skipped_no_calldata,
        "n_skipped_no_calldata": n_skipped_no_calldata,
        "n_eligible_for_decode_check": n_eligible,
        "n_decode_ok": n_decode_ok,
        "n_decode_mismatch": n_decode_mismatch,
        "n_decode_error": n_decode_error,
        "decode_problem_records": mismatch_records,
        "n_sampled_for_eth_call": n_sampled,
        "max_calls": max_calls,
        "hard_max_calls": HARD_MAX_CALLS,
        "projected_request_count": projected_request_count,
        "dry_run": dry_run,
        "rpc_class_counts": rpc_class_counts,
        "state_basis_counts": state_basis_counts,
        "is_degenerate_sample": n_sampled < DEGENERATE_MIN_N,
        "degenerate_min_n": DEGENERATE_MIN_N,
    }


def render_markdown(summary: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# ArbPlan Calldata 验证摘要")
    lines.append("")
    lines.append(f"- 会话内总记录数：{summary['n_total_records_in_session']}")
    lines.append(
        f"- 跳过数（arb_executor_v1_calldata 或 arb_plan 为空，通常对应该条记录自身的 "
        f"arbplan_error）：{summary['n_skipped_no_calldata']}"
    )
    lines.append(f"- 参与 calldata 解码自检的记录数：{summary['n_eligible_for_decode_check']}")
    lines.append(f"  - 解码结果 OK（selector 与全部字段均与 arb_plan 一致）：{summary['n_decode_ok']}")
    lines.append(
        f"  - 解码结果 MISMATCH（selector 或字段值与 arb_plan 不一致，指向编码 bug）："
        f"{summary['n_decode_mismatch']}"
    )
    lines.append(f"  - 解码本身报错（DECODE_ERROR，calldata 结构损坏/长度不合法）：{summary['n_decode_error']}")
    lines.append("")
    lines.append(
        f"- 本次 eth_call 抽样记录数：{summary['n_sampled_for_eth_call']}"
        f"（--max-calls={summary['max_calls']}，硬上限={summary['hard_max_calls']}）"
    )
    lines.append(f"- 预计 / 实际发出的 JSON-RPC 请求数：{summary['projected_request_count']}")
    lines.append(f"- dry_run：{summary['dry_run']}（为 True 时上面这些请求从未真正发出）")
    lines.append("")

    if summary["is_degenerate_sample"]:
        lines.append(
            f"**DEGENERATE**：抽样记录数 {summary['n_sampled_for_eth_call']} < "
            f"{summary['degenerate_min_n']}，下表按 eth_call 结果的分类计数不纳入任何总裁决，仅供参考。"
        )
        lines.append("")

    lines.append("## eth_call 结果分类（仅统计被抽样的记录）")
    lines.append("")
    lines.append("| 分类 | 记录数 | 占抽样数比例 |")
    lines.append("| --- | --- | --- |")
    denom = summary["n_sampled_for_eth_call"]
    rpc_class_counts = summary["rpc_class_counts"]
    if not rpc_class_counts:
        lines.append("| （无抽样记录） | 0 | 无法折算，原因是抽样数为 0 |")
    else:
        for cls in sorted(rpc_class_counts):
            cnt = rpc_class_counts[cls]
            pct = f"{cnt / denom * 100:.1f}%" if denom > 0 else "无法折算，原因是抽样数为 0"
            lines.append(f"| {cls} | {cnt} | {pct} |")
    lines.append("")

    lines.append("## eth_call 使用的状态基准（block 引用来源）")
    lines.append("")
    lines.append("| 基准 | 记录数 |")
    lines.append("| --- | --- |")
    state_basis_counts = summary["state_basis_counts"]
    if not state_basis_counts:
        lines.append("| （无抽样记录） | 0 |")
    else:
        for basis in sorted(state_basis_counts):
            lines.append(f"| {basis} | {state_basis_counts[basis]} |")
    lines.append("")
    lines.append(
        "说明：RECORD_BLOCK 表示该条记录携带了自身的 quote_block_number_used，eth_call 按该区块号执行；"
        "STATE_DRIFT_LATEST 表示该记录未携带可用区块号，eth_call 改用 latest 执行，其结果反映的是"
        "**当前**链上/池子状态，而非该机会最初被报价时的状态，二者不能等同。"
    )
    lines.append("")

    lines.append(
        "说明：REVERT_MIN_PROFIT / REVERT_MAX_BLOCK 是合约按预期拒绝（利润不足 / 目标区块已过期），"
        "REVERT_NO_EDGE（INSUFFICIENT_QUOTE_FOR_REPAY）表示这一圈连本金都没赚回（价差在被模拟的状态里不存在，"
        "常见原因是模拟状态落后于信号块），均属预期结果，不代表 calldata 编码存在问题；REVERT_OTHER 携带的具体 revert 原因需逐条核对是否"
        "指向编码错误；RPC_ERROR 是节点/传输层问题（无法识别的区块、连接失败等），既不是合约 revert，"
        "也不代表机会已消失，不得计入 REVERT_* 或 OK_PROFIT 中的任何一类。"
    )
    lines.append("")

    if summary["decode_problem_records"]:
        lines.append("## 解码自检发现的问题记录（MISMATCH / DECODE_ERROR）")
        lines.append("")
        lines.append("| run_id | target_block | decode_status | 详情 |")
        lines.append("| --- | --- | --- | --- |")
        for rec in summary["decode_problem_records"]:
            detail = rec["decode_mismatches"] if rec["decode_status"] == "MISMATCH" else rec["decode_error"]
            lines.append(f"| {rec['run_id']} | {rec['target_block']} | {rec['decode_status']} | {detail} |")
        lines.append("")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Read-only verifier for ArbPlan/executeArb calldata emitted by the shadow "
            "pipeline (tools/shadow/pipeline.py + tools/live/arbplan.py) against the real "
            "ArbExecutorV1 contract, via ONE eth_call per sampled plan with a state override "
            "(runtime bytecode injected at a placeholder address -- nothing is deployed, "
            "signed, or broadcast). RPC endpoint is read only from the environment "
            "(tools.shadow.provider.load_provider_config's RH_SHADOW_RPC_HTTP_URL / "
            "RH_SHADOW_SECRETS_FILE env vars); there is deliberately no --rpc-url flag."
        )
    )
    p.add_argument(
        "--session-dir", type=Path, required=True,
        help="Shadow pipeline session/run directory containing shadow_orders.jsonl (+ rotated siblings).",
    )
    p.add_argument(
        "--runtime-bytecode", type=Path, required=True,
        help="File with ArbExecutorV1 RUNTIME bytecode hex (0x-prefixed or not). Never invokes solc.",
    )
    p.add_argument(
        "--out", type=Path, default=None,
        help="JSONL per-record output path. Default: <session-dir>/arbplan_verify.jsonl",
    )
    p.add_argument(
        "--out-md", type=Path, default=None,
        help="Chinese markdown summary path. Default: <session-dir>/ARBPLAN_VERIFY.md",
    )
    p.add_argument(
        "--max-calls", type=int, default=DEFAULT_MAX_CALLS,
        help=f"Max eth_call requests to send this run (default {DEFAULT_MAX_CALLS}; hard ceiling "
             f"{HARD_MAX_CALLS}, never raised by any flag).",
    )
    p.add_argument(
        "--sample-mode", choices=("first", "random"), default="first",
        help="Which eligible records get an eth_call when there are more than --max-calls of them.",
    )
    p.add_argument("--seed", type=int, default=0, help="Random seed for --sample-mode random.")
    p.add_argument(
        "--dry-run", action="store_true",
        help="Print/record the eth_call request bodies (method+params only, never the RPC URL) "
             "that WOULD be sent, and exit without sending anything or even reading the RPC URL "
             "env var.",
    )
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    if args.max_calls <= 0:
        print(f"ABORT: --max-calls must be > 0, got {args.max_calls}. Nothing was sent.", file=sys.stderr)
        return 2
    if args.max_calls > HARD_MAX_CALLS:
        print(
            f"ABORT: --max-calls {args.max_calls} exceeds the hard ceiling of {HARD_MAX_CALLS}. "
            f"Nothing was sent.",
            file=sys.stderr,
        )
        return 2

    try:
        runtime_bytecode = load_runtime_bytecode(args.runtime_bytecode)
        records = load_session_records(args.session_dir)
    except VerifyArbplanError as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
        return 2

    eligible, n_skipped = filter_eligible(records)
    sample = select_sample(eligible, args.max_calls, args.sample_mode, args.seed)
    projected = len(sample)
    print(
        f"loaded {len(records)} shadow-order record(s) from {args.session_dir} "
        f"({len(eligible)} eligible, {n_skipped} skipped for missing calldata/arb_plan); "
        f"projected JSON-RPC request count = {projected} "
        f"(--max-calls={args.max_calls}, hard ceiling={HARD_MAX_CALLS})"
    )
    if projected > args.max_calls or projected > HARD_MAX_CALLS:
        print(f"ABORT: projected request count {projected} exceeds cap. Nothing was sent.", file=sys.stderr)
        return 2

    rpc_client: Optional[Any] = None
    if not args.dry_run:
        try:
            config = load_provider_config()
        except RuntimeError as exc:
            print(f"ABORT: {exc}", file=sys.stderr)
            return 2
        base_client = JsonRpcHttpClient(config)
        rpc_client = BudgetedRpcClient(base_client, max_calls=args.max_calls)

    try:
        outcome = run_verification(
            records=records,
            runtime_bytecode=runtime_bytecode,
            rpc_client=rpc_client,
            max_calls=args.max_calls,
            dry_run=args.dry_run,
            sample_mode=args.sample_mode,
            seed=args.seed,
        )
    except VerifyArbplanError as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
        return 2

    out_path = args.out or (args.session_dir / "arbplan_verify.jsonl")
    out_md_path = args.out_md or (args.session_dir / "ARBPLAN_VERIFY.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_md_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "w", encoding="utf-8") as f:
        for r in outcome["results"]:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    out_md_path.write_text(render_markdown(outcome["summary"]), encoding="utf-8")

    if args.dry_run:
        print("--dry-run: request bodies that WOULD be sent (never sent, RPC URL never read):")
        for r in outcome["results"]:
            if r.get("rpc_class") == "DRY_RUN_NOT_SENT":
                print(json.dumps({"target_block": r.get("target_block"), **r["dry_run_request"]}, sort_keys=True))

    print(f"wrote {len(outcome['results'])} record(s) to {out_path}")
    print(f"wrote markdown summary to {out_md_path}")
    print(f"eth_call requests actually sent this run: {outcome['n_calls_sent']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
