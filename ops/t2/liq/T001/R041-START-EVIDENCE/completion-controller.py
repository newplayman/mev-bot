"""Bounded read-only closeout; never retries or restarts the live runner."""
from pathlib import Path
import subprocess, json, shlex, hashlib, tarfile, time, datetime, py_compile

P = Path('/Volumes/My Passport/Local-Migrations/codex-t2/r041-live')
WORK = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
REMOTE = json.loads((P/'run-location.json').read_text())['remote_dir']
KEY = str(Path.home()/'.ssh/aws-rh.pem')
OPTIONS = ['-i',KEY,'-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3']
SSH = ['ssh',*OPTIONS,'ubuntu@3.18.104.246']
VENV = '/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python'
NOTIFY = '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'

def call(command, timeout=35, check=True):
    r = subprocess.run(SSH+['cd '+shlex.quote(REMOTE)+' && '+command],capture_output=True,text=True,timeout=timeout)
    if check: r.check_returncode()
    return r

def readonly_retry(command, timeout=35):
    for attempt in range(3):
        try: return call(command,timeout)
        except (subprocess.SubprocessError,OSError):
            if attempt==2: raise
            time.sleep(2)

def notify(message):
    subprocess.run([NOTIFY,message+' 本条根自动收尾状态。'],check=True,timeout=30)

def archive():
    code = """import tarfile,hashlib
from pathlib import Path
files=['live-start.json','live-exit.json','live.stdout','live.stderr','journal-r041-live.jsonl','results-r041.json','r028-live-config.json','deployment-manifest.json','preflight-proof.json','feed-before.json','account-before.json','account-after.json','budget-ledger.json','budget-carry-settlements.jsonl','prior-canonical-budget-closure.json','sidecar.log','sidecar-runtime.json','registry.json','comparison-r038.json','finish_report.py','r038-baseline-metrics.json','budget-source-manifest.json','target-pool-evidence.json','eth-usd-coinbase.json','reconciliation.json','canonical-receipts.json','canonical-evidence.json','r041-summary.json','posthoc-input.json','posthoc-attribution.json','posthoc-raw-evidence.json','report-body.txt','attribute-r041.py','attribute.stdout','attribute.stderr']
files.extend(f.name for f in Path('.').glob('posthoc*.json') if f.name not in files)
with tarfile.open('completion-evidence.tar','w') as t:
 for name in files:
  f=Path(name)
  if f.is_file():t.add(f,arcname=name)
print(hashlib.sha256(Path('completion-evidence.tar').read_bytes()).hexdigest())
"""
    r=readonly_retry('python3 -c '+shlex.quote(code),60)
    subprocess.run(['scp',*OPTIONS,'ubuntu@3.18.104.246:'+REMOTE+'/completion-evidence.tar',str(P/'completion-evidence.tar')],check=True,timeout=120)
    assert hashlib.sha256((P/'completion-evidence.tar').read_bytes()).hexdigest()==r.stdout.strip()
    out=WORK/'ops/t2/liq/T001/R041-LIVE-EVIDENCE';out.mkdir(exist_ok=True)
    with tarfile.open(P/'completion-evidence.tar') as t:
        for m in t.getmembers():
            assert Path(m.name).name==m.name and m.isfile()
            (out/m.name).write_bytes(t.extractfile(m).read())
    hashes={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in out.iterdir() if f.name!='artifact-sha256.json'}
    (out/'artifact-sha256.json').write_text(json.dumps(hashes,indent=2)+'\n')
    return out

