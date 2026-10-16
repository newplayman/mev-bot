import json,subprocess,sys
from pathlib import Path
run=Path(__file__).parent; candidate=run/'candidate'; guard=candidate/'network-guard'; runner=run/'review_test_runner.py'; temp=run/'retained-tempdirs'
baseenv={'PYTHONPATH':str(guard),'PATH':'/bin:/usr/bin:/usr/sbin:/sbin','TMPDIR':str(temp),'TEMP':str(temp),'TMP':str(temp),'PYTHONDONTWRITEBYTECODE':'1','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_TEMPLATE_DIR':str(run/'empty-git-template'),'GIT_ALLOW_PROTOCOL':'none','GIT_TERMINAL_PROMPT':'0','GIT_CONFIG_COUNT':'1','GIT_CONFIG_KEY_0':'core.hooksPath','GIT_CONFIG_VALUE_0':str(run/'git-hooks-disabled'),'HOME':str(run/'isolated-home')}
(run/'empty-git-template').mkdir(exist_ok=True);(run/'isolated-home').mkdir(exist_ok=True)
patterns=[('T452-new6','test_t273_non_submitted_terminal.py'),('T452-entry4','test_t436_append_entrypoint.py'),('T452-full122','test*.py')]
meta=[]
for label,pattern in patterns:
 p=subprocess.run([sys.executable,str(runner),pattern],cwd=run,env=baseenv,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 for suffix,data in [('stdout',p.stdout),('stderr',p.stderr)]:
  dest=run/(label+'.'+suffix)
  with dest.open('xb') as f:f.write(data)
 ex=run/(label+'.exit')
 with ex.open('x',encoding='ascii') as f:f.write(str(p.returncode)+'\n')
 meta.append({'label':label,'pattern':pattern,'exit':p.returncode,'stdout':str(run/(label+'.stdout')),'stderr':str(run/(label+'.stderr')),'test_count_line':[x.decode(errors='replace') for x in p.stdout.splitlines() if b'tests in' in x or b'Ran ' in x][-1:]})
 print(label+' exit='+str(p.returncode)+' stdout_bytes='+str(len(p.stdout))+' stderr_bytes='+str(len(p.stderr)))
with (run/'TEST-EXECUTION-METADATA.json').open('x',encoding='utf-8') as f:json.dump({'runs':meta,'egress_policy':'candidate sitecustomize socket guard; minimal subprocess environment; GIT_ALLOW_PROTOCOL=none; all test subprocesses allowlisted local git or known socket-guard negative test','deletion_policy':'TemporaryDirectory replaced with retained mkdtemp shim; deletion APIs blocked in Python test process; source copy only'},f,indent=2);f.write('\n')
if any(x['exit'] for x in meta):raise SystemExit(1)
