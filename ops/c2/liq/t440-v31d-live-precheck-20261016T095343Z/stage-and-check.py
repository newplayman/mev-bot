from pathlib import Path
import hashlib, io, json, shlex, subprocess, tarfile

root = Path(__file__).resolve().parent
meta = json.loads((root / 'META.json').read_text())
base = meta['base']
pkg = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/g2-live-aarch64-build-v31-universe-20261016T0355Z/deliver/g2-live-shadow-pkg-aarch64-v31d-20261016T0945Z')
prior = Path('ops/c2/liq/t389-v31c-live-precheck-20261016T070248Z')
tax = Path('ops/c2/liq/t429-tax-r2-component-intake-20261016T091800Z/independent-originals/observation_allowlist.json')
sha = lambda data: hashlib.sha256(data).hexdigest()
assert sha((pkg / 'SHA256SUMS').read_bytes()) == '12661501e82bc97a9b1940f395cca4fa053ebdf0edec3f74efb2d30f1ec1f263'
entries = {}
for line in (pkg / 'SHA256SUMS').read_text().splitlines():
    digest, rel = line.split(None, 1)
    rel = rel.strip()
    data = (pkg / rel).read_bytes()
    assert sha(data) == digest
    entries[rel] = data
entries['SHA256SUMS'] = (pkg / 'SHA256SUMS').read_bytes()
expected = {
    'universe.json': '8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e',
    'layouts.json': 'a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832',
    'observation_allowlist.json': 'c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff',
}
for name in ['universe.json', 'evidence.jsonl', 'layouts.json', 'observation_allowlist.json']:
    data = (tax if name == 'observation_allowlist.json' else prior / name).read_bytes()
    if name in expected:
        assert sha(data) == expected[name]
    expected[name] = sha(data)
    entries['config/' + name] = data
    (root / name).open('xb').write(data)
conf = {
    'G2_HOST_LEDGER_DIR': '/home/ubuntu/ohio_research/g2_live_shadow/host-ledger',
    'G2_MAX_RSS_MB': '1200', 'G2_NICE': '10', 'G2_ROLLUP_SECS': '3600',
    'G2_RELAY_URL': 'ws://172.31.20.134:9642', 'G2_RPC_URL': 'http://172.31.20.134:8547',
    'G2_NODESTATE': '1', 'G2_NODE_WS_URL': 'ws://172.31.20.134:8548',
    'G2_NODESTATE_READ_MODE': 'receipts', 'G2_FULLEXEC': '0', 'G2_REQUIRE_ELIGIBLE': '0',
    'G2_UNIVERSE_FILE': base + '/config/universe.json', 'G2_UNIVERSE_SHA256': expected['universe.json'],
    'G2_UNIVERSE_EVIDENCE_FILE': base + '/config/evidence.jsonl', 'G2_UNIVERSE_EVIDENCE_SHA256': expected['evidence.jsonl'],
    'G2_UNIVERSE_LAYOUT_FILE': base + '/config/layouts.json', 'G2_UNIVERSE_LAYOUT_SHA256': expected['layouts.json'],
    'G2_UNIVERSE_TOKEN_TAX_FILE': base + '/config/observation_allowlist.json', 'G2_UNIVERSE_TOKEN_TAX_SHA256': expected['observation_allowlist.json'],
}
conf_bytes = (''.join(k + '=' + v + '\n' for k, v in conf.items())).encode()
entries['config/live-shadow.conf'] = conf_bytes
(root / 'active-conf.txt').open('xb').write(conf_bytes)
(root / 'EXPECTED-INPUTS.json').open('x').write(json.dumps(expected, indent=2) + '\n')
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode='w') as tar:
    for rel, data in entries.items():
        info = tarfile.TarInfo(rel)
        info.size = len(data)
        info.mode = 0o700 if rel.startswith('bin/') else 0o600
        tar.addfile(info, io.BytesIO(data))
ssh = ['ssh', '-i', str(Path('~/.ssh/aws-rh.pem').expanduser()), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'ubuntu@18.188.1.151']
remote = '''from pathlib import Path
import sys,tarfile,os
b=Path(BASE)
b.mkdir(mode=0o700)
for d in ['bin','config','runs','logs','preflight']: (b/d).mkdir(mode=0o700)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as t:
 for m in t:
  assert m.isfile() and not m.name.startswith('/') and '..' not in Path(m.name).parts
  p=b/m.name
  with p.open('xb') as f: f.write(t.extractfile(m).read())
  p.chmod(m.mode)
print('STAGED_NEW_DIRECTORY_ONLY',b)
'''.replace('BASE', repr(base))
p = subprocess.run(ssh + ['python3 -c ' + shlex.quote(remote)], input=buf.getvalue(), capture_output=True, timeout=60)
for name, data in [('stage.stdout', p.stdout), ('stage.stderr', p.stderr), ('stage.exit', str(p.returncode).encode())]:
    (root / name).open('xb').write(data)
