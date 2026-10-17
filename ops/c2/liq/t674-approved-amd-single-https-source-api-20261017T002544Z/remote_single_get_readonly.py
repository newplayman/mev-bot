import urllib.request,urllib.error,ssl,json,sys,datetime,hashlib,time,signal
URL='https://robinhoodchain.blockscout.com/api/v2/smart-contracts/0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3'
CAP=256*1024
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):return None
start=datetime.datetime.now(datetime.timezone.utc).isoformat();begin=time.monotonic();body=b'';status=None;headers={};complete=False;error=None;final=None
def timeout_handler(signum,frame):raise TimeoutError('total10s_limit')
signal.signal(signal.SIGALRM,timeout_handler);signal.alarm(10)
try:
 op=urllib.request.build_opener(NoRedirect())
 req=urllib.request.Request(URL,method='GET')
 try:resp=op.open(req,timeout=10)
 except urllib.error.HTTPError as e:resp=e
 with resp:
  status=resp.code;final=resp.geturl();headers={k:v for k,v in resp.headers.items() if k.lower() in ['content-type','content-length','date','location','etag','last-modified']}
  rawdecl=resp.headers.get('Content-Length');decl=int(rawdecl) if rawdecl is not None else None
  if final!=URL:raise RuntimeError('unexpected_url_no_fallback')
  if decl is not None and (decl<0 or decl>CAP):raise RuntimeError('response_declared_over_256KiB')
  while len(body)<CAP:
   if time.monotonic()-begin>10:raise TimeoutError('total10s_limit')
   piece=resp.read(min(16384,CAP-len(body)))
   if not piece:
    complete=decl is None or len(body)==decl
    if not complete:error='CONTENT_LENGTH_INCOMPLETE'
    break
   body+=piece
   if decl is not None and len(body)==decl:complete=True;break
  if len(body)==CAP and not complete:error='CAP_REACHED_COMPLETION_UNKNOWN_NO_EXTRA_READ'
except Exception as e:error=type(e).__name__+':'+str(e)[:400]
signal.alarm(0)
meta={'request_url':URL,'method':'GET','status':status,'final_url':final,'request_utc':start,'end_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'timeout_s':10,'max_bytes':CAP,'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest(),'complete':complete,'error':error,'headers':headers,'redirect_followed':False,'retry_count':0,'TLS':'urllib default verification unchanged','remote_file_writes':False,'RPC_carry_touched':False}
sys.stdout.buffer.write((json.dumps(meta,sort_keys=True,separators=(',',':'))+'\n').encode());sys.stdout.buffer.write(body);sys.stdout.buffer.flush()
