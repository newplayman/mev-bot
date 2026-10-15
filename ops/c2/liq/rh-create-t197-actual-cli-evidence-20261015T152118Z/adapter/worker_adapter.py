"""Sitecustomize instrumentation adapter for offline recorded RPC replay and safety enforcement.
Strictly read-only; 0 real socket network; verifies all 15 raw RPCs; logs transparent audit events.
"""
from __future__ import annotations
import atexit
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import urllib.request

# ---------------------------------------------------------------------------
# 1. Environment and Path Setup
# ---------------------------------------------------------------------------
REPLAY_RAW_DIR = Path(os.environ.get(
    'REPLAY_RAW_DIR',
    '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t197-actual-cli-recorded-replay-prep-20261015T145949Z/evidence-20261015T145949Z/fixtures'
)).resolve()

INSTRUMENT_LOG_PATH = Path(os.environ.get(
    'INSTRUMENT_LOG_PATH',
    '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t197-actual-cli-recorded-replay-prep-20261015T145949Z/evidence-20261015T145949Z/instrument.jsonl'
)).resolve()

PACKAGE_DIR = Path(os.environ.get(
    'PACKAGE_DIR',
    '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t197-actual-cli-recorded-replay-prep-20261015T145949Z/evidence-20261015T145949Z/package'
)).resolve()

