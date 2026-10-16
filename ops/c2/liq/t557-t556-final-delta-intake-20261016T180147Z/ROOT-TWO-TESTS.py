from pathlib import Path
import sys,unittest,socket,ipaddress,json,os
sys.dont_write_bytecode=True
ROOT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t542-nonce-delta-audit-20261016T170417Z/evidence-t556-20261016T174454Z')
old_connect=socket.socket.connect
old_connect_ex=socket.socket.connect_ex
old_sendto=socket.socket.sendto
old_dns=socket.getaddrinfo
blocked=[];loops=[]
def check(a):
 h=a[0] if isinstance(a,tuple) and a else None
 try:ok=ipaddress.ip_address(h).is_loopback
 except Exception:ok=h in ('localhost','127.0.0.1','::1')
 if not ok:
  blocked.append(str(h));raise OSError('ROOT_OFFLINE_NONLOOPBACK_BLOCKED')
 loops.append(str(h))
def connect(s,a):check(a);return old_connect(s,a)
def connect_ex(s,a):check(a);return old_connect_ex(s,a)
def sendto(s,data,*a):check(a[-1]);return old_sendto(s,data,*a)
def dns(h,*a,**k):
 if h not in ('127.0.0.1','::1','localhost',b'127.0.0.1',b'::1',b'localhost'):
  blocked.append(str(h));raise OSError('ROOT_OFFLINE_DNS_BLOCKED')
 return old_dns(h,*a,**k)
socket.socket.connect=connect;socket.socket.connect_ex=connect_ex;socket.socket.sendto=sendto;socket.getaddrinfo=dns
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z'/'src'))
import test_t556_counterexamples as t
suite=unittest.TestSuite([t.T556NonceDeltaAuditCounterexamples('test_13_two_serial_sends_shared_coordinator_and_no_double_counting'),t.T556NonceDeltaAuditCounterexamples('test_08_native_raw_sha_change_with_same_parsed_values_rejected')])
r=unittest.TextTestRunner(verbosity=2).run(suite)
print(json.dumps({'tests':r.testsRun,'failures':len(r.failures),'errors':len(r.errors),'external_attempts':blocked,'loopback_connects':len(loops)}))
sys.exit(0 if r.wasSuccessful() and not blocked else 1)
