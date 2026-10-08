#!/usr/bin/env python3
"""Local wrapper: prepare by default; execute only after a new P4-clear notice.
Node receives an audited read-only binary in a Linux memfd, never a disk file.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import struct
import sys
from datetime import datetime, timezone

NODE_STUB = r'''
import os,sys,json,hashlib,stat
p4='/data/census_work/P4_WINDOW'
def emit(reason,**fields):
 print(json.dumps(dict(kind='launcher_guard',reason=reason,**fields)),flush=True)
if os.path.exists(p4): emit('P4_WINDOW_PRESENT');sys.exit(3)
s=os.statvfs('/');used=s.f_blocks-s.f_bfree;den=used+s.f_bavail;pct=100*used/den if den else 100
if pct>85:emit('ROOT_DISK_OVER_85',root_used_pct=pct);sys.exit(3)
os.nice(19)
header=json.loads(sys.stdin.buffer.readline(4096));length=header['length'];expected=header['sha256']
if not isinstance(length,int) or not 0<length<=67108864:emit('INVALID_ELF_LENGTH');sys.exit(3)
data=sys.stdin.buffer.read(length)
if len(data)!=length or hashlib.sha256(data).hexdigest()!=expected:emit('ELF_DIGEST_MISMATCH');sys.exit(3)
if data[:4]!=b'\x7fELF' or data[4]!=2 or int.from_bytes(data[18:20],'little')!=62:emit('NOT_X86_64_LINUX_ELF');sys.exit(3)
if os.path.exists(p4):emit('P4_WINDOW_PRESENT_BEFORE_EXEC');sys.exit(3)
nitro=[]
try:
 for name in os.listdir('/proc'):
  if name.isdigit():
   try:
    with open('/proc/'+name+'/comm','r',encoding='ascii',errors='replace') as f:
     if f.read(256).strip()=='nitro':nitro.append(int(name))
   except (OSError,ValueError):pass
except OSError:pass
nitro_pid=nitro[0] if len(nitro)==1 else None
fd=os.memfd_create('t007_readonly_shadow',0);os.set_inheritable(fd,True)
with os.fdopen(os.dup(fd),'wb') as f:f.write(data)
emit('PREFLIGHT_OK',root_used_pct=pct,nice=os.getpriority(os.PRIO_PROCESS,0),elf_sha256=expected,nitro_observation='OBSERVED_PID_SELECTED' if nitro_pid else 'UNKNOWN_NOT_UNIQUE',nitro_match_count=len(nitro))
child_env=os.environ.copy()
child_env['FEED_SHADOW_OBSERVE_NITRO_PID']=str(nitro_pid) if nitro_pid else ''
stop_before=header.get('stop_before_utc')
if stop_before:
 child_env['FEED_SHADOW_STOP_BEFORE_UTC']=stop_before
 child_env['FEED_SHADOW_RETRY_AUTHORIZATION_TAG']='T009_FINALGUARD_SINGLE_RETRY_20261008'
os.execve('/proc/self/fd/'+str(fd),['feed_shadow_live','--launch-collector'],child_env)
'''

def packet(binary, stop_before_utc=None):
 data=Path(binary).read_bytes()
 if data[:4]!=b'\x7fELF' or data[4]!=2 or struct.unpack_from('<H',data,18)[0]!=62:
  raise ValueError('require ELF64 x86_64 Linux binary')
 if len(data)>67108864:raise ValueError('ELF >64MiB')
 meta={'length':len(data),'sha256':hashlib.sha256(data).hexdigest()}
 if stop_before_utc:
  parsed=datetime.fromisoformat(stop_before_utc.replace('Z','+00:00'))
  if parsed.tzinfo is None:raise ValueError('stop-before-utc must include timezone')
  meta['stop_before_utc']=parsed.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
 return meta,(json.dumps(meta)+'\n').encode()+data

def main():
 p=argparse.ArgumentParser();p.add_argument('--binary',required=True);p.add_argument('--out-dir',required=True);p.add_argument('--stop-before-utc');p.add_argument('--execute-after-notice',action='store_true');a=p.parse_args()
 out=Path(a.out_dir).resolve()
 if not str(out).startswith('/Volumes/My Passport/'):
  p.error('output must be external disk')
 meta,body=packet(a.binary,a.stop_before_utc)
 argv=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','BatchMode=yes','-o','ConnectTimeout=8','ubuntu@18.191.158.48','python3 -u -c '+shlex.quote(NODE_STUB)]
 if not a.execute_after_notice:
  print(json.dumps({'mode':'PREPARED_NOT_EXECUTED','binary':meta,'retry_authorization_tag':'T009_FINALGUARD_SINGLE_RETRY_20261008' if a.stop_before_utc else None,'minimum_valid_duration_s':1500 if a.stop_before_utc else None,'node_writes':'memfd only, no disk writes','guard':'P4+root85+nice19+collector duration','command':argv},ensure_ascii=False));return
 out.mkdir(parents=True,exist_ok=True);stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');raw=out/(stamp+'.jsonl.gz');err=out/(stamp+'.stderr.log');summary=out/(stamp+'.launcher.json')
 started=datetime.now(timezone.utc).isoformat()
 with raw.open('xb') as file,err.open('xb') as e:
  proc=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=e)
  import threading
  watchdog=threading.Timer(1980,proc.terminate);watchdog.daemon=True;watchdog.start()
  def send():
   try:proc.stdin.write(body);proc.stdin.close()
   except BrokenPipeError:pass
  sender=threading.Thread(target=send);sender.start()
  try:
   with gzip.GzipFile(fileobj=file,mode='wb',compresslevel=1) as z:
    for chunk in iter(lambda:proc.stdout.read(65536),b''):z.write(chunk)
   code=proc.wait(timeout=15)
  except BaseException:
   proc.terminate();raise
  finally:
   watchdog.cancel();sender.join(timeout=5)
 summary.write_text(json.dumps({'started_utc':started,'ended_utc':datetime.now(timezone.utc).isoformat(),'ssh_exit':code,'binary':meta,'raw':str(raw),'stderr':str(err)},indent=2)+'\n')
 print(summary);sys.exit(0 if code==0 else 1)

if __name__=='__main__':main()
