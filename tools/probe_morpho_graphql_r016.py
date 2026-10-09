#!/usr/bin/env python3
"""Bounded official Morpho GraphQL schema discovery through RpcPool only."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from research.base.rpc_pool import RpcCallError, RpcPool

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
TYPE_REF = "kind name ofType { kind name ofType { kind name ofType { kind name } } }"


def run_query(pool: RpcPool, label: str, query: str) -> dict:
    try:
        meta = pool.query_morpho_graphql(query, timeout=20, return_meta=True)
    except RpcCallError as exc:
        details = getattr(exc, "details", None)
        if details and details.get("raw_text"):
            (DATA / "raw" / f"{label}.json").write_text(details["raw_text"], encoding="utf-8")
            metadata = {k: details.get(k) for k in ("provider", "request_id", "attempt_id", "raw_sha256", "http_status")}
            (DATA / "meta" / f"{label}.json").write_text(json.dumps(metadata, indent=2) + "\n")
        print(f"{label}: error={str(exc)}")
        return {"errors": True}
    raw = meta.pop("raw_text")
    (DATA / "raw" / f"{label}.json").write_text(raw, encoding="utf-8")
    metadata = {k: meta[k] for k in ("provider", "request_id", "attempt_id", "raw_sha256", "http_status")}
    (DATA / "meta" / f"{label}.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"{label}: provider={meta['provider']} request_id={meta['request_id']} attempt_id={meta['attempt_id']} http={meta['http_status']} raw_sha256={meta['raw_sha256']} raw_bytes={len(raw.encode())}")
    return meta["body"]


def named_type(node: dict | None) -> str | None:
    while node:
        if node.get("name"):
            return node["name"]
        node = node.get("ofType")
    return None


def main() -> int:
    (DATA / "raw").mkdir(parents=True, exist_ok=True)
    (DATA / "meta").mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(public_endpoints=False, start_rps=0.2)
    root_query = """query R016QueryRootSchema {
      __type(name: "Query") {
        fields(includeDeprecated: true) {
          name
          args { name type { kind name ofType { kind name ofType { kind name ofType { kind name } } } } }
          type { kind name ofType { kind name ofType { kind name ofType { kind name } } } }
        }
      }
    }"""
    root = run_query(pool, "schema_query_root", root_query)
    if "data" not in root:
        return 2
    fields = root["data"]["__type"]["fields"]
    selected = [f for f in fields if "transaction" in f["name"].lower() or "liquidat" in f["name"].lower()]
    print("query_fields=" + json.dumps(selected, separators=(",", ":")))
    names = set()
    for field in selected:
        for arg in field.get("args", []):
            name = named_type(arg.get("type"))
            if name and name not in {"String", "Int", "Float", "Boolean", "ID"}:
                names.add(name)
        output = named_type(field.get("type"))
        if output:
            names.add(output)
    if names:
        aliases = []
        for i, name in enumerate(sorted(names)):
            safe_name = name.replace('"', '')
            aliases.append(f't{i}: __type(name: "{safe_name}") {{ name kind inputFields {{ name type {{ kind name ofType {{ kind name ofType {{ kind name }} }} }} }} fields {{ name type {{ kind name ofType {{ kind name ofType {{ kind name }} }} }} }} possibleTypes {{ name }} }}')
        type_query = "query R016TransactionTypeSchema { " + " ".join(aliases) + " }"
        types = run_query(pool, "schema_transaction_types", type_query)
        if "data" in types:
            print("transaction_types=" + json.dumps(types["data"], separators=(",", ":")))
    pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
