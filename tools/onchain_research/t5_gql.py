#!/usr/bin/env python3
"""T5 helper: Morpho official GraphQL (read-only, stdlib, <=1 rps)."""
import json, time, urllib.request, urllib.error
URL = "https://api.morpho.org/graphql"
_last = [0.0]
def q(query, variables=None, retries=4):
    for a in range(retries):
        dt = time.time() - _last[0]
        if dt < 1.0: time.sleep(1.0 - dt)
        _last[0] = time.time()
        req = urllib.request.Request(URL, json.dumps({"query": query, "variables": variables or {}}).encode(),
              {"content-type": "application/json", "user-agent": "onchain-research-t5/1.0"})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:500]
            if e.code in (429, 502, 503, 504): time.sleep(5 * 2 ** a); continue
            raise RuntimeError(f"HTTP {e.code} {body}")
    raise RuntimeError("retries exhausted")
