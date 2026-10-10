"""Offline guardrails for G024H collection limits and evidence classification."""
import json
from pathlib import Path

from tools.onchain_research.gen_g024h_collector import CHAINS, SIGNATURES, TOPICS, V4_SIGNATURE, V4_TOPIC, RPC, candidate_to_targets, closure_transaction_pair, same_to_failure_accounting, sample_address_concentration
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze


def test_runtime_swap_topics_match_canonical_signatures():
    assert TOPICS == ["0x" + keccak256(s.encode()).hex() for s in SIGNATURES]
    assert TOPICS[0] == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    assert TOPICS[1] == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    assert V4_TOPIC == "0x" + keccak256(V4_SIGNATURE.encode()).hex()


def test_network_identity_has_no_api_key_and_unverified_native_currency_is_unknown():
    assert set(CHAINS) == {"gnosis", "opbnb", "manta"}
    assert all("key=" not in x["url"] for x in CHAINS.values())
    assert CHAINS["manta"]["symbol"] is None
    assert CHAINS["manta"]["decimals"] is None


def test_ledger_recovery_counts_requests_once_across_pre_and_post_events(tmp_path: Path):
    ledger=tmp_path/"ledger"/"gnosis.jsonl"; ledger.parent.mkdir()
    events=[{"request_id":"gnosis-000001","state":"dispatched","status_code":None},
            {"request_id":"gnosis-000001","state":"complete","status_code":200},
            {"request_id":"gnosis-000002","state":"dispatched","status_code":None}]
    ledger.write_text("".join(json.dumps(x)+"\n" for x in events))
    client=RPC("gnosis",tmp_path)
    assert client.count == 2
    assert client.seq == 2


def test_prior_rpc_rate_limit_in_any_chain_halts_task_after_restart(tmp_path: Path):
    import tools.onchain_research.gen_g024h_collector as collector
    ledger=tmp_path/"ledger"/"opbnb.jsonl"; ledger.parent.mkdir()
    ledger.write_text(json.dumps({"request_id":"sonic-000001","state":"error","status_code":200,"error":"RPC error: {'code': -32005, 'message': 'rate limited'}"})+"\n")
    collector.GLOBAL_HALT[0]=False
    client=RPC("gnosis",tmp_path)
    assert client.halted is False
    assert collector.GLOBAL_HALT[0] is True
    collector.GLOBAL_HALT[0]=False


def test_unproven_cycle_evidence_stays_unknown_via_shared_closure():
    tx={"hash":"0x01","blockHash":"0x02","blockNumber":"0x3","from":"0x"+"1"*40,"to":"0x"+"2"*40,"value":"0x0"}
    receipt={"transactionHash":"0x01","blockHash":"0x02","blockNumber":"0x3","from":tx["from"],"to":tx["to"],"status":"0x1","logs":[]}
    result=analyze(tx,receipt,chain="gnosis")
    assert result["full_closure"] is None
    assert result["net_profit"] == "UNKNOWN"
    assert result["bot_identity"] == "UNKNOWN"


def test_candidate_to_targets_are_separate_from_unrelated_fullblock_top_to():
    targets=candidate_to_targets([{"to":"0xCandidateA"},{"to":"0xCandidateA"},{"to":"0xCandidateB"}])
    assert targets == ["0xcandidatea","0xcandidateb"]
    fullblock=[{"hash":"0x1","to":"0xUnrelated"},{"hash":"0x2","to":"0xcandidatea"}]
    accounting=same_to_failure_accounting(fullblock,{},targets)
    assert accounting["candidate_target_addresses"] == targets
    assert accounting["matched_transaction_denominator"] == 1
    assert accounting["transactions"][0]["tx_hash"] == "0x2"
    no_matches=same_to_failure_accounting([{"hash":"0x1","to":"0xother"}],{},targets)
    assert no_matches["matched_transaction_denominator"] == 0
    assert no_matches["unknown_or_missing_status_count"] == "UNKNOWN_NO_MATCHED_TRANSACTIONS"
    assert no_matches["full_window_failure_count"] == "UNKNOWN"


def test_missing_receipt_and_incomplete_failure_fee_remain_unknown():
    txs=[{"hash":"0xfailed","to":"0xcandidate"},{"hash":"0xmissing","to":"0xcandidate"}]
    receipt_map={"0xfailed":{"transactionHash":"0xfailed","status":"0x0","gasUsed":"0x10"}}
    accounting=same_to_failure_accounting(txs,receipt_map,["0xcandidate"])
    assert accounting["matched_transaction_denominator"] == 2
    assert accounting["known_status_count"] == 1
    assert accounting["unknown_or_missing_status_count"] == 1
    assert accounting["known_failure_count"] == 1
    assert accounting["known_failure_execution_fees_wei"] == "UNKNOWN"
    assert accounting["transactions"][0]["execution_fee_wei"] == "UNKNOWN"
    assert accounting["transactions"][1]["receipt_state"] == "MISSING"
    assert accounting["transactions"][1]["status"] == "UNKNOWN"


def test_missing_transaction_body_does_not_borrow_receipt_block_fields():
    assert closure_transaction_pair(None,"0xabc") == {"hash":"0xabc"}


def test_candidate_and_fee_sampling_limits_are_hard_capped():
    import inspect
    from tools.onchain_research.gen_g024h_collector import analyze_chain
    assert inspect.signature(analyze_chain).parameters["max_candidates"].default == 50
    assert inspect.signature(analyze_chain).parameters["fee_blocks"].default == 20


def test_request_ledger_recovers_failed_attempt_and_never_reuses_sequence(tmp_path: Path):
    ledger=tmp_path/"ledger"/"gnosis.jsonl"; ledger.parent.mkdir()
    ledger.write_text(json.dumps({"request_id":"gnosis-000007","state":"error","status_code":503,"error":"HTTP 503"})+"\n")
    client=RPC("gnosis",tmp_path)
    assert client.count == 0  # malformed historical entry without pre-dispatch is not a request count
    assert client.seq == 7


def test_sample_address_concentration_keeps_sender_and_recipient_separate():
    metrics=sample_address_concentration([
        {"from":"0xA","to":"0xPool1"},
        {"from":"0xa","to":"0xPool2"},
        {"from":"0xB","to":None},
    ])
    assert metrics["sender_signer"]["denominator"] == 3
    assert metrics["sender_signer"]["top1_share"] == 2/3
    assert metrics["sender_signer"]["hhi"] == 5/9
    assert metrics["recipient"]["denominator"] == 2
    assert metrics["recipient"]["missing_address_count"] == 1
    assert metrics["recipient"]["hhi"] == 0.5
