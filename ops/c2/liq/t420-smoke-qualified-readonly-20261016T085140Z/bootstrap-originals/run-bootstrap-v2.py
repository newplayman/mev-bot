"""Run the accepted read-only collector unchanged, then its offline assembler."""
from pathlib import Path
import json
import subprocess
import sys
import time
import urllib.request

root = Path('/data2/liq-t420-smoke-bootstrap-20261016T085140Z')
url = 'http://127.0.0.1:8547'

def health():
    values = {}
    for i, (method, params) in enumerate([
        ('eth_chainId', []), ('eth_syncing', []),
        ('eth_getBlockByNumber', ['latest', False]),
    ]):
        body = json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}).encode()
        request = urllib.request.Request(url, data=body, headers={
            'Content-Type': 'application/json', 'User-Agent': 'c2-liq-bootstrap-readonly/1.0',
        })
        with urllib.request.urlopen(request, timeout=10) as response:
            values[method] = json.load(response)['result']
        time.sleep(.5)
    age = time.time() - int(values['eth_getBlockByNumber']['timestamp'], 16)
    return values, age

values, age = health()
with (root/'health-before-v2.json').open('x') as stream:
    json.dump({'values': values, 'age_seconds': age, 'endpoint': url,
               'transport': 'AMD direct loopback; original collector label mentions historical tunnel'}, stream)
if int(values['eth_chainId'], 16) != 4663 or values['eth_syncing'] is not False or age > 30:
    raise SystemExit('HEALTH_NOT_READY_NO_COLLECTION')
for label, extra in [('collect', ['--day', '2026-10-16']), ('syncing', ['--with-syncing']), ('assemble', [])]:
    phase = 'assemble' if label == 'assemble' else 'collect'
    command = [sys.executable, str(root/'collect_bootstrap_inputs.py'), phase,
               '--out', str(root/'capture'), '--url', url, '--frozen', str(root/'package'), *extra]
    with (root/(label+'.stdout')).open('xb') as stdout, (root/(label+'.stderr')).open('xb') as stderr:
        result = subprocess.run(command, stdout=stdout, stderr=stderr)
    with (root/(label+'.exit')).open('x') as stream:
        print(result.returncode, file=stream)
    if result.returncode:
        raise SystemExit(result.returncode)
values, age = health()
with (root/'health-after-v2.json').open('x') as stream:
    json.dump({'values': values, 'age_seconds': age}, stream)
print('BOOTSTRAP_PHASES_COMPLETE', flush=True)
