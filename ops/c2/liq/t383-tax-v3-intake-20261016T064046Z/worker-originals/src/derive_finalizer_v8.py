from pathlib import Path

source = Path(__file__).with_name("finalize_evidence_v7.py").read_text()
old = '"arb_executed_n": event, "transfer_ledger": transfer_ledger,'
new = ('"arb_executed_n": event, "transfer_ledger": transfer_ledger, "pool0": pool0, "pool1": pool1, '
       '"intermediate_token": intermediate, "segment_classification_complete": segment_classification_complete, '
       '"complete_leg_amount_linkage": complete_leg_amount_linkage, "profit_amount_linkage": profit_amount_linkage,')
if old not in source:
    raise RuntimeError("transfer ledger output location missing")
source = source.replace(old, new)
source = source.replace("final_audit_v7.json", "final_audit_v8.json")
destination = Path(__file__).with_name("finalize_evidence_v8.py")
with destination.open("x", encoding="utf-8") as handle:
    handle.write(source)
    handle.flush()
