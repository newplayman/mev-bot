import sys, os, json, hashlib, tarfile, subprocess
from pathlib import Path
from datetime import datetime, timezone

sys.dont_write_bytecode = True
base = Path('/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z')
base.mkdir(mode=0o700, exist_ok=True)

with tarfile.open(fileobj=sys.stdin.buffer, mode='r|') as tf:
    for m in tf:
        rel = Path(m.name)
        if not m.isfile() or rel.is_absolute() or '..' in rel.parts:
            raise RuntimeError('UNSAFE_MEMBER: ' + str(rel))
        dest = base / rel
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with dest.open('wb') as f:
            f.write(tf.extractfile(m).read())
        dest.chmod(0o600)

for p in base.rglob('*'):
    if p.is_dir():
        p.chmod(0o700)

hashfile = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
inventory = json.loads((base / 'INPUT-FILES-SHA256.json').read_text())
for x in inventory['files']:
    p = base / x['path']
    assert hashfile(p) == x['sha256'] and p.stat().st_size == x['size_bytes'], f"Mismatch on {x['path']}"

subprocess.run(['git', 'init', '-q', str(base)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
index = json.loads((base / 'git-objects/INDEX-T492.json').read_text())
for oid, x in index.items():
    raw = (base / 'git-objects' / oid).read_bytes()
    r = subprocess.run(['git', '-C', str(base), 'hash-object', '-t', x['type'], '-w', '--stdin'],
                       input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    assert r.stdout.decode().strip() == oid, f"Git object OID mismatch on {oid}"

production = Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')
before = production.read_bytes()
prod_sha = hashlib.sha256(before).hexdigest()
assert prod_sha == '1094b19c3dc96e9707f36b4008859c69ad7abf5b835d79563466618cc58546a2', f"Unexpected prod sha: {prod_sha}"

lines = [json.loads(line) for line in before.decode('utf-8').strip().splitlines()]
assert len(lines) == 9, f"Expected 9 lines, got {len(lines)}"
last_event = lines[-1]
assert last_event.get('seq') == 8, f"Expected seq 8, got {last_event.get('seq')}"
assert last_event.get('event') == 'not_submitted', f"Expected not_submitted, got {last_event.get('event')}"
assert last_event.get('nonce_after') == 319, f"Expected nonce 319, got {last_event.get('nonce_after')}"

v = base / 'verification'
v.mkdir(mode=0o700, exist_ok=True)
readonly_ledger = v / 'readonly-ledger.jsonl'
with readonly_ledger.open('wb') as f:
    f.write(before)
readonly_ledger.chmod(0o600)

exec_dir = base / 'execution'
exec_dir.mkdir(mode=0o700, exist_ok=True)

events = []
def guard(e, args):
    if e in ('socket.connect', 'socket.bind', 'socket.getaddrinfo'):
        events.append(e)
        raise RuntimeError('NETWORK_BLOCKED')
    if e == 'open' and isinstance(args[0], str) and ('/secrets/' in args[0] or args[0].endswith('/probe_key')):
        events.append(args[0])
        raise RuntimeError('KEY_OPEN_BLOCKED')

sys.addaudithook(guard)
sys.path.insert(0, str(base / 'package'))
import early_smoke as es

binding = {k: json.loads((base / 'inputs/qualification-manifest.json').read_text())[k] for k in [
    'stage', 'smoke_entry_sha256', 'smoke_module_sha256', 'create_entry_sha256', 'create_native_sha256',
    'create_sender_sha256', 'runtime_config_sha256', 'runtime_sha256', 'source_sha256', 'initcode_sha256',
    'stage_manifest_sha256', 'smoke_config_sha256', 'calldata_template_sha256', 'cross_sender_rules_sha256',
    'gas_plan_sha256', 'asset_plan_sha256', 'deployment_evidence_sha256', 'candidate_manifest_sha256'
]}

trust = base / 'package/REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md'
es.SmokeBundle(base / 'package').verify()
q = es.SmokeQualification(base / 'inputs/qualification-manifest.json', binding, trusted_root_path=trust, trusted_root_sha256=hashfile(trust)).check()
assert q['state'] == 'ACCEPT', q

plan = json.loads((base / 'inputs/gas-plan.json').read_text())
gp = base / 'gas-review/GAS-BOUND-REVIEW.json'
gas_prov = es.ce.verify_review_provenance(gp, json.loads(gp.read_text()), {
    'art_git_commit': '4711117525ec946be0349f404ba22f9d17853efa',
    'art_review_path': 'ops/c2/liq/reviews/C2-SMOKE-GAS-T483-20261016T132735Z/GAS-BOUND-REVIEW.json'
}, author=es.AUTHOR)

proof = es.nw.BootstrapProof.load(base / 'package/bootstrap-evidence')
events_loaded, state = es.nw.NativeWeiLedger(readonly_ledger)._load()
assert state['next_nonce'] == 319, f"Expected next_nonce 319, got {state['next_nonce']}"
assert not state['unknown'], f"Expected unknown False, got {state['unknown']}"
assert state['envelope_spent_wei'] == 70145101650000, f"Expected envelope_spent_wei 70145101650000, got {state['envelope_spent_wei']}"

preview = es.nw.NativeWeiLedger(readonly_ledger).evaluate(
    today='2026-10-16',
    observed_latest=319,
    observed_pending=319,
    stage='smoke',
    new_cost=30000000000000,
    balance=1798090000727195,
    daily_proof=proof
)

assert production.read_bytes() == before, "Production ledger was modified!"
assert not events, f"Network/Key events recorded: {events}"

argv = json.loads((base / 'EXACT-COMMANDS.json').read_text())
out_target = Path(argv['readonly_argv'][argv['readonly_argv'].index('--out') + 1])
assert not out_target.exists(), f"Readonly output {out_target} already exists!"

live_out_target = Path(argv['future_live_argv_not_executed'][argv['future_live_argv_not_executed'].index('--out') + 1])
assert not live_out_target.exists(), f"Future live output {live_out_target} already exists!"

result = {
    'status': 'READY_FOR_T1J_READONLY_ARGV_REVIEW',
    'base': str(base),
    'utc': datetime.now(timezone.utc).isoformat(),
    'inventory_files': len(inventory['files']),
    'git_objects': len(index),
    'qualification': q,
    'gas_review_provenance': gas_prov,
    'gas_plan_sha256': hashfile(base / 'inputs/gas-plan.json'),
    'daily_bootstrap': {
        'utc_day': proof.utc_day,
        'proof_sha256': proof.proof_sha256,
        'baseline_nonce': proof.baseline_nonce,
        'covered_through_nonce': proof.covered_through_nonce,
        'envelope_spent_wei': proof.envelope_spent_wei,
        'proof_file_sha256': hashfile(base / 'package/bootstrap-evidence/daily-bootstrap-proof.json')
    },
    'ledger_sha256': prod_sha,
    'ledger_lines': len(lines),
    'seq8_event_sha256': last_event.get('event_sha256'),
    'seq8_evidence_path': last_event.get('artifacts', {}).get('readonly_reconcile', {}).get('path'),
    'ledger_state': state,
    'preview_at_max_smoke_cap': preview,
    'production_ledger_unchanged': True,
    'network_events': events,
    'production_lock': False,
    'key_read': False,
    'sign': False,
    'send': False,
    'cli_executed': False,
    'readonly_output_not_created': True,
    'future_live_output_not_created': True,
    'exact_commands_sha256': hashfile(base / 'EXACT-COMMANDS.json')
}

with (base / 'INPUT-STATIC-CHECK.json').open('w') as f:
    json.dump(result, f, indent=2)

print(json.dumps(result, sort_keys=True))