try:
    (P/'controller-start.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'bound_seconds':2000,'remote':REMOTE})+'\n')
    deadline=time.monotonic()+2000
    exited=False
    while time.monotonic()<deadline:
        try:
            r=readonly_retry("python3 -c \"from pathlib import Path; p=Path('live-exit.json'); print(p.read_text() if p.exists() else 'RUNNING')\"")
            if r.stdout.strip()!='RUNNING':
                exitdoc=json.loads(r.stdout);(P/'live-exit.json').write_text(r.stdout);exited=True
                if exitdoc.get('stop_reason')=='UNKNOWN_IMMEDIATE_STOP':
                    notify('[STATUS] R041 检测到资金 UNKNOWN 已立即停止；不重试、不释放 nonce。正在只读对账，journal 保留于 '+REMOTE+'。')
                break
        except (subprocess.SubprocessError,OSError) as e:
            (P/'last-readonly-transport-error.json').write_text(json.dumps({'class':type(e).__name__,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat()})+'\n')
        time.sleep(20)
    assert exited,'bounded live-exit proof unavailable; no live restart'
    helper_deadline=time.monotonic()+900
    while not (P/'helper-ready.json').exists() and time.monotonic()<helper_deadline:time.sleep(5)
    ready=json.loads((P/'helper-ready.json').read_text())
    helper=P/'attribute-r041.py'
    assert ready['status']=='PASS' and hashlib.sha256(helper.read_bytes()).hexdigest()==ready['helper_sha256']
    py_compile.compile(str(helper),cfile=str(P/'attribute-r041.pyc'),doraise=True)
    subprocess.run(['scp',*OPTIONS,str(P/'finish_report.py'),str(P/'r038-baseline-metrics.json'),'ubuntu@3.18.104.246:'+REMOTE+'/'],check=True,timeout=60)
    subprocess.run(['scp',*OPTIONS,str(helper),'ubuntu@3.18.104.246:'+REMOTE+'/attribute-r041.py'],check=True,timeout=60)
    # This helper queries canonical chain data only. Execution is bounded and never retried.
    command='PYTHONDONTWRITEBYTECODE=1 timeout 600 '+shlex.quote(VENV)+' attribute-r041.py > attribute.stdout 2> attribute.stderr'
    r=call(command,650,check=False)
    (P/'attribute-command-exit.json').write_text(json.dumps({'exit_code':r.returncode})+'\n')
    out=archive()
    report=WORK/'ops/t2/liq/REPORT-R041-LIVE.md'
    if (out/'report-body.txt').exists():
        lines=(out/'report-body.txt').read_text().splitlines()
        assert 1<=len(lines)<=25 and lines[0].startswith(('[DONE]','[BLOCKED]'))
        report.write_text('\n'.join(lines)+'\n')
    else:
        report.write_text('[BLOCKED] R041 运行已结束；只读收尾脚本未生成完整报告，需根验收。\n证据 T001/R041-LIVE-EVIDENCE/；未重启交易、未释放 nonce。\n')
    summary=report.read_text().splitlines()[0]
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    with (WORK/'ops/STATUS_BOARD_LIQ_CN.md').open('a') as f:f.write(f'\n| {now} | liq | {summary} | REPORT-R041-LIVE.md |\n')
    subprocess.run(['git','add','--',str(report.relative_to(WORK)),str(out.relative_to(WORK))],cwd=WORK,check=True)
    subprocess.run(['git','commit','--only','-m','Record R041 live reconciliation and attribution','--',str(report.relative_to(WORK)),str(out.relative_to(WORK))],cwd=WORK,check=True)
    notify('[STATUS] '+summary+'；REPORT-R041-LIVE.md（'+str(len(report.read_text().splitlines()))+'行）及 T001/R041-LIVE-EVIDENCE 已归档，请一级验收。')
    (P/'completion-notified.json').write_text(json.dumps({'utc':now,'report':str(report),'summary':summary})+'\n')
except Exception as e:
    error={'error_class':type(e).__name__,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'remote':REMOTE}
    (P/'completion-error.json').write_text(json.dumps(error)+'\n')
    try: archive()
    except Exception: pass
    report=WORK/'ops/t2/liq/REPORT-R041-LIVE.md'
    if not report.exists():report.write_text('[BLOCKED] R041 自动只读收尾受阻：'+type(e).__name__+'。\n运行目录 '+REMOTE+'；错误证据外置盘 r041-live/completion-error.json。\n资金状态不可推定；未自动重启、重发或释放 nonce。\n')
    notify('[STATUS] R041 自动只读收尾受阻，错误类 '+type(e).__name__+'；请根验收 REPORT-R041-LIVE.md 与外置盘 r041-live/completion-error.json。未重启交易或释放 nonce。')
    raise
