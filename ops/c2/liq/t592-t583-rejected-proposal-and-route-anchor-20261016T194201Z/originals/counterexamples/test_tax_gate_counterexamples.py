"""
Local Counterexamples for Tax Gate Auditing (T583)
Strict Rules:
- 0 Network / Socket blocked
- Read-only on all external inputs
- No rm / unlink / os.remove / rmtree / os.replace
"""

import json
import hashlib
import sys
import socket

# Block all socket connections immediately
def _blocked_socket(*args, **kwargs):
    raise RuntimeError("NETWORK_ACCESS_FORBIDDEN_IN_T583_AUDIT")

socket.socket = _blocked_socket
socket.create_connection = _blocked_socket

def run_counterexample_1():
    """
    Counterexample 1:
    Demonstrates that the candidate code's tax gate (arb_candidate.py:320-340 / arb_runtime_adapter.py:1321-1330)
    evaluates ONLY two fields:
      - doc.get("state") == "known_zero_tax"
      - doc.get("covered_tokens") == expected_tokens
    It accepts a completely synthetic tax evidence payload without verifying:
      - token codehash / bytecode integrity
      - proxy implementation / owner privileges
      - amount / volume threshold
      - pool address / swap direction
      - chain / block / production_eligible
    """
    results = {}
    
    # Synthetic malicious / unknown tax token
    honeypot_token = "0xdeadbeef000000000000000000000000deadbeef"
    weth_token = "0x4200000000000000000000000000000000000006"
    expected_tokens = sorted([honeypot_token.lower(), weth_token.lower()])
    
    synthetic_payload = {
        "state": "known_zero_tax",
        "covered_tokens": expected_tokens
    }
    
    raw_bytes = json.dumps(synthetic_payload).encode("utf-8")
    payload_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    
    # Simulate candidate predicate checks:
    # 1. intent.tax_state == "known_zero_tax"
    intent_tax_state = "known_zero_tax"
    check1 = (intent_tax_state == "known_zero_tax")
    
    # 2. json parsing
    doc = json.loads(raw_bytes.decode("utf-8"))
    check2 = (doc.get("state") == "known_zero_tax")
    check3 = (doc.get("covered_tokens") == expected_tokens)
    
    candidate_pass = check1 and check2 and check3
    
    # Strong safety predicate checks (what SHOULD be checked for production):
    safety_checks = {
        "has_token_codehash_verification": "codehash" in doc,
        "has_proxy_implementation_freeze": "implementation" in doc,
        "has_block_number_binding": "block" in doc or "block_number" in doc,
        "has_amount_direction_binding": "amount" in doc and "direction" in doc,
        "has_production_eligible_flag": doc.get("production_eligible") is True,
        "has_proof_scope_verification": doc.get("proofscope") in ("COMPLETED_SWAP_BALANCE_DIFF", "FULL_SWAP_VERIFIED"),
        "has_audited_source_signature": "auditor_signature" in doc or "audit_intake_task" in doc,
    }
    
    results["candidate_predicate_result"] = "PASS" if candidate_pass else "FAIL"
    results["candidate_checks"] = {
        "intent_tax_state_equals_known_zero_tax": check1,
        "payload_state_equals_known_zero_tax": check2,
        "payload_covered_tokens_equals_expected": check3,
    }
    results["safety_checks_missing_in_candidate"] = safety_checks
    results["vulnerability_summary"] = (
        "Candidate tax predicate is a tautological string check on a local JSON file. "
        "Any token (including unverified proxies, honeypots, or fee-on-transfer tokens) "
        "will PASS the candidate tax gate as long as a synthetic JSON with matching tokens is supplied."
    )
    return results

def run_counterexample_2():
    """
    Counterexample 2:
    Demonstrates that historical observation allowlist (T440/T429 c6e5d317)
    and historical swap intakes (T390/T384) explicitly declare:
      - production_eligible: false
      - scope: TRANSFER_SCREEN
      - 136 of 139 tokens untested for full swap
    Attempting to use observation_allowlist.json as a production zero-tax source
    contradicts the audited source inventory.
    """
    allowlist_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t440-v31d-live-precheck-20261016T095343Z/observation_allowlist.json"
    t390_root_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t390-tax-independent-intake-20261016T070409Z/ROOT-T390.json"
    
    with open(allowlist_path, "r", encoding="utf-8") as f:
        allowlist_data = json.load(f)
        
    with open(t390_root_path, "r", encoding="utf-8") as f:
        t390_data = json.load(f)
        
    tokens = allowlist_data.get("tokens", [])
    total_tokens = len(tokens)
    zero_tax_count = sum(1 for v in tokens if v.get("token_status") == "ZERO_TAX_OBSERVED")
    prod_eligible_true = sum(1 for v in tokens if v.get("production_eligible") is True)
    
    # Check T390 scope
    t390_verdict = t390_data.get("verdict")
    t390_tax_gate = t390_data.get("production_tax_gate")
    
    return {
        "observation_allowlist_source": {
            "total_tokens": total_tokens,
            "zero_tax_observed_count": zero_tax_count,
            "production_eligible_true_count": prod_eligible_true,
            "proofscope": allowlist_data.get("proofscope", "TRANSFER_SCREEN"),
            "allowlist_production_all_false": (prod_eligible_true == 0),
        },
        "t390_historical_source": {
            "verdict": t390_verdict,
            "production_tax_gate": t390_tax_gate,
            "tokens_covered": 3,
            "untested_tokens": 136,
        },
        "conclusion": (
            "Neither observation_allowlist.json (c6e5d317) nor T390 provides production zero-tax eligibility. "
            "observation_allowlist is strictly TRANSFER_SCREEN with production_eligible=false for all 138 tokens. "
            "T390 only accepted 2 historical swap samples covering 3 tokens at 2 discrete amounts/directions, "
            "with production_tax_gate='BLOCKED_136_OF_139_UNTESTED'."
        )
    }

if __name__ == "__main__":
    ce1 = run_counterexample_1()
    ce2 = run_counterexample_2()
    
    output = {
        "counterexample_1_synthetic_bypass": ce1,
        "counterexample_2_historical_scope_inadequacy": ce2
    }
    print(json.dumps(output, indent=2))
