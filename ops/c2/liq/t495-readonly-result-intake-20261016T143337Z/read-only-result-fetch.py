from pathlib import Path
import json,hashlib,stat,pwd
from datetime import datetime,timezone
b=Path('/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z');p=b/'verification/readonly-out-001/readonly-result.json';ledger=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl');h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
o={'captured_utc':datetime.now(timezone.utc).isoformat(),'result_exists':p.is_file(),'production_ledger_sha256':h(ledger),'readonly_ledger_sha256':h(b/'verification/readonly-ledger.jsonl'),'verification_names':[q.name for q in (b/'verification').iterdir()],'rpc':0,'production_lock':False,'production_write':False,'key_content_read':False,'cli_executed':False}
if p.is_file():
 raw=p.read_bytes();o['readonly_result_raw']=raw.decode();o['readonly_result_sha256']=hashlib.sha256(raw).hexdigest();k=Path('/home/ubuntu/rh/secrets/probe_key');s=k.lstat();o['key_stat_only']={'path':str(k),'mode':oct(stat.S_IMODE(s.st_mode)),'regular':stat.S_ISREG(s.st_mode),'symlink':stat.S_ISLNK(s.st_mode),'uid':s.st_uid,'owner':pwd.getpwuid(s.st_uid).pw_name,'size_bytes':s.st_size,'content_read':False}
print(json.dumps(o,sort_keys=True))
