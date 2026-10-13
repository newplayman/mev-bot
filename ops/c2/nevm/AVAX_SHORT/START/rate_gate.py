import os, sys, json, time, datetime as dt
from pathlib import Path

DEFAULT_GATE_FILE = Path("/home/u00/mev-research/nevm/t106_nc/avax_resume_20261013T1200Z/rate_gate.json")

def get_gate_file(gate_file=None) -> Path:
    if gate_file is not None:
        return Path(gate_file)
    env = os.environ.get("NC_RATE_GATE_FILE")
    if env:
        return Path(env)
    return DEFAULT_GATE_FILE

def _utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def read_gate(gate_file=None) -> dict:
    gf = get_gate_file(gate_file)
    if not gf.exists():
        return {
            "status": "OK",
            "paused": False,
            "consecutive_429_403": 0,
            "last_endpoint_alias": None,
            "last_status_code": None,
            "last_update_utc": _utc_now()
        }
    try:
        data = json.loads(gf.read_text())
        if not isinstance(data, dict):
            raise ValueError("Gate data not a dict")
        return data
    except Exception as e:
        sys.stderr.write(f"FAIL-CLOSED: corrupted gate file {gf}: {e}\n")
        sys.stderr.flush()
        os._exit(75)

def write_gate(data: dict, gate_file=None):
    gf = get_gate_file(gate_file)
    gf.parent.mkdir(parents=True, exist_ok=True)
    tmp = gf.with_suffix(gf.suffix + ".part")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, gf)

def check_gate_before_request(gate_file=None):
    data = read_gate(gate_file)
    if data.get("paused") or data.get("status") == "PAUSED_RATE_GATE" or int(data.get("consecutive_429_403", 0)) >= 6:
        sys.stderr.write(f"PAUSED_RATE_GATE active (consecutive={data.get('consecutive_429_403')}). Stopping before request.\n")
        sys.stderr.flush()
        os._exit(75)

def record_http_response(status_code: int, endpoint_alias: str, gate_file=None):
    data = read_gate(gate_file)
    now_ts = _utc_now()
    clean_alias = str(endpoint_alias) if endpoint_alias else "unknown"
    if status_code in (429, 403):
        cnt = int(data.get("consecutive_429_403", 0)) + 1
        data["consecutive_429_403"] = cnt
        data["last_endpoint_alias"] = clean_alias
        data["endpoint_alias"] = clean_alias
        data["last_status_code"] = int(status_code)
        data["last_update_utc"] = now_ts
        data["time"] = now_ts
        if cnt >= 6:
            data["status"] = "PAUSED_RATE_GATE"
            data["paused"] = True
            data["pause_utc"] = now_ts
            data["pause_reason"] = f"consecutive HTTP 429/403 reached {cnt} on endpoint {clean_alias}"
            write_gate(data, gate_file)
            sys.stderr.write(f"PAUSED_RATE_GATE triggered (consecutive={cnt}, status={status_code}, ep={clean_alias}). Exiting 75.\n")
            sys.stderr.flush()
            os._exit(75)
        else:
            data["status"] = "RUNNING"
            data["paused"] = False
            write_gate(data, gate_file)
    else:
        # non-429/403 response (200 or other HTTP response) -> reset counter to 0!
        data["consecutive_429_403"] = 0
        data["status"] = "OK"
        data["paused"] = False
        data["last_endpoint_alias"] = clean_alias
        data["endpoint_alias"] = clean_alias
        data["last_status_code"] = int(status_code)
        data["last_update_utc"] = now_ts
        data["time"] = now_ts
        write_gate(data, gate_file)

def record_transport_failure():
    # Transport failure does NOT reset counter.
    pass