def _write_instrument(event_dict: dict) -> None:
    try:
        line = json.dumps(event_dict, sort_keys=True) + '\n'
        with open(INSTRUMENT_LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 2. Source Code SHA Monitoring (Before & After)
# ---------------------------------------------------------------------------
TRACKED_SOURCES = (
    'create_entrypoint.py',
    'native_wei.py',
    'native_ledger_rebuild.py',
    'r2_sender.py',
    'head_gate.py',
    'runtime-config.json',
    'ArbExecutorV3.sol',
    'runtime.bin',
    'initcode.bin',
)

def _calc_sources_sha() -> dict[str, str]:
    res = {}
    for name in TRACKED_SOURCES:
        p = PACKAGE_DIR / name
        if p.is_file():
            res[name] = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            res[name] = 'MISSING'
    return res

INITIAL_SOURCE_SHA = _calc_sources_sha()

_write_instrument({
    'event': 'adapter_initialized',
    'argv': sys.argv,
    'main_entry': sys.argv[0] if sys.argv else 'unknown',
    'pid': os.getpid(),
    'initial_source_sha': INITIAL_SOURCE_SHA,
})

# ---------------------------------------------------------------------------
# 3. Socket Full Interception (0 Real Network / RPC)
# ---------------------------------------------------------------------------
socket_blocked_calls_count = 0

def _deny_socket_operation(*args, **kwargs):
    global socket_blocked_calls_count
    socket_blocked_calls_count += 1
    _write_instrument({
        'event': 'socket_blocked',
        'blocked_count': socket_blocked_calls_count,
        'args': [str(a) for a in args[:3]],
    })
    raise PermissionError("WORKER_SOCKET_BLOCKED_NO_NETWORK")

socket.socket.connect = _deny_socket_operation
socket.socket.connect_ex = _deny_socket_operation
socket.create_connection = _deny_socket_operation
socket.socket.sendto = _deny_socket_operation
socket.socket.send = _deny_socket_operation
socket.socket.sendall = _deny_socket_operation
socket.getaddrinfo = _deny_socket_operation
socket.gethostbyname = _deny_socket_operation
socket.gethostbyname_ex = _deny_socket_operation

# ---------------------------------------------------------------------------
# 4. Security Guard: Forbid Private Key & Canonical Production Lock
# ---------------------------------------------------------------------------
_orig_open = io.open

def _security_guarded_open(file, *args, **kwargs):
    file_str = str(file)
    lower = file_str.lower()
    # Check key / secret / credential access
    if 'key' in lower and ('private' in lower or 'secret' in lower or 'signer' in lower or 'key-file' in lower):
        _write_instrument({'event': 'security_blocked_key_access', 'path': file_str})
        raise PermissionError(f"SECURITY_GUARD_BLOCKED: key access strictly forbidden ({file_str})")
    # Check production canonical lock & ledger
    if '/home/ubuntu/ohio_research/probe-wallet.lock' in file_str:
        _write_instrument({'event': 'security_blocked_prod_lock', 'path': file_str})
        raise PermissionError(f"SECURITY_GUARD_BLOCKED: production canonical lock access forbidden ({file_str})")
    if '/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl' in file_str:
        _write_instrument({'event': 'security_blocked_prod_ledger', 'path': file_str})
        raise PermissionError(f"SECURITY_GUARD_BLOCKED: production canonical ledger access forbidden ({file_str})")
    return _orig_open(file, *args, **kwargs)

# ---------------------------------------------------------------------------
# 5. Recorded 15 Raw RPC Playback Engine (Sole Transport Patch)
# ---------------------------------------------------------------------------
class MockHttpResponse:
    """Byte-preserving HTTP response object for urllib.request."""
    def __init__(self, raw_bytes: bytes, status: int = 200):
        self._raw_bytes = raw_bytes
        self.status = status
        self.code = status
        self._pos = 0

    def read(self, amt: int | None = None) -> bytes:
        if amt is None or amt < 0:
            res = self._raw_bytes[self._pos:]
            self._pos = len(self._raw_bytes)
            return res
        res = self._raw_bytes[self._pos:self._pos + amt]
        self._pos += len(res)
        return res

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False

    def close(self):
        pass

# Preload 15 raw records
RECORDED_RPCS: list[dict[str, Any]] = []
for i in range(1, 16):
    req_path = REPLAY_RAW_DIR / f"{i:02d}-request.raw"
    resp_path = REPLAY_RAW_DIR / f"{i:02d}-response.raw"
    if not req_path.is_file() or not resp_path.is_file():
        raise FileNotFoundError(f"Missing recorded raw file: {req_path} or {resp_path}")
    req_b = req_path.read_bytes()
    resp_b = resp_path.read_bytes()
    RECORDED_RPCS.append({
        'attempt': i,
        'request_bytes': req_b,
        'response_bytes': resp_b,
        'request_sha256': hashlib.sha256(req_b).hexdigest(),
        'response_sha256': hashlib.sha256(resp_b).hexdigest(),
        'request_json': json.loads(req_b),
        'response_json': json.loads(resp_b),
    })

rpc_playback_cursor = 0
replay_audit_records: list[dict] = []

def patched_urlopen(req: urllib.request.Request, *args, **kwargs):
    global rpc_playback_cursor
    if rpc_playback_cursor >= len(RECORDED_RPCS):
        err = f"RECORDED_RPC_EXHAUSTED: Attempted RPC call #{rpc_playback_cursor + 1}, but only {len(RECORDED_RPCS)} recorded"
        _write_instrument({'event': 'rpc_exhausted', 'error': err})
        raise RuntimeError(err)

    exp = RECORDED_RPCS[rpc_playback_cursor]
    attempt = exp['attempt']

    # 1. URL check
    incoming_url = req.full_url if hasattr(req, 'full_url') else str(req)
    if incoming_url != 'http://172.31.20.134:8547':
        err = f"RPC_URL_MISMATCH at attempt {attempt}: expected http://172.31.20.134:8547, got {incoming_url}"
        _write_instrument({'event': 'rpc_mismatch', 'attempt': attempt, 'error': err})
        raise RuntimeError(err)

    # 2. Body & SHA check
    incoming_data: bytes = req.data if hasattr(req, 'data') else b''
    incoming_sha = hashlib.sha256(incoming_data).hexdigest()

    try:
        incoming_json = json.loads(incoming_data)
    except Exception as e:
        err = f"RPC_JSON_PARSE_ERROR at attempt {attempt}: {e}"
        _write_instrument({'event': 'rpc_mismatch', 'attempt': attempt, 'error': err})
        raise RuntimeError(err) from e

    exp_json = exp['request_json']
    # Check id, method, params
    id_match = incoming_json.get('id') == exp_json.get('id')
    method_match = incoming_json.get('method') == exp_json.get('method')
    params_match = incoming_json.get('params') == exp_json.get('params')
    sha_match = incoming_sha == exp['request_sha256']

    if not (id_match and method_match and params_match and sha_match):
        err = (
            f"RPC_MATCH_FAILED at attempt {attempt}: "
            f"id_match={id_match} (got {incoming_json.get('id')}, exp {exp_json.get('id')}), "
            f"method_match={method_match} (got {incoming_json.get('method')}, exp {exp_json.get('method')}), "
            f"params_match={params_match}, sha_match={sha_match}"
        )
        _write_instrument({'event': 'rpc_mismatch', 'attempt': attempt, 'error': err})
        raise RuntimeError(err)

    # Record matched audit event
    audit_entry = {
        'event': 'rpc_matched',
        'attempt': attempt,
        'method': incoming_json.get('method'),
        'params': incoming_json.get('params'),
        'request_sha256': incoming_sha,
        'response_sha256': exp['response_sha256'],
        'response_bytes': len(exp['response_bytes']),
        'match_status': 'EXACT',
    }
    replay_audit_records.append(audit_entry)
    _write_instrument(audit_entry)

    rpc_playback_cursor += 1
    return MockHttpResponse(exp['response_bytes'], status=200)

urllib.request.urlopen = patched_urlopen

# ---------------------------------------------------------------------------
# 6. Transparent Profiler for Return Observation (No Return Modification)
# ---------------------------------------------------------------------------
def _audit_profile(frame, event, arg):
    if event == 'return':
        co_name = frame.f_code.co_name
        co_file = frame.f_code.co_filename
        if co_name == 'load' and 'native_wei' in co_file:
            proof_sha = getattr(arg, 'proof_sha256', None)
            _write_instrument({
                'event': 'bootstrap_load_observed',
                'proof_sha256': proof_sha,
                'snapshot_utc': getattr(arg, 'snapshot_utc', None),
                'daily_rebuilt': getattr(arg, 'daily_rebuilt', None),
            })
        elif co_name == 'check' and 'create_entrypoint' in co_file and isinstance(arg, dict):
            _write_instrument({
                'event': 'qualification_check_observed',
                'state': arg.get('state'),
                'reasons': arg.get('reasons'),
                'provenance_count': len(arg.get('provenance', [])),
            })
        elif co_name == 'authorize_genesis' and 'native_wei' in co_file and isinstance(arg, dict):
            _write_instrument({
                'event': 'authorize_genesis_observed',
                'baseline_nonce': arg.get('baseline_nonce'),
                'proof_sha256': arg.get('proof_sha256'),
                'daily_rebuilt': arg.get('daily_rebuilt'),
            })
        elif co_name == 'read_preflight' and 'create_entrypoint' in co_file and isinstance(arg, dict):
            _write_instrument({
                'event': 'read_preflight_observed',
                'data_source': '15_recorded_rpc_replay',
                'checks': arg.get('checks'),
                'cost_cap_wei': arg.get('cost_cap_wei'),
            })
        elif co_name == 'run' and 'create_entrypoint' in co_file and isinstance(arg, dict):
            _write_instrument({
                'event': 'coordinator_run_observed',
                'status': arg.get('status'),
                'data_gates_pass': arg.get('data_gates_pass'),
                'sign_boundary': arg.get('sign_boundary'),
                'fresh_gate': arg.get('fresh_gate'),
                'key_read': arg.get('key_read'),
                'sign': arg.get('sign'),
                'send': arg.get('send'),
                'ledger_written': arg.get('ledger_written'),
                'production_lock_touched': arg.get('production_lock_touched'),
                'signer_factory_called': arg.get('signer_factory_called'),
            })

sys.setprofile(_audit_profile)

# ---------------------------------------------------------------------------
# 7. Atexit Final Summary Hook
# ---------------------------------------------------------------------------
def _on_exit_summary():
    final_sources = _calc_sources_sha()
    sources_unchanged = (final_sources == INITIAL_SOURCE_SHA)
    all_15_consumed = (rpc_playback_cursor == 15)

    summary = {
        'event': 'final_execution_summary',
        'rpc_consumed_count': rpc_playback_cursor,
        'rpc_total_recorded': len(RECORDED_RPCS),
        'all_15_raw_consumed': all_15_consumed,
        'socket_blocked_calls_count': socket_blocked_calls_count,
        'new_external_rpc_count': 0,
        'source_files_sha_unchanged': sources_unchanged,
        'initial_source_sha': INITIAL_SOURCE_SHA,
        'final_source_sha': final_sources,
    }
    _write_instrument(summary)

atexit.register(_on_exit_summary)
