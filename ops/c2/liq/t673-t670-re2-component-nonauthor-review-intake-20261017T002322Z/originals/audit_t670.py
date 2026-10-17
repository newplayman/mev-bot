import os, sys, json, hashlib, difflib, subprocess, shutil, socket, importlib.util, http.client
from pathlib import Path

BASE = Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq')
AUTHOR = BASE / 't669-re2-hex-minimal-offline-luna-high-20261017T001243Z'
REVIEW = BASE / 't670-t669-re2-hex-nonauthor-sol-high-20261017T001321Z'
SRC, OUT, TMP = AUTHOR / 'evidence', REVIEW / 'evidence', REVIEW / 'tmp'
WORK = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
OLD = BASE / 't653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence'
HIST = WORK / 'ops/c2/liq/t668-corrected-approved-parent-create-and-five-once-20261017T000609Z/originals'
def sha(data): return hashlib.sha256(data).hexdigest()
def rec(p):
    b = p.read_bytes()
    return {'path': str(p), 'bytes': len(b), 'sha256': sha(b)}
def write(name, obj): (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')
def canon(obj): return json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()
def load(p): return json.loads(p.read_bytes())
def freeze(): return [rec(p) for p in sorted(SRC.rglob('*')) if p.is_file()]
before = freeze()
write('source-freeze-before.json', before)
checks = {}
def check(name, value):
    checks[name] = bool(value)
    if not value: print('CHECK FAILED:', name)
dispatch, oldexit = load(REVIEW/'dispatch.json'), load(REVIEW/'old-execution.json')
author_dispatch, author_exit = load(AUTHOR/'dispatch.json'), load(AUTHOR/'execution.json')
check('controller_author_exited_before_review', oldexit == author_exit and oldexit['rc'] == 0 and oldexit['end_utc'] < dispatch['start_utc'])
check('distinct_author_reviewer_identity', dispatch['actual_pid'] != author_dispatch['actual_pid'] and dispatch['model'] == 'gpt-6.1-sol' and author_dispatch['model'] == 'gpt-6-luna')
tracer = (SRC/'token_storage_tracer.js').read_bytes()
baseline = (OLD/'token_storage_tracer.js').read_bytes()
oldline = b'if (!(new RegExp("^0x[0-9a-f]{" + (bytes * 2) + "}$")).test(h)) throw "invalid_hex";'
newline = b'if (h.length !== 2 + bytes * 2 || !/^0x[0-9a-f]*$/.test(h)) throw "invalid_hex";'
check('exact_one_line_minimal_tracer_patch', baseline.count(oldline) == 1 and baseline.replace(oldline,newline) == tracer)
check('reader_exact_required_sha', sha((SRC/'remaining5_reader.py').read_bytes()) == '1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee')
patch = ''.join(difflib.unified_diff(baseline.decode().splitlines(True), tracer.decode().splitlines(True), str(OLD/'token_storage_tracer.js'), str(SRC/'token_storage_tracer.js')))
(OUT/'independent-tracer.diff').write_text(patch)
fixture, historical = SRC/'fixtures/t668-5690-6313-debug_traceCall.json', HIST/'raw/responses/5690-6313-debug_traceCall.json'
check('failure_fixture_exact_historical_bytes', fixture.read_bytes() == historical.read_bytes())
failed = load(fixture)['result']
events = failed['events']
check('failure_160_re2_diagnostics_zero_frames', len(failed['frames']) == 0 and len(events) == 160 and all(e.get('kind') == 'diagnostic' and 'Invalid regular expression (re2)' in e.get('reason','') and '^0x[0-9a-f]{2440}$' in e['reason'] for e in events))
os.environ.pop('T653_FIXTURE_ROOT', None)
sys.dont_write_bytecode = True
def denied(*args, **kwargs): raise RuntimeError('T670_OFFLINE_SOCKET_DENIED')
socket.socket = socket.create_connection = socket.getaddrinfo = denied
spec = importlib.util.spec_from_file_location('t670_readonly_reader', SRC/'remaining5_reader.py')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
plan = reader.load_plan()
requests = []
for row in plan:
    filename = f"{row['id']}-{row['method']}.json"
    p = SRC/'derived-requests'/filename
    check('derived_body_matches_load_plan_'+str(row['id']), p.read_bytes() == row['body'])
    if row['id'] != 6313:
        check('other_body_byte_equal_'+str(row['id']), p.read_bytes() == (SRC/'requests'/filename).read_bytes() == (SRC/'actual-requests'/filename).read_bytes())
    requests.append(rec(p))
tracefile = SRC/'derived-requests/6313-debug_traceCall.json'
newraw, oldraw = tracefile.read_bytes(), (HIST/'raw/requests/5690-6313-debug_traceCall.json').read_bytes()
newreq, oldreq = json.loads(newraw), json.loads(oldraw)
oldtracer = oldreq['params'][2]['tracer']
check('old_actual_request_exact_historical_bytes', oldraw == (SRC/'actual-requests/6313-debug_traceCall.json').read_bytes())
check('historical_trace_only_embedded_tracer_bytes_change', oldraw.replace(json.dumps(oldtracer).encode(), json.dumps(tracer.decode()).encode()) == newraw)
check('historical_old_tracer_equals_baseline', oldtracer.encode() == baseline)
def txbytes(raw):
    start = raw.index(b'[{') + 1
    return raw[start:raw.index(b'},', start)+1]
txraw = txbytes(newraw)
check('exact_2569B_tx_original_and_historical', len(txraw) == 2569 and txraw == txbytes(oldraw) == txbytes((SRC/'inputs/original-request.json').read_bytes()))
tx, cfg = newreq['params'][0], newreq['params'][2]
data = bytes.fromhex(tx['data'][2:])
minprofit = int.from_bytes(data[4+4*32:4+5*32], 'big')
check('calldata_hash_and_minprofit', sha(data) == '670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9' and minprofit == 36598387595494)
check('owner_EXEC_value_timeout_no_overrides', tx['from'] == '0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a' and tx['to'] == '0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe' and tx['value'] == '0x0' and set(cfg) == {'tracer','timeout'} and cfg['timeout'] == '5s' and len(newreq['params']) == 3)
check('N_hash_anchor_unchanged', newreq['params'][1] == oldreq['params'][1] == {'blockHash': reader.N_HASH} and reader.N == 90211074)
approval = load(SRC/'APPROVAL-CONTRACT-UNAPPROVED.json')
contract = approval['contract']
check('UNAPPROVED_contract_exact_reader_and_canonical_sha', approval['approved'] is False and contract == reader.approval_contract(plan) and sha(canon(contract)) == approval['contract_sha256'])
check('old_INDEX_preserved_separate_new_contract_requests', sha((SRC/'REQUEST-INDEX.json').read_bytes()) == '0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2' and contract['requests'][3]['sha256'] == sha(newraw) and load(SRC/'REQUEST-INDEX.json')['requests'][3]['sha256'] != sha(newraw))
carry = reader.read_carry(HIST/'carry-after.jsonl')
check('actual_carry_63_rows_31_attempts', carry['rows'] == 63 and carry['diagnostic_attempts'] == 31 and carry['counters'] == {'logical':6313,'raw_seq':5690,'payload_bytes':3903488})
try:
    reader.require_frozen_start(HIST/'carry-after.jsonl')
    carry_rejection = 'UNEXPECTED_PASS'
except reader.Stop as exc: carry_rejection = str(exc)
check('actual31_carry_fails_original27_start', carry_rejection == 'fresh_frozen27_carry_sha_required_no_resume')
manifest = load(SRC/'MANIFEST-T669.json')
check('manifest_source_hashes_match', all(sha((SRC/n).read_bytes()) == h for n,h in manifest['source_sha256'].items()))
check('manifest_derived_request_hashes_match', all(sha((SRC/r['path']).read_bytes()) == r['sha256'] and (SRC/r['path']).stat().st_size == r['bytes'] for r in manifest['requests']))
check('manifest_contract_file_and_canonical_hash_match', rec(SRC/'APPROVAL-CONTRACT-UNAPPROVED.json')['sha256'] == manifest['contract_file_sha256'] and sha(canon(contract)) == manifest['contract_canonical_sha256'])
tests = {}
rawdir = OUT/'author-raw'; rawdir.mkdir(exist_ok=True)
for name, result in manifest['test_results'].items():
    for ext in ['stdout','stderr','rc']:
        p = AUTHOR/'tmp'/f'{name}.{ext}'
        (rawdir/p.name).write_bytes(p.read_bytes())
        if ext != 'rc': check('author_raw_hash_'+name+'_'+ext, rec(p)['sha256'] == result[ext+'_sha256'])
        else: check('author_raw_rc_'+name, p.read_text().strip() == result['rc'] == '0')
commands = []
for i,line in enumerate((AUTHOR/'component.log').read_text().splitlines(), 1):
    if line.startswith('/bin/zsh -lc ') and any(x in line for x in ['go run','t669-targeted-final2','t669-load-plan','t669-final-audit','t669-api-shim','t669-real61']): commands.append({'log_line':i,'raw_command':line})
write('author-commands.json', commands)
env = os.environ.copy()
env.update({'TMPDIR':str(TMP),'GOTOOLCHAIN':'local','GOPROXY':'off','GOSUMDB':'off','GOCACHE':str(TMP/'go-cache'),'GOMODCACHE':str(TMP/'go-modcache'),'GOPATH':str(TMP/'go-path'),'GOTELEMETRY':'off','GOENV':'off','PYTHONDONTWRITEBYTECODE':'1'})
env.pop('T653_FIXTURE_ROOT',None)
def run(name, argv, cwd):
    record = {'argv':argv,'cwd':str(cwd),'environment':{k:env[k] for k in ['TMPDIR','GOTOOLCHAIN','GOPROXY','GOSUMDB','GOCACHE','GOMODCACHE','GOPATH','GOTELEMETRY','GOENV','PYTHONDONTWRITEBYTECODE']},'T653_FIXTURE_ROOT':'UNSET'}
    p = subprocess.run(argv,cwd=cwd,env=env,capture_output=True,timeout=120)
    for ext,data in [('stdout',p.stdout),('stderr',p.stderr),('rc',str(p.returncode).encode()+b'\n')]: (OUT/(name+'.'+ext)).write_bytes(data)
    record['rc'] = p.returncode
    tests[name] = record
    check(name+'_rc_zero', p.returncode == 0)
run('rerun-go-re2', [shutil.which('go'),'run',str(SRC/'re2_hex_compat_check.go')], OUT)
run('rerun-targeted-hex', [sys.executable,'-B','-m','unittest','-v','test_remaining5.TestTracer.test_T669_real_re2_failure_fixture_and_hex_boundaries'], SRC)
write('rerun-commands.json', tests)
after = freeze(); write('source-freeze-after.json', after)
check('author_evidence_frozen_entire_review', before == after)
inputs = [Path(p['path']) for p in before] + list((AUTHOR/'tmp').glob('t669-*')) + list((AUTHOR/'tmp/t653-test-evidence').glob('*'))
inputs += [REVIEW/'dispatch.json',REVIEW/'old-execution.json',REVIEW/'serial-guard.py',AUTHOR/'dispatch.json',AUTHOR/'execution.json',AUTHOR/'component.log',OLD/'token_storage_tracer.js',OLD/'remaining5_reader.py',OLD/'test_remaining5.py',historical,HIST/'raw/requests/5690-6313-debug_traceCall.json',HIST/'carry-after.jsonl',WORK/dispatch['spec']]
write('originals-index.json', [rec(p) for p in sorted(set(inputs)) if p.is_file()])
write('audit-results.json', {'checks':checks,'all_checks_passed':all(checks.values()),'identity':dispatch,'author_dispatch':author_dispatch,'author_exit':author_exit,'requests':requests,'contract_canonical_sha256':sha(canon(contract)),'contract_canonical_bytes':len(canon(contract)),'tx_raw_sha256':sha(txraw),'calldata_sha256':sha(data),'calldata_bytes':len(data),'minProfit':minprofit,'carry':carry,'actual_carry_rejection':carry_rejection,'package_tracer_sha256':rec(SRC/'package/token_storage_tracer.js')['sha256'],'package_is_stale_and_excluded':(SRC/'package/token_storage_tracer.js').read_bytes()!=tracer})
print(json.dumps({'all_checks_passed':all(checks.values()),'check_count':len(checks),'tests':{k:v['rc'] for k,v in tests.items()},'source_freeze':before==after}))
