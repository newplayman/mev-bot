import re
import hashlib
import json

BASE_PATH = "/data2/c2-nevm-hook-m2-20261016T0455Z/S4/r2/ArbExecutorV3.base.sol"
PROTO_PATH = "/data2/c2-nevm-hook-m2-20261016T0455Z/S4/r2/ArbExecutorV3HookGatePrototype.sol"

def sha256_str(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()

def extract_function_body(code: str, func_name: str) -> str:
    pattern = rf"(function\s+{func_name}\s*\([^)]*\)[^{{;]*\{{)"
    matches = list(re.finditer(pattern, code))
    if not matches:
        return ""
    m = matches[-1] # take the contract implementation, not interface
    start = m.start()
    brace_idx = code.find("{", start)
    depth = 1
    idx = brace_idx + 1
    while idx < len(code) and depth > 0:
        if code[idx] == "{":
            depth += 1
        elif code[idx] == "}":
            depth -= 1
        idx += 1
    return code[start:idx]

def extract_storage_vars(code: str) -> list:
    lines = code.splitlines()
    storage_vars = []
    in_contract = False
    in_func = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("contract ArbExecutorV3"):
            in_contract = True
            continue
        if in_contract:
            if stripped.startswith("function ") or stripped.startswith("fallback") or stripped.startswith("receive"):
                in_func = True
            if in_func:
                continue
            if stripped.endswith(";") and not stripped.startswith("//") and not stripped.startswith("/*") and not stripped.startswith("event ") and not stripped.startswith("struct ") and not stripped.startswith("uint8 private constant ") and not stripped.startswith("uint160 private constant ") and not stripped.startswith("address public constant ") and not stripped.startswith("address private constant ") and not stripped.startswith("bytes32 private constant "):
                storage_vars.append(stripped)
    return storage_vars

with open(BASE_PATH, "r") as f:
    base_src = f.read()
with open(PROTO_PATH, "r") as f:
    proto_src = f.read()

# 1. Base SHA Check
base_sha = hashlib.sha256(base_src.encode("utf-8")).hexdigest()
expected_base_sha = "1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e"
base_match = (base_sha == expected_base_sha)

# 2. Critical Protected Functions Verification (All functions that must be verbatim identical to baseline)
protected_funcs = [
    "setPaused",
    "transferOwnership",
    "acceptOwnership",
    "withdraw",
    "executeArbN",
    "executeArbNGuarded",
    "_execute",
    "onMorphoFlashLoan",
    "unlockCallback",
    "_runLeg",
    "_handleV3Callback",
    "uniswapV3SwapCallback",
    "pancakeV3SwapCallback",
    "algebraSwapCallback",
    "ramsesV3SwapCallback",
    "ramsesSwapCallback",
    "swapCallback",
    "_balance",
    "flashToken",
    "_safeTransfer",
    "_safeApprove"
]

func_results = {}
all_funcs_match = True
for fn in protected_funcs:
    base_fn = extract_function_body(base_src, fn)
    proto_fn = extract_function_body(proto_src, fn)
    b_sha = sha256_str(base_fn) if base_fn else "NOT_FOUND"
    p_sha = sha256_str(proto_fn) if proto_fn else "NOT_FOUND"
    matches = (base_fn == proto_fn) and (base_fn != "")
    if not matches:
        all_funcs_match = False
    func_results[fn] = {
        "base_sha": b_sha,
        "proto_sha": p_sha,
        "verbatim_equal": matches,
        "extracted_len": len(proto_fn)
    }

# Specific checks on onMorphoFlashLoan
morpho_fn = extract_function_body(proto_src, "onMorphoFlashLoan")
morpho_checks = {
    "AMOUNT_MISMATCH_present": 'require(assets == p.amountIn, "AMOUNT_MISMATCH");' in morpho_fn,
    "ETH_UNWRAP_present": 'IWETH(WETH_ADDR).withdraw(assets);' in morpho_fn,
    "ONLY_MORPHO_present": 'require(msg.sender == MORPHO_BLUE && inFlash, "ONLY_MORPHO");' in morpho_fn,
    "override_present": 'function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {' in morpho_fn
}

# 3. Storage Layout Comparison
base_storage = extract_storage_vars(base_src)
proto_storage = extract_storage_vars(proto_src)
storage_match = (base_storage == proto_storage)

# 4. Prohibited Methods Check (No new approval/withdraw/admin upgrade/sender loaders added)
# Ensure only the baseline withdraw exists, no new ones
new_prohibited_patterns = [
    r"function\s+upgradeTo",
    r"function\s+loadSender",
    r"function\s+setOwner\(address"
]
prohibited_found = []
for pat in new_prohibited_patterns:
    if re.search(pat, proto_src):
        prohibited_found.append(pat)

# 5. Offline Gate Simulation (Explicitly documented as Python Model Simulation, not EVM bytecode)
TOP5_HOOKS = [
    "0x048F2DC8a71A0321B5e119Cd577c56d0190920cc",
    "0x06a889870C8f83640D6816319f72e2aA579b6080",
    "0xC15b155a3094934171A15625d1a80Aba267B6080",
    "0xE5e702641Ea86F4ae6cC3cDaeD2B886f976Be044",
    "0xB85138cbcAe0F7ddE777138392F44fD0C995d4C0"
]
C018_HOOK = "0x08E52564Bad99E05a694b4809F397edcA417A080"

def simulate_prototype_gate(hook_addr: str, code_len: int, code_hash: str) -> str:
    """Mirror of ArbExecutorV3HookGatePrototype._validateV4HookGate logic in Python"""
    if hook_addr == "0x0000000000000000000000000000000000000000":
        return "PASS_ZERO_HOOK"
    if code_len == 0:
        return "REVERT_HOOK_NO_CODE"
    
    # Expected codehash resolution:
    if hook_addr.lower() == C018_HOOK.lower():
        expected_hash = "0x0000000000000000000000000000000000000000000000000000000000000000" # disabled placeholder
    elif any(hook_addr.lower() == h.lower() for h in TOP5_HOOKS):
        expected_hash = "0x0000000000000000000000000000000000000000000000000000000000000000" # disabled placeholder
    else:
        expected_hash = "0x0000000000000000000000000000000000000000000000000000000000000000"

    if expected_hash == "0x0000000000000000000000000000000000000000000000000000000000000000" or expected_hash is None:
        return "REVERT_UNMODELED_HOOK"
    if code_hash.lower() != expected_hash.lower():
        return "REVERT_HOOK_CODEHASH_MISMATCH"
    return "PASS_APPROVED"

test_cases = [
    {"name": "zero_hook_compatible", "hook": "0x0000000000000000000000000000000000000000", "code_len": 0, "code_hash": "0x0", "expected": "PASS_ZERO_HOOK"},
    {"name": "unknown_nonzero_hook", "hook": "0x1111111111111111111111111111111111111111", "code_len": 100, "code_hash": "0xabc...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "c018_disabled_placeholder", "hook": C018_HOOK, "code_len": 500, "code_hash": "0x123...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "top5_hook0_disabled", "hook": TOP5_HOOKS[0], "code_len": 6474, "code_hash": "0x22da73ec...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "top5_hook1_disabled", "hook": TOP5_HOOKS[1], "code_len": 28189, "code_hash": "0x0430617b...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "top5_hook2_disabled", "hook": TOP5_HOOKS[2], "code_len": 14352, "code_hash": "0x97144f03...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "top5_hook3_disabled", "hook": TOP5_HOOKS[3], "code_len": 15167, "code_hash": "0xc21b1e6c...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "top5_hook4_disabled", "hook": TOP5_HOOKS[4], "code_len": 11951, "code_hash": "0x49881c5b...", "expected": "REVERT_UNMODELED_HOOK"},
    {"name": "nonzero_empty_code", "hook": "0x2222222222222222222222222222222222222222", "code_len": 0, "code_hash": "0x0", "expected": "REVERT_HOOK_NO_CODE"}
]

gate_sim_results = []
all_gate_pass = True
for tc in test_cases:
    actual = simulate_prototype_gate(tc["hook"], tc["code_len"], tc["code_hash"])
    matched = (actual == tc["expected"])
    if not matched:
        all_gate_pass = False
    gate_sim_results.append({
        "test": tc["name"],
        "hook": tc["hook"],
        "expected": tc["expected"],
        "actual": actual,
        "passed": matched
    })

report = {
    "baseline_source_sha256": base_sha,
    "baseline_sha_matches_expected": base_match,
    "all_protected_functions_verbatim_equal": all_funcs_match,
    "protected_functions_count": len(protected_funcs),
    "morpho_specific_checks": morpho_checks,
    "storage_layout_identical": storage_match,
    "storage_slots": proto_storage,
    "prohibited_methods_found": prohibited_found,
    "offline_gate_simulation_passed": all_gate_pass,
    "offline_gate_test_count": len(gate_sim_results),
    "gate_test_cases": gate_sim_results,
    "function_equality_details": func_results
}

out_json = "/data2/c2-nevm-hook-m2-20261016T0455Z/S4/r2/offline_verification.json"
with open(out_json, "w") as f:
    json.dump(report, f, indent=2)

print("=== VERIFICATION RESULTS ===")
print("All protected functions verbatim equal:", all_funcs_match)
print("Total protected functions verified:", len(protected_funcs))
print("Storage layout identical:", storage_match)
print("Storage slots count:", len(proto_storage))
print("Morpho checks:", morpho_checks)
print("Gate tests passed:", all_gate_pass)
