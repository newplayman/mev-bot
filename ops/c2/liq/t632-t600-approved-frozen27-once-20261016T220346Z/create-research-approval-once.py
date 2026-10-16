from pathlib import Path
import os,stat,fcntl,hashlib,json,base64,importlib.util,sys
sys.dont_write_bytecode=True
root=Path('/data2/liq-t600-source143-trace-20261016T204000Z');p=root/'collector_t618.py';index=root/'request-package/REQUEST-INDEX.json';reqdir=root/'request-package'
H=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert H(p)=='a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32'
assert H(index)=='ae2810ae581161032f6fa99f3b4af4c4964cf55db1db2e1688b19cf81f293d50'
sp=importlib.util.spec_from_file_location('approved_t600_frozen',p);m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m)
lockfd=os.open('/data2/liq-research-scope/carry.lock',os.O_RDONLY|os.O_NOFOLLOW)
with os.fdopen(lockfd,'rb') as lf:
 fcntl.flock(lf,fcntl.LOCK_SH|fcntl.LOCK_NB)
 plan=m.load_plan(index,reqdir);assert len(plan)==27
 state=m.read_carry(Path('/data2/liq-research-scope/carry.jsonl'));assert state['counters']=={'logical':6282,'raw_seq':5659,'payload_bytes':3571161} and state['rows']==1 and state['diagnostic_attempts']==0
 proof=Path('/data2/liq-research-scope/proofs/t578-scope-inactive.json');assert H(proof)=='78926496025887c4691c61f5e1a8c9126889d8b1cfab9b3f3511b39788cfd654'
 assert H(Path('/data2/liq-t578-final-call-fixed20-20261016T190438Z/accounting.jsonl'))=='531942dcb1663a501eb3b742da52712892a658a7bb856382ea07ae932f71af57'
 raw=base64.b64decode('ewogICJOIjogOTAyMTEwNzQsCiAgImFwcHJvdmVkIjogdHJ1ZSwKICAiZW5kcG9pbnQiOiAiaHR0cDovLzE5Mi4xNjguMy4xMTE6ODU0NyIsCiAgImhvc3QiOiAiQU1EIC9kYXRhMiIsCiAgIm5vX3Byb2R1Y3Rpb25fYWN0aW9ucyI6IHRydWUsCiAgIm9sZF9zY29wZV9pbmFjdGl2ZV9wcm9vZl9wYXRoIjogIi9kYXRhMi9saXEtcmVzZWFyY2gtc2NvcGUvcHJvb2ZzL3Q1Nzgtc2NvcGUtaW5hY3RpdmUuanNvbiIsCiAgIm9sZF9zY29wZV9pbmFjdGl2ZV9wcm9vZl9zaGEyNTYiOiAiNzg5MjY0OTYwMjU4ODdjNDY5MWM2MWY1ZTFhOGM5MTI2ODg5ZDhiMWNmYWI5YjNmMzUxMWIzOTc4OGNmZDY1NCIsCiAgInBsYW5uZWRfbWV0aG9kcyI6IFsKICAgICJldGhfY2hhaW5JZCIsCiAgICAiZXRoX2dldEJsb2NrQnlOdW1iZXIiLAogICAgImV0aF9zeW5jaW5nIiwKICAgICJldGhfZ2V0QmxvY2tCeU51bWJlciIsCiAgICAiZXRoX2dldENvZGUiLAogICAgImV0aF9nZXRDb2RlIiwKICAgICJldGhfZ2V0Q29kZSIsCiAgICAiZXRoX2dldENvZGUiLAogICAgImV0aF9nZXRDb2RlIiwKICAgICJldGhfZ2V0Q29kZSIsCiAgICAiZXRoX2dldENvZGUiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRTdG9yYWdlQXQiLAogICAgImV0aF9nZXRDb2RlIiwKICAgICJldGhfZ2V0Q29kZSIsCiAgICAiZGVidWdfdHJhY2VDYWxsIiwKICAgICJldGhfZ2V0QmxvY2tCeU51bWJlciIKICBdLAogICJyZXF1ZXN0X2NvdW50IjogMjcsCiAgInJlcXVlc3RfaW5kZXhfc2hhMjU2IjogImFlMjgxMGFlNTgxMTYxMDMyZjZmYTk5ZjNiNGFmNGM0OTY0Y2Y1NWRiMWRiMmUxNjg4YjE5Y2Y4MWYyOTNkNTAiLAogICJzY29wZSI6ICJUNjAwX1NPVVJDRTE0M19FWEFDVF9UUkFDRV9ESUFHTk9TVElDIgp9Cg==');assert hashlib.sha256(raw).hexdigest()=='a10e86c2d2c8e0108c120b8d72966be9f48ab6f3b98c98768f7b59eb47589ba2'
 d=root/'approval'
 if d.exists():
  st=d.lstat();assert stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) and stat.S_IMODE(st.st_mode)==0o700
 else:os.mkdir(d,0o700)
 dest=d/'T1K-execution-approval.json';fd=os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 assert H(dest)=='a10e86c2d2c8e0108c120b8d72966be9f48ab6f3b98c98768f7b59eb47589ba2';m.validate_approval(dest,plan)
 print(json.dumps({'approval_path':str(dest),'approval_sha256':H(dest),'collector_sha256':H(p),'request_index_sha256':H(index),'planned_requests':len(plan),'carry':state,'validation':'ACCEPT','rpc_count':0,'run_started':False},sort_keys=True))
