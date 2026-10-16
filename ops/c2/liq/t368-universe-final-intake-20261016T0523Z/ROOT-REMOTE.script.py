import json,hashlib
from pathlib import Path
paths=['/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/route_exec_rows.jsonl', '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/competition_rows.jsonl', '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/exec_events.jsonl', '/data2/t1-fastline-capacity-20261015T100509Z/stage1c.jsonl', '/data2/t1-fastline-capacity-20261015T100509Z/stage3.jsonl', '/data2/t1-fastline-capacity-20261015T100509Z/cand.json', '/data2/t362-universe-independent-luna-20261016T045436Z/remote_extract.py', '/data2/t362-universe-independent-luna-20261016T045436Z/supported_keys.json', '/data2/t362-universe-independent-luna-20261016T045436Z/coverage_public.json']
want=set(['0x11ae8a367117b4a2ffdedbabd0f2f7ae4dd78e0e6506e8114568f2f41f5ea3ce', '0x0306e37eb88a0e0cb9a56c2ac018287b668e18ea06726e26f5fea71aa8af98d0', '0x1147cd23f9a98ef4dfd51118818ae65b5dde2a26e7376dce4414f0efc5fd640c', '0x188df640464c00f542bc3c3fe1f8452c5d528f212a18cd72670446dbf2f7161c'])
out={'file_sha':{},'source_cases':{}}
for fn in paths:
 h=hashlib.sha256()
 with open(fn,'rb') as f:
  for chunk in iter(lambda:f.read(65536),b''):h.update(chunk)
 out['file_sha'][fn]=h.hexdigest()
for fn in paths[:3]:
 got=[]
 with open(fn,'rb') as f:
  for i,raw in enumerate(f,1):
   if not raw.strip():continue
   row=json.loads(raw);tx=str(row.get('tx','')).lower()
   if tx in want:
    route=row.get('route') or {};got.append({'line':i,'line_sha256':hashlib.sha256(raw).hexdigest(),'tx':tx,'day':row.get('utc_day',row.get('day')),'legs':route.get('legs'),'route_tx':route.get('tx')})
 out['source_cases'][fn]=got
print(json.dumps(out,separators=(',',':')))