assert p.returncode == 0, p.stderr.decode()
code = (prior / 'live-preflight-v31c.py').read_text().replace(str('/home/ubuntu/ohio_research/g31c-20261016T070248Z'), base).replace('20261016T070248Z', meta['stamp'])
code = code.replace("out['layout_check']='PENDING_T388_INDEPENDENT_OHIO'", "out['layout_check']='REUSE_T392_OHIO_15_OF_15; three input SHAs unchanged as authorized by T1I 09:48Z'")
code = code.replace("(b/'preflight/precheck.json').open('x')", "out['token_tax_sha256']=sha(b/'config/observation_allowlist.json');out['load1']=os.getloadavg()[0];out['available_memory_bytes']=int(next(x.split()[1] for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024;out['disk_free_bytes']=__import__('shutil').disk_usage(b).free;out['base_permanent_stop_flag']=(b/'PERMANENT_STOP.flag').exists();out['old_v31c_pid']=subprocess.run(['ps','-p','2370921','-o','pid=,stat=,comm=,pcpu=,rss=,etime='],capture_output=True,text=True).stdout;out['expected_input_hashes']=" + repr(expected) + ";out['all_input_hashes_match']=all(sha(b/'config'/n)==h for n,h in out['expected_input_hashes'].items());(b/'preflight/precheck.json').open('x')")
(root / 'live-preflight-v31d.py').open('x').write(code)
p = subprocess.run(ssh + ['python3 -'], input=code.encode(), capture_output=True, timeout=45)
for name, data in [('preflight.stdout', p.stdout), ('preflight.stderr', p.stderr), ('preflight.exit', str(p.returncode).encode())]:
    (root / name).open('xb').write(data)
assert p.returncode == 0, p.stderr.decode()
out = json.loads(p.stdout)
gates = {
    'package6': len(out['package_checks']) == 6 and all(x['match'] for x in out['package_checks']),
    'sums': out['sums_sha256'] == '12661501e82bc97a9b1940f395cca4fa053ebdf0edec3f74efb2d30f1ec1f263',
    'four_input_hashes': out['all_input_hashes_match'],
    'aarch64': out['arch']['stdout'].strip() == 'aarch64',
    'short_paths': out['base_bytes'] <= 59 and out['uds_bytes'] <= 107,
    'dirs0700': all(x == '0o700' for x in out['modes'].values()),
    'help': out['help_returncode'] == 0,
    'help_no_network_key': not out['network_connect_lines'] and not out['key_file_open_hits'],
    'connections0': not out['relay_connections']['stdout'].strip() and not out['newhead_connections']['stdout'].strip(),
    'shared_ledger_retained': out['shared_ledger_exists'] and out['shared_ledger_mode'] == '0o700' and not any(x['parse_errors'] or x['permanent_rows'] for x in out['shared_ledger_summary'].values()),
    'healthy_node': out['chain_id'] == '0x1237' and out['syncing'] is False and 0 <= out['head_age_seconds'] <= 30,
    'resources': out['load1'] < 1.8 and out['available_memory_bytes'] >= 2*1024**3 and out['disk_free_bytes'] >= 5*1024**3,
    'not_started': not out['run_directory_exists'] and not out['base_permanent_stop_flag'] and out['installed_only_not_started'],
}
(root / 'ROOT-GATES.json').open('x').write(json.dumps({'gates': gates, 'verdict': 'PASS_PRESTART_REQUEST_T1J' if all(gates.values()) else 'BLOCKED', 'started': False}, indent=2) + '\n')
command = ['tmux','new-session','-d','-s','c2liq-g31d-'+meta['stamp'],'env','G2_SHADOW_BASE='+base,'bash',base+'/bin/start-live-shadow.sh']
(root / 'PREPARED-START-COMMAND.json').open('x').write(json.dumps({'argv': command, 'shell': shlex.join(command), 'execute_now': False, 'approval_required': 'T1J', 'base': base, 'conf_sha256': sha(conf_bytes), 'package_sums_sha256': out['sums_sha256'], 'inputs': expected}, indent=2) + '\n')
print(json.dumps({'base': base, 'gates': gates, 'head_age_s': out['head_age_seconds'], 'health_rtt_ms': out['health_batch_rtt_ms'], 'load1': out['load1'], 'available_mib': out['available_memory_bytes']/1024**2}, indent=2))
