from pathlib import Path

source = Path(__file__).with_name("derive_finalizer_v6.py").read_text()
source = source.replace('event["to""]', 'event["to"]')
source = source.replace("finalize_evidence_v6.py", "finalize_evidence_v7.py")
source = source.replace("final_audit_v6.json", "final_audit_v7.json")
destination = Path(__file__).with_name("derive_finalizer_v7_copy.py")
with destination.open("x", encoding="utf-8") as handle:
    handle.write(source)
    handle.flush()
