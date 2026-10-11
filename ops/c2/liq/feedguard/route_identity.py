#!/usr/bin/env python3
"""c2-liq: exactly one read-only eth_chainId POST per route (template mapping). No wallet key; route auth token read
from its file in-process only (never printed). No retry. Records HTTP status and short redacted body."""
import json, re, time, urllib.request, urllib.error
cfg = json.load(open("r028-live-config.template.json"))
EXPECT = {"eira_az3": "eiranodes.dev", "blockrazor_us": "blockrazor.io", "rh_official": "rpc.mainnet.chain.robinhood.com"}
for n, r in cfg["routes"].items():
    assert EXPECT[n] in r["endpoint"], f"route/host mismatch {n}"
out = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "wallet_key_opened": False, "attempts_per_route": 1, "routes": {}}
for n, r in cfg["routes"].items():
    h = {"Content-Type": "application/json", "User-Agent": "rh-probe/1.0"}; a = r.get("auth", {})
    if a.get("type") == "header_file": h[a["header"]] = open(a["path"]).read().strip()
    elif a.get("type") == "bearer_file": h["Authorization"] = "Bearer " + open(a["path"]).read().strip()
    req = urllib.request.Request(r["endpoint"], json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}).encode(), h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            st, body = resp.status, resp.read(300).decode(errors="replace")
    except urllib.error.HTTPError as e:
        st, body = e.code, (e.read(300) or b"").decode(errors="replace")
    except Exception as e:
        st, body = None, type(e).__name__
    body = re.sub(r"[A-Za-z0-9_\-]{24,}", "<redacted>", body)[:200]
    ok = st == 200 and '"result"' in body
    send_only = st == 400 and "invalid json request method" in body.lower()
    out["routes"][n] = {"host": r["endpoint"].split("/")[2], "http_status": st, "body": body,
                        "verdict": "PASS" if ok else ("PASS_SEND_ONLY_AUTH_ACCEPTED" if send_only else "REJECTED_OR_UNKNOWN")}
print(json.dumps(out, indent=1))
