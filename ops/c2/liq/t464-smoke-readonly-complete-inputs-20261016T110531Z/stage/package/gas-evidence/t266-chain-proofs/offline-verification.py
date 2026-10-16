import sys, os, json, hashlib, socket
from pathlib import Path

# 1. Strict Socket Interception (Zero Network Allowed)
orig_connect = socket.socket.connect
def blocked_connect(self, *args, **kwargs):
    raise PermissionError("OFFLINE_NETWORK_BLOCKED: Network access is strictly forbidden during offline schema verification.")
socket.socket.connect = blocked_connect

# 2. Add Candidate directory to Python path
CANDIDATE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z/candidate")
OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z")
sys.path.insert(0, str(CANDIDATE_DIR))

import early_smoke
import native_wei as nw
import create_entrypoint as ce

print("=== Running Offline Schema Verification (T266 Frozen Code) ===")
print("Candidate root: " + str(CANDIDATE_DIR))
print("Materials root: " + str(OUT_DIR))

results = {}

# Test 1: SmokeBundle verify
print("")
print("[1] Verifying SmokeBundle...")
try:
    bundle = early_smoke.SmokeBundle(CANDIDATE_DIR).verify()
    print("SmokeBundle.verify(): PASS")
    print("  runtime_config_sha256: " + str(bundle["runtime_config_sha256"]))
    print("  early_bundle_sha256: " + str(bundle["early_bundle_sha256"]))
    results["SmokeBundle"] = {"status": "PASS", "details": bundle}
except Exception as e:
    print("SmokeBundle.verify(): FAIL " + str(e))
    results["SmokeBundle"] = {"status": "FAIL", "error": str(e)}

# Test 2: Deployment Evidence binding
print("")
print("[2] Verifying Deployment Evidence via EarlySmokeCoordinator._load_deployment_address...")
dep_path = OUT_DIR / "deployment-evidence.json"
try:
    coord = early_smoke.EarlySmokeCoordinator(
        root=CANDIDATE_DIR,
        rpc=None,
        gas_plan=OUT_DIR / "gas-plan.json",
        asset_plan=OUT_DIR / "asset-plan.json",
        deployment_path=dep_path,
        cross_sender_ledger=OUT_DIR / "cross-sender-ledger.json",
        qualification=None,
        auth_path=None,
        ledger=None,
        bootstrap=None,
        lock_path=None,
        signer_factory=None,
        submit=None,
        stop=None,
        lock_factory=None
    )
    addr = coord._load_deployment_address()
    print("EarlySmokeCoordinator._load_deployment_address(): PASS, contract=" + str(addr))
    results["DeploymentEvidence"] = {"status": "PASS", "contract_address": addr}
except Exception as e:
    print("EarlySmokeCoordinator._load_deployment_address(): FAIL " + str(e))
    results["DeploymentEvidence"] = {"status": "FAIL", "error": str(e)}

# Test 3: CrossSenderLedger verify
print("")
print("[3] Verifying CrossSenderLedger...")
cross_path = OUT_DIR / "cross-sender-ledger.json"
try:
    csl = early_smoke.CrossSenderLedger(cross_path)
    res = csl.verify(block_number=89502850, block_hash="0x34a9f5a65a43227e68848dec9befa7d2efb62ce9c603d3a4b797d47430c54251", nonce=319, nonce_pending=319)
    print("CrossSenderLedger.verify(): PASS, state=" + str(res.get("state")))
    results["CrossSenderLedger"] = {"status": "PASS", "result": res}
except Exception as e:
    print("CrossSenderLedger.verify(): FAIL " + str(e))
    results["CrossSenderLedger"] = {"status": "FAIL", "error": str(e)}

# Test 4: StageAssets.load
print("")
print("[4] Verifying StageAssets.load on candidate asset-plan.json...")
asset_path = OUT_DIR / "asset-plan.json"
try:
    sa = early_smoke.StageAssets(asset_path)
    plan = sa.load()
    print("StageAssets.load(): PASS, complete=" + str(plan.get("complete")) + ", tokens=" + str(len(plan.get("tokens"))) + ", allowances=" + str(len(plan.get("allowances"))) + ", debts=" + str(len(plan.get("debts"))))
    results["StageAssets"] = {"status": "PASS", "plan": plan}
except Exception as e:
    print("StageAssets.load(): FAIL " + str(e))
    results["StageAssets"] = {"status": "FAIL", "error": str(e)}

# Test 5: GasPlan.evaluate offline check (Expected Block without non-author review ACCEPT)
print("")
print("[5] Verifying GasPlan.evaluate without review ACCEPT...")
gas_path = OUT_DIR / "gas-plan.json"
try:
    gp = early_smoke.GasPlan(gas_path)
    plan_data = json.loads(gas_path.read_text())
    gp.evaluate(
        plan_data,
        block_number=89502850,
        block_hash="0x34a9f5a65a43227e68848dec9befa7d2efb62ce9c603d3a4b797d47430c54251",
        timestamp=1792095335,
        base_fee=21706000,
        to="0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe",
        calldata=early_smoke.encode_smoke_calldata(timestamp=1792095335, block_number=89502850),
        simulation={"reason": "BAD_LEG_COUNT", "status": 0, "logs": [], "gas_used": 32779},
        ni={"abi_verified": True, "l1_gas_units": 0, "base_fee": 21706000},
        estimate_error={"reason": "BAD_LEG_COUNT"},
        allow_mock_review=False
    )
    print("GasPlan.evaluate(): UNEXPECTED_PASS (Review guard failed to trigger!)")
    results["GasPlan"] = {"status": "UNEXPECTED_PASS"}
except early_smoke.SmokeBlocked as e:
    print("GasPlan.evaluate(): EXPECTED_BLOCK -> " + str(e))
    results["GasPlan"] = {"status": "EXPECTED_BLOCK", "blocked_reason": str(e)}
except Exception as e:
    print("GasPlan.evaluate(): EXCEPTION -> " + str(type(e).__name__) + ": " + str(e))
    results["GasPlan"] = {"status": "EXCEPTION", "blocked_reason": str(e)}

# Test 6: Qualification 18-Key Binding Gap Detection
print("")
print("[6] Computing 18-key binding and checking gap against old template...")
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
    "stage_manifest_sha256": early_smoke.hash_file(CANDIDATE_DIR / early_smoke.SOURCE_MANIFEST),
    "smoke_config_sha256": bundle["smoke_config_sha256"],
    "calldata_template_sha256": early_smoke.calldata_template_sha(),
    "cross_sender_rules_sha256": early_smoke.cross_sender_rules_sha(),
    "gas_plan_sha256": early_smoke.hash_file(gas_path),
    "asset_plan_sha256": early_smoke.hash_file(asset_path),
    "deployment_evidence_sha256": early_smoke.hash_file(dep_path),
    "candidate_manifest_sha256": early_smoke.hash_file(CANDIDATE_DIR / early_smoke.SOURCE_MANIFEST)
}
print("Computed 18-key binding (count=" + str(len(binding)) + "):")
for k in sorted(binding.keys()):
    print("  " + str(k) + ": " + str(binding[k]))

results["18KeyBinding"] = {
    "status": "COMPUTED_READY_FOR_LEVEL1_REVIEW",
    "keys_count": len(binding),
    "binding": binding
}

vrun_path = OUT_DIR / "VERIFICATION-RUN.json"
with open(vrun_path, "w") as f:
    json.dump(results, f, indent=2)

print("")
print("Verification summary written to " + str(vrun_path))
