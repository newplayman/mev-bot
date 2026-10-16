"""Tier-1 level1 verification for the RH early-exit SMOKE candidate (T238). Read-only, no network, no key.

usage: python3 t1_level1_smoke_verify.py <candidate_dir> <request_dir> <independent_review_dir> <out_json>
                [<gas_plan> <asset_plan> <deployment_evidence>]

With the three production material files given, the binding is the full 18-key set that
early_smoke.main() builds (:670 plus the :671 update); without them only the 14 static keys
are checked and the output says so (not sufficient for a smoke qualification).

Computes the qualification binding with the frozen candidate's own code path (the same
expression early_smoke.main() uses), compares it with the request's EXPECTED-BINDINGS and the
committed independent review, re-verifies that review's provenance with the frozen
create_entrypoint.verify_review_provenance, recomputes every SOURCE-MANIFEST entry and the
trusted-root SHA, and writes the raw output cited by the level1 review JSON.
"""
import hashlib, json, os, sys, time
from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into the frozen candidate
CAND, REQ, IND, OUT = (Path(a) for a in sys.argv[1:5])
MATERIALS = [Path(a) for a in sys.argv[5:8]] if len(sys.argv) >= 8 else None
sys.path.insert(0, str(CAND))
import early_smoke as es  # noqa: E402
import native_wei as nw  # noqa: E402
import create_entrypoint as ce  # noqa: E402


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


checks = []


def check(name, expected, actual):
    checks.append({"check": name, "expected": expected, "actual": actual, "ok": expected == actual})


expected = json.loads((REQ / "EXPECTED-BINDINGS.json").read_text())
exp_b = dict(expected.get("full_stage_bindings") or expected["static_stage_bindings"])
if MATERIALS is None:
    exp_b.pop("candidate_manifest_sha256", None)

# 1. Binding exactly as early_smoke.main() builds it.
bundle = es.SmokeBundle(CAND).verify()
binding = {
    "stage": "smoke",
    "smoke_entry_sha256": bundle["entry_sha256"],
    "smoke_module_sha256": bundle["early_bundle_sha256"],
    "create_entry_sha256": bundle["files"]["create_entrypoint.py"],
    "create_native_sha256": bundle["files"]["native_wei.py"],
    "create_sender_sha256": bundle["files"]["r2_sender.py"],
    "runtime_config_sha256": bundle["runtime_config_sha256"],
    "runtime_sha256": nw.RUNTIME_SHA,
    "source_sha256": nw.SOURCE_SHA,
    "initcode_sha256": nw.INITCODE_SHA,
    "stage_manifest_sha256": sha(CAND / es.SOURCE_MANIFEST),
    "smoke_config_sha256": bundle["smoke_config_sha256"],
    "calldata_template_sha256": es.calldata_template_sha(),
    "cross_sender_rules_sha256": es.cross_sender_rules_sha(),
}
if MATERIALS is not None:  # early_smoke.py:671
    gas_plan, asset_plan, deployment_evidence = MATERIALS
    binding.update({"gas_plan_sha256": sha(gas_plan), "asset_plan_sha256": sha(asset_plan),
                    "deployment_evidence_sha256": sha(deployment_evidence),
                    "candidate_manifest_sha256": sha(CAND / es.SOURCE_MANIFEST)})
check("binding_key_count", 18 if MATERIALS is not None else 14, len(binding))
check("binding_keys", sorted(exp_b), sorted(binding))
for k in sorted(binding):
    check("binding:" + k, exp_b.get(k), binding[k])

# 2. Same values from raw file bytes (independent of the candidate's own hashing code).
raw = {
    "smoke_module_sha256": "early_smoke.py", "smoke_entry_sha256": "early_smoke_entry.py",
    "create_entry_sha256": "create_entrypoint.py", "create_native_sha256": "native_wei.py",
    "create_sender_sha256": "r2_sender.py", "runtime_config_sha256": "runtime-config.json",
    "runtime_sha256": "runtime.bin", "source_sha256": "ArbExecutorV3.sol",
    "initcode_sha256": "initcode.bin", "smoke_config_sha256": "early-smoke-config.json",
    "stage_manifest_sha256": es.SOURCE_MANIFEST,
}
for k, f in raw.items():
    check("rawfile:" + f, exp_b.get(k), sha(CAND / f))
check("rawfile:native_ledger_rebuild.py(F3 untouched)",
      "8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8", sha(CAND / "native_ledger_rebuild.py"))

# 3. Every SOURCE-MANIFEST entry.
man = json.loads((CAND / es.SOURCE_MANIFEST).read_text())
ents = man.get("files")
bad, n = [], 0
for e in ents:
    n += 1
    p = CAND / e["path"]
    if not p.is_file() or sha(p) != e["sha256"]:
        bad.append(e["path"])
# entry count comes from the request (T238 manifest had 309, T361+ frozen manifest has 85); the
# manifest bytes themselves are bound via stage_manifest_sha256/candidate_manifest_sha256 above.
check("manifest_entries", expected.get("candidate_source_manifest_entries", 309), n)
check("manifest_mismatches", [], bad)

# 4. Trusted root and standing envelope R2.
check("trusted_root_sha256", expected["trusted_root_sha256"], sha(CAND / expected["trusted_root_file"]))

# 5. Independent review: committed bytes, bindings, verdict, identity, frozen provenance check.
ind_path = IND / "review.json"
ind = json.loads(ind_path.read_text())
check("independent_review_sha256", expected["independent_review_sha256"], sha(ind_path))
check("independent_verdict", "ACCEPT", ind.get("verdict"))
check("independent_role", "independent_review", ind.get("role"))
for k in sorted(binding):
    check("independent_binding:" + k, binding[k], ind.get(k))
check("independent_reviewer_not_author", True, ind.get("reviewer_uuid") not in (None, "", es.AUTHOR))
committed = json.loads((REQ / "INDEPENDENT-COMMITTED.json").read_text())
prov_args = {"art_git_commit": committed["commit"], "art_review_path": committed["review_path"]}
try:
    prov = ce.verify_review_provenance(ind_path, ind, prov_args, author=es.AUTHOR)
    check("independent_provenance", "OK", "OK")
except Exception as exc:  # RunBlocked or other
    prov = {"error": repr(exc)}
    check("independent_provenance", "OK", repr(exc))

result = {
    "schema": "rh-t1-level1-smoke-verify/v1",
    "verifier_pid": os.getpid(),
    "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "candidate": str(CAND),
    "request": str(REQ),
    "binding": binding,
    "independent_provenance": prov,
    "material_files": [str(p) for p in MATERIALS] if MATERIALS else None,
    "binding_scope": "full-18-key (sufficient for smoke qualification)" if MATERIALS else
                     "static-14-key only (NOT sufficient: early_smoke.py:671 adds 4 more keys)",
    "checks": checks,
    "all_ok": all(c["ok"] for c in checks),
    "network": 0, "key_access": 0,
}
OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
print(json.dumps({"all_ok": result["all_ok"], "n_checks": len(checks),
                  "failed": [c["check"] for c in checks if not c["ok"]], "pid": os.getpid()}))
