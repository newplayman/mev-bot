"""Run the frozen real CLI once in readonly mode; trace paths, never file contents."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

base = Path('/home/ubuntu/ohio_research/rh-smoke-t273-20261016T000000Z')
package = base/'package'
verification = base/'verification'
argv = ['/home/ubuntu/probe_venv/bin/python3', str(package/'early_smoke_entry.py'),
        '--mode', 'readonly', '--out', str(verification/'readonly-out-001'),
        '--gas-plan', str(base/'inputs/gas-plan.json'),
        '--asset-plan', str(base/'inputs/asset-plan.json'),
        '--deployment-evidence', str(base/'inputs/deployment-evidence.json'),
        '--cross-sender-ledger', str(base/'inputs/cross-sender-ledger.json'),
        '--qualification', str(base/'inputs/qualification-manifest.json'),
        '--authorization', str(package/'RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md'),
        '--key-file', '/home/ubuntu/rh/secrets/probe_key', '--enable-live',
        '--ledger', str(verification/'readonly-ledger.jsonl'),
        '--lock', str(verification/'readonly-wallet.lock')]
live = list(argv)
for flag, value in {
    '--mode': 'live', '--out': str(base/'execution/live-out-001'),
    '--ledger': '/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl',
    '--lock': '/home/ubuntu/ohio_research/probe-wallet.lock',
}.items():
    live[live.index(flag)+1] = value
diff = [{'flag': argv[i-1], 'readonly': a, 'live': b}
        for i, (a, b) in enumerate(zip(argv, live)) if a != b]
assert {item['flag'] for item in diff} == {'--mode', '--out', '--ledger', '--lock'}
files = ['gas-plan.json', 'asset-plan.json', 'deployment-evidence.json',
         'cross-sender-ledger.json', 'qualification-manifest.json']
manifest = {
    'cwd': str(package), 'readonly_argv': argv, 'future_live_argv_not_executed': live,
    'exactly_four_differences': diff,
    'five_input_sha256': {name: hashlib.sha256((base/'inputs'/name).read_bytes()).hexdigest()
                          for name in files},
    'key_contents_read_by_wrapper': False, 'live_executed': False,
}
with (verification/'EXACT-COMMANDS.json').open('x') as stream:
    json.dump(manifest, stream, indent=2)
env = {key: value for key, value in os.environ.items()
       if not key.startswith(('GIT_', 'RH_', 'PRIVATE_KEY', 'AWS_'))}
env['PYTHONDONTWRITEBYTECODE'] = '1'
trace = verification/'readonly-open-network.strace'
started = time.time_ns()
with (verification/'readonly.stdout').open('xb') as stdout, (verification/'readonly.stderr').open('xb') as stderr:
    result = subprocess.run(['strace', '-f', '-qq', '-e', 'trace=network,openat',
                             '-o', str(trace), *argv], cwd=package, env=env,
                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, timeout=120)
with (verification/'readonly.exit').open('x') as stream:
    print(result.returncode, file=stream)
raw = trace.read_text()
key_open_lines = [line for line in raw.splitlines()
                  if 'openat(' in line and '/home/ubuntu/rh/secrets/probe_key' in line]
connects = [line for line in raw.splitlines() if 'connect(' in line]
summary = {'returncode': result.returncode, 'started_ns': started, 'ended_ns': time.time_ns(),
           'key_open_count': len(key_open_lines), 'connect_lines': connects,
           'raw_trace_sha256': hashlib.sha256(trace.read_bytes()).hexdigest(),
           'live_executed': False}
with (verification/'READONLY-TRACE-SUMMARY.json').open('x') as stream:
    json.dump(summary, stream, indent=2)
print(json.dumps(summary), flush=True)
