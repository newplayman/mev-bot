"""Pure path rebasing helpers for an immutable T106 manifest snapshot."""
from copy import deepcopy
import argparse, json
from pathlib import Path

def _rewrite(value, old_data, new_data, old_code, new_code):
    if isinstance(value, dict): return {k:_rewrite(v,old_data,new_data,old_code,new_code) for k,v in value.items()}
    if isinstance(value, list): return [_rewrite(v,old_data,new_data,old_code,new_code) for v in value]
    if isinstance(value, str):
        if value == old_data or value.startswith(old_data + "/"): return new_data + value[len(old_data):]
        if value == old_code or value.startswith(old_code + "/"): return new_code + value[len(old_code):]
    return value

def rebase_manifest(manifest, old_data, new_data, old_code, new_code):
    """Return an independent mapped manifest; IDs/statuses/budgets stay byte-values."""
    return _rewrite(deepcopy(manifest), old_data, new_data, old_code, new_code)

def validate_continuation(manifest, ledger):
    """Reject missing/duplicate work and budget regression without inventing counts."""
    if not isinstance(ledger.get("requests_used"), int) or ledger["requests_used"] < 0:
        raise ValueError("request ledger count missing or invalid")
    if ledger["requests_used"] > 300000:
        raise ValueError("durable request ledger exceeds the registered 300000-request ceiling")
    complete=manifest.get("completed", [])
    pending=manifest.get("pending", [])
    cids=[x.get("id") for x in complete if isinstance(x,dict)]
    pids=[x.get("id") for x in pending if isinstance(x,dict)]
    if len(cids)!=len(set(cids)) or len(pids)!=len(set(pids)) or set(cids)&set(pids):
        raise ValueError("window IDs duplicate or overlap")
    if manifest.get("requests_used", ledger["requests_used"]) > ledger["requests_used"]:
        raise ValueError("manifest request count exceeds durable ledger")
    return {"completed_ids":cids,"pending_ids":pids,"requests_used":ledger["requests_used"]}

def main():
    p=argparse.ArgumentParser(description="Create new, path-rebased T106 manifest files without replacing existing files")
    p.add_argument("--manifest",required=True); p.add_argument("--ledger",required=True)
    p.add_argument("--out-dir",required=True); p.add_argument("--old-data",required=True)
    p.add_argument("--new-data",required=True); p.add_argument("--old-code",required=True); p.add_argument("--new-code",required=True)
    a=p.parse_args(); out=Path(a.out_dir)
    out.mkdir(parents=True,exist_ok=False)
    raw=Path(a.manifest).read_bytes(); ledger_raw=Path(a.ledger).read_bytes()
    m=json.loads(raw); ledger=json.loads(ledger_raw)
    mapped=rebase_manifest(m,a.old_data,a.new_data,a.old_code,a.new_code)
    check=validate_continuation(mapped,ledger)
    (out/"manifest.original.json").write_bytes(raw)
    (out/"manifest.json").write_text(json.dumps(mapped,indent=2)+"\n")
    (out/"request_ledger.original.json").write_bytes(ledger_raw)
    (out/"request_ledger.json").write_bytes(ledger_raw)
    print(json.dumps({"completed_ids":check["completed_ids"],"pending_ids":check["pending_ids"],
                      "requests_used":check["requests_used"],"mapped_manifest":str(out/"manifest.json"),
                      "original_manifest":str(out/"manifest.original.json"),
                      "original_ledger":str(out/"request_ledger.original.json")},indent=2))

if __name__=="__main__": main()
