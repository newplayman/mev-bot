#!/usr/bin/env python3
"""Finite, offline parser and threshold decision logic for Sui daily trigger."""
from __future__ import annotations
import hashlib, json
from datetime import datetime, timezone
from decimal import Decimal

def utc(value: str) -> datetime:
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.tzinfo is None: raise ValueError("timestamp requires timezone")
    return d.astimezone(timezone.utc)

def classify(event_count, bonus_usd, coverage_complete=True):
    reasons=[]
    if event_count is not None and event_count > 200: reasons.append("event_count > 200")
    if bonus_usd is not None and Decimal(str(bonus_usd)) > 2000: reasons.append("estimated_executor_bonus_usd > 2000")
    if reasons: return "TRIGGER: " + " and ".join(reasons)
    if event_count is None: return "BLOCKED"
    if not coverage_complete: return "BLOCKED"
    if bonus_usd is None: return "PRICE_BLOCKED"
    return "NO_TRIGGER: event_count <= 200 and estimated_executor_bonus_usd <= 2000"

def parse_records(records, start_utc, end_utc, source_complete=False):
    start,end=utc(start_utc),utc(end_utc)
    if (end-start).total_seconds()!=86400: raise ValueError("window must be exactly 24h")
    seen=set(); selected=[]; gaps=[]
    for row in records:
        ts=row.get("timestamp_utc")
        if not ts: gaps.append("missing_timestamp"); continue
        t=utc(ts)
        if not (start <= t < end): continue
        digest=row.get("digest"); seq=row.get("event_seq")
        if not digest or seq is None: gaps.append("missing_digest_or_event_seq"); continue
        key=(digest,str(seq))
        if key in seen: continue
        seen.add(key); selected.append(row)
    return {"event_count":len(selected),"unique_tx":len({r["digest"] for r in selected}),"records":selected,"gaps":gaps,"coverage_complete":bool(source_complete and not gaps)}

def sha256(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for b in iter(lambda:f.read(1<<20),b""): h.update(b)
    return h.hexdigest()
