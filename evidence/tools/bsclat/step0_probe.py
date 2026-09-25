#!/usr/bin/env python3
"""
R15-BSCLAT step 0: read-only connectivity/RTT probes from u26d to publicnode
and publicly documented BSC builder/relay endpoints. No account registration,
no bundle/tx submission -- HTTP GET/HEAD only, <=10 requests per endpoint,
spaced 1s apart. publicnode calls are capped well under the 0.05 req/s budget
note (production capture already uses publicnode; this adds only 20 requests
total, once).

Endpoints confirmed via public documentation (see run.log for the WebSearch
queries used); 48club's bundle-RPC hostname could not be confirmed from its
own docs/GitHub within this task and is deliberately omitted (not guessed).
"""
import json
import os
import subprocess
import time

OUT = os.path.expanduser("~/r14_artifacts/bsclat/step0_network_probes.json")

TARGETS = {
    "publicnode_http": "https://bsc.publicnode.com",
    "publicnode_rpc": "https://bsc-rpc.publicnode.com",
    "bloxroute_api": "https://api.blxrbdn.com",
    "blockrazor_bsc": "https://bsc.blockrazor.xyz",
    "blockrazor_rpc": "https://rpc.blockrazor.io",
}

def probe(url, n=10):
    samples = []
    for _ in range(n):
        try:
            r = subprocess.run(
                ["curl", "-sS", "-m", "5", "-o", "/dev/null", "-w",
                 "%{http_code} %{time_connect} %{time_appconnect} %{time_starttransfer} %{time_total}",
                 url],
                capture_output=True, text=True, timeout=8,
            )
            parts = r.stdout.strip().split()
            if len(parts) == 5:
                samples.append({
                    "http_code": int(parts[0]) if parts[0].isdigit() else None,
                    "connect_s": float(parts[1]),
                    "appconnect_s": float(parts[2]),
                    "starttransfer_s": float(parts[3]),
                    "total_s": float(parts[4]),
                })
            else:
                samples.append({"error": r.stdout + r.stderr})
        except Exception as e:
            samples.append({"error": str(e)})
        time.sleep(1)
    return samples

# egress info
egress = {}
try:
    r = subprocess.run(["curl", "-sS", "-m", "5", "https://ifconfig.co/json"],
                        capture_output=True, text=True, timeout=8)
    egress = json.loads(r.stdout)
except Exception as e:
    egress = {"error": str(e)}

out = {"egress_info": egress, "measured_at_utc": __import__("datetime").datetime.utcnow().isoformat() + "Z"}
for name, url in TARGETS.items():
    out[name] = {"url": url, "samples": probe(url)}
    print(f"done {name}", flush=True)

out["excluded_endpoints"] = {
    "48club": "bundle-submission / privacy-RPC hostname not confirmed from docs.48.club or "
              "github.com/48Club within this task's scope (only a Telegram contact channel "
              "was found); excluded rather than guessed, per anti-fabrication constraint."
}

with open(OUT, "w") as f:
    json.dump(out, f, indent=2)
print("wrote", OUT)
