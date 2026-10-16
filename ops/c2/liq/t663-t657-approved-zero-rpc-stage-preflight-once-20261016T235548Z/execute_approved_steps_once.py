from pathlib import Path
import json,hashlib,subprocess,datetime,sys,os
p=Path(__file__).parent
cmdraw=(p/'EXACT-COMMANDS-ORIGINAL.json').read_bytes();assert hashlib.sha256(cmdraw).hexdigest()=='c009981a1ccb8315275a727e4715a084f8d48c8cfca3b759a986418de73124c7'
d=json.loads(cmdraw); receiver=(p/'receiver-stdin-frozen.py').read_bytes();assert hashlib.sha256(receiver).hexdigest()=='eb29bcc1214832e5f48a5532f233d1e9ce94460754f6a12050a2ab04693f0760'
records=[]
steps=[('01-transport-stage',d['sequence'][0]['ssh_argv'],receiver),('02-default-preflight',d['sequence'][1]['ssh_argv'],b''),('03-readonly-postcheck',['/usr/bin/ssh','-T','-o','BatchMode=yes','-o','ConnectionAttempts=1','-o','ConnectTimeout=10','d3-111-claude','/usr/bin/python3','-B','-'],(p/'poststage-readback-only.py').read_bytes())]
for name,argv,data in steps:
 s=p/name;s.mkdir()
 r={'name':name,'argv':argv,'stdin_sha256':hashlib.sha256(data).hexdigest(),'stdin_bytes':len(data),'start_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
 (s/'argv.json').write_text(json.dumps(r,indent=2)+'\n')
 with (s/'stdout').open('xb') as out,(s/'stderr').open('xb') as err:
  q=subprocess.run(argv,input=data,stdout=out,stderr=err,cwd=d['sequence'][0]['local_cwd'])
 r.update(rc=q.returncode,end_utc=datetime.datetime.now(datetime.timezone.utc).isoformat());(s/'execution.json').write_text(json.dumps(r,indent=2)+'\n');(s/'rc').write_text(str(q.returncode)+'\n');records.append(r)
 print(json.dumps({'step':name,'rc':q.returncode,'end_utc':r['end_utc']},ensure_ascii=False),flush=True)
 if q.returncode!=0:
  (p/'RESULT.json').write_text(json.dumps({'status':'STOP_NONZERO_NO_RETRY','records':records},indent=2)+'\n');sys.exit(q.returncode)
(p/'RESULT.json').write_text(json.dumps({'status':'APPROVED_TWO_STEPS_AND_READONLY_POSTCHECK_RC0','records':records,'no_approval_true_no_run_no_rpc':True},indent=2)+'\n')
