from pathlib import Path

source_path = Path(__file__).with_name("finalize_evidence_v5.py")
source = source_path.read_text()
old_block = """        pool0 = events[2]["from"] if len(events) > 2 else None
        pool1 = events[4]["from"] if len(events) > 4 else None
        labels = ("loan_disbursement", "leg0_input", "leg0_output", "leg1_input", "leg1_output", "loan_repayment")
        transfer_ledger = []
        for index, event in enumerate(events):
            segment = labels[index] if index < len(labels) else "UNCLASSIFIED"
            matched_call = next((row for row in direct_frames if (row["token"], row["from"], row["to"], row["amount"]) == (event["token"], event["from"], event["to"], event["amount"])), None)
            transfer_ledger.append({
                "segment": segment, "token": event["token"], "sender": event["from"], "recipient": event["to"],
                "actual_transfer_amount": event["amount"], "call_amount": matched_call["amount"] if matched_call else None,
                "call_matches_event": matched_call is not None,
                "sample_transfer_rate": sample_transfer_rate(matched_call["amount"], event["amount"]) if matched_call else {"status": "UNKNOWN", "bps": None},
            })
"""
new_block = """        mid_tokens = sorted({row["token"] for row in events if row["token"] != weth})
        intermediate = mid_tokens[0] if len(mid_tokens) == 1 else None
        pool0 = next((row["to"] for row in events if row["token"] == weth and row["from"] == EXECUTOR and row["to"] != LENDER), None)
        pool1 = next((row["to"] for row in events if row["token"] == intermediate and row["from"] == EXECUTOR), None)
        transfer_ledger = []
        for event in events:
            if event["from"] == LENDER and event["to"] == EXECUTOR and event["token"] == weth:
                segment = "loan_disbursement"
            elif event["from"] == EXECUTOR and event["to"] == LENDER and event["token"] == weth:
                segment = "loan_repayment"
            elif event["from"] == EXECUTOR and event["to"] == pool0 and event["token"] == weth:
                segment = "leg0_input"
            elif event["from"] == pool0 and event["to"] == EXECUTOR and event["token"] == intermediate:
                segment = "leg0_output"
            elif event["from"] == EXECUTOR and event["to"] == pool1 and event["token"] == intermediate:
                segment = "leg1_input"
            elif event["from"] == pool1 and event["to"] == EXECUTOR and event["token"] == weth:
                segment = "leg1_output"
            else:
                segment = "UNCLASSIFIED"
            matched_call = next((row for row in direct_frames if (row["token"], row["from"], row["to"], row["amount"]) == (event["token"], event["from"], event["to"], event["amount"])), None)
            transfer_ledger.append({
                "segment": segment, "token": event["token"], "sender": event["from"], "recipient": event["to""],
                "actual_transfer_amount": event["amount"], "call_amount": matched_call["amount"] if matched_call else None,
                "call_matches_event": matched_call is not None,
                "sample_transfer_rate": sample_transfer_rate(matched_call["amount"], event["amount"]) if matched_call else {"status": "UNKNOWN", "bps": None},
            })
        segment_map = {row["segment"]: row for row in transfer_ledger}
        required_segments = {"loan_disbursement", "leg0_input", "leg0_output", "leg1_input", "leg1_output", "loan_repayment"}
        segment_classification_complete = len(transfer_ledger) == 6 and set(segment_map) == required_segments and pool0 is not None and pool1 is not None and intermediate is not None
        complete_leg_amount_linkage = bool(segment_classification_complete and
            segment_map["loan_disbursement"]["actual_transfer_amount"] == segment_map["leg0_input"]["actual_transfer_amount"] and
            segment_map["leg0_output"]["actual_transfer_amount"] == segment_map["leg1_input"]["actual_transfer_amount"] and
            segment_map["loan_disbursement"]["actual_transfer_amount"] == segment_map["loan_repayment"]["actual_transfer_amount"])
        leg_profit = segment_map["leg1_output"]["actual_transfer_amount"] - segment_map["loan_repayment"]["actual_transfer_amount"] if segment_classification_complete else None
"""
if old_block not in source:
    raise RuntimeError("expected original transfer block missing")
source = source.replace(old_block, new_block)
source = source.replace("        event_bound = (\n", "        profit_amount_linkage = event.get(\"profit\") == leg_profit\n        event_bound = (\n")
source = source.replace(
    "            exact_balance_coverage, all_transfer_pairs, event_bound, canonical_parent,",
    "            exact_balance_coverage, all_transfer_pairs, segment_classification_complete, complete_leg_amount_linkage, profit_amount_linkage, event_bound, canonical_parent,",
)
source = source.replace(
    "            \"transfer_ledger\": transfer_ledger,\n",
    "            \"transfer_ledger\": transfer_ledger, \"pool0\": pool0, \"pool1\": pool1, \"intermediate_token\": intermediate,\n"
    "            \"segment_classification_complete\": segment_classification_complete, \"complete_leg_amount_linkage\": complete_leg_amount_linkage, \"profit_amount_linkage\": profit_amount_linkage,\n",
)
source = source.replace(
    "    out = {\n",
    "    token_matrix = json.load(open(os.path.join(prior_dir, \"token_matrix.json\"), \"rb\"))\n"
    "    matrix_status_counts = Counter(str(row.get(\"status\", \"UNKNOWN\")) for row in token_matrix)\n"
    "    eligible_recommendations = [row.get(\"production_eligible_recommendation\") for row in token_matrix]\n"
    "    matrix_all_ineligible = len(token_matrix) == 139 and len(eligible_recommendations) == 139 and all(value is False for value in eligible_recommendations)\n"
    "    out = {\n"
    "        \"token_matrix_audit\": {\"rows\": len(token_matrix), \"status_counts\": dict(matrix_status_counts), \"production_eligible_recommendation_all_false\": matrix_all_ineligible},\n",
)
source = source.replace("\"eligible_all_false\": intake[\"old_sample_summary_counts\"][\"eligible_all_false\"],", "\"eligible_all_false\": matrix_all_ineligible,")
source = source.replace("\"tokens_total\": intake[\"old_sample_summary_counts\"][\"tokens_total\"],", "\"tokens_total\": len(token_matrix),")
source = source.replace("\"tokens_untested\": intake[\"old_sample_summary_counts\"][\"tokens_untested\"],", "\"tokens_untested\": matrix_status_counts.get(\"UNTESTED\", 0),")
source = source.replace("analysis/final_audit_v4.json", "analysis/final_audit_v6.json")
source = source.replace('os.path.join(ROOT, "analysis", "final_audit_v4.json")', 'os.path.join(ROOT, "analysis", "final_audit_v6.json")')
if "analysis\", \"final_audit_v6.json" not in source:
    raise RuntimeError("final output path was not changed")
destination = Path(__file__).with_name("finalize_evidence_v6.py")
with destination.open("x", encoding="utf-8") as handle:
    handle.write(source)
    handle.flush()
