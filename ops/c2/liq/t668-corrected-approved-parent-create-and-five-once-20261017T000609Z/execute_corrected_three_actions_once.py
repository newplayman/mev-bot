from pathlib import Path
import json,hashlib,subprocess,datetime,sys
p=Path(__file__).parent
H='3dd766534a0882438ca9aa0c4da626f41d7651cc0b08e8065ad9897a048806fe'
raw=(p/'EXACT-COMMANDS-ORIGINAL.json').read_bytes();assert hashlib.sha256(raw).hexdigest()=='c009981a1ccb8315275a727e4715a084f8d48c8cfca3b759a986418de73124c7'
b=(p/'approval-exact.json').read_bytes();assert len(b)==3359 and hashlib.sha256(b).hexdigest()==H
d=json.loads(raw);step=d['sequence'][3];assert step['step']==4
argv=list(step['ssh_argv']);assert argv[-1]=='T1_APPROVAL_SHA256_PENDING_NOT_A_SHA';argv[-1]=H
prefix=['/usr/bin/ssh','-T','-o','BatchMode=yes','-o','ConnectionAttempts=1','-o','ConnectTimeout=10','d3-111-claude','/usr/bin/python3','-B','-']
steps=[('01-create-fixed-parent-once',prefix,(p/'create_approvals_parent_once.py').read_bytes()),('02-create-original-approval-once',prefix,(p/'create_diagnostic_approval_once.py').read_bytes()),('03-run-exact-five-once',argv,b'')]
records=[]
for name,args,data in steps:
 s=p/name;s.mkdir();r={'argv':args,'stdin_sha256':hashlib.sha256(data).hexdigest(),'stdin_bytes':len(data),'start_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()};(s/'argv.json').write_text(json.dumps(r,indent=2)+'\n')
 with (s/'stdout').open('xb') as out,(s/'stderr').open('xb') as err:q=subprocess.run(args,input=data,stdout=out,stderr=err)
 r.update(rc=q.returncode,end_utc=datetime.datetime.now(datetime.timezone.utc).isoformat());(s/'execution.json').write_text(json.dumps(r,indent=2)+'\n');(s/'rc').write_text(str(q.returncode)+'\n');records.append(r)
 print(json.dumps({'step':name,'rc':q.returncode,'end_utc':r['end_utc']}),flush=True)
 if q.returncode!=0:
  (p/'RESULT.json').write_text(json.dumps({'status':'STOP_NO_RETRY','records':records},indent=2)+'\n');sys.exit(q.returncode)
 if name=='02-create-original-approval-once':
  response=json.loads((s/'stdout').read_text());assert response['approval_sha256']==H and response['bytes']==3359
(p/'RESULT.json').write_text(json.dumps({'status':'THREE_CORRECTED_AUTHORIZED_ACTIONS_RC0','records':records,'historical_diagnostic_only_not_funds':True},indent=2)+'\n')
