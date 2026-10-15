"""Finite research-only parent-account evidence capture; no simulation verdict."""
import datetime,fcntl,hashlib,json,os,pathlib,socket,sys,time,urllib.request
N=81839154
PARENT_HASH="0xbaa5d0ed7bd7b8276fc479cb20a59aaac9db4470316ad84afe6dcc76b1240912"
POOLS=["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca","0x8803c117ccae7b5146297876c2a25df135141c4d"]
BASE_CALLS=258
BASE_BYTES=67574274
LIMIT_CALLS=480
LIMIT_BYTES=268435456
MAX_ATTEMPTS=11
BODY_RESERVE=1048577
OUT=pathlib.Path(sys.argv[1]).resolve()
ROOT=(pathlib.Path.home()/"mev-research").resolve()
assert ROOT.is_dir() and OUT.parent==ROOT and not OUT.exists(), "unique existing research root required"
assert not str(ROOT).startswith("/data/"), "data filesystem blocked"
os.mkdir(OUT)
LOCK=os.open(ROOT/"m4-family-fixture-capture.flock",os.O_CREAT|os.O_WRONLY|os.O_APPEND,0o600)
fcntl.flock(LOCK,fcntl.LOCK_EX|fcntl.LOCK_NB)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise RuntimeError("RPC redirect rejected")
HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
pre=OUT/"pre.jsonl"
post=OUT/"post.jsonl"
calls=0
used=0
last=0.0
status="BLOCKED"
reason="NOT_STARTED"
accounts={}
def utc(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def append(path,row):
    with path.open("a") as f:
        f.write(json.dumps(row,sort_keys=True)+"\n");f.flush();os.fsync(f.fileno())
def exclusive(path,row):
    with path.open("x") as f:
        json.dump(row,f,indent=2);f.write("\n");f.flush();os.fsync(f.fileno())
append(ROOT/"m4-family-fixture-capture-owners.jsonl",{"pid":os.getpid(),"utc":utc(),"out":str(OUT)})
def rpc(method,params):
    global calls,used,last
    assert calls<MAX_ATTEMPTS and BASE_CALLS+calls+1<=LIMIT_CALLS
    assert BASE_BYTES+used+BODY_RESERVE<=LIMIT_BYTES
    delay=.26-(time.monotonic()-last)
    if delay>0: time.sleep(delay)
    calls+=1
    request={"jsonrpc":"2.0","id":calls,"method":method,"params":params}
    append(pre,{"id":calls,"utc":utc(),"mono":time.monotonic(),"request":request,"reserved_bytes":BODY_RESERVE})
    last=time.monotonic();body=b"";error=None
    try:
        req=urllib.request.Request("http://127.0.0.1:8547",data=json.dumps(request).encode(),headers={"Content-Type":"application/json","User-Agent":"M4-parent-evidence/1"})
        with HTTP.open(req,timeout=8) as response:
            assert response.status==200
            while len(body)<BODY_RESERVE:
                chunk=response.read(min(65536,BODY_RESERVE-len(body)))
                if not chunk:break
                body+=chunk
        assert len(body)<BODY_RESERVE,"local response cap reached"
        result=json.loads(body)
        assert result.get("id")==calls and "error" not in result and "result" in result
        value=result["result"]
    except Exception as exc:
        error=type(exc).__name__+":"+str(exc)
        raise
    finally:
        used+=len(body)
        with (OUT/(str(calls)+".raw.json")).open("xb") as f:f.write(body)
        append(post,{"id":calls,"bytes":len(body),"sha256":hashlib.sha256(body).hexdigest(),"utc":utc(),"error":error})
    return value
def parent_ok(h):
    assert isinstance(h,dict) and int(h["number"],16)==N-1 and h["hash"].lower()==PARENT_HASH
try:
    stat=os.statvfs(ROOT);percentage=(stat.f_blocks-stat.f_bfree)/(stat.f_blocks-stat.f_bfree+stat.f_bavail)*100
    assert percentage<84.0,"target mount at or near 85% df stop gate"
    ticks=pathlib.Path("/proc/self/stat").read_text().rsplit(")",1)[1].split()[19]
    exclusive(OUT/"meta.json",{"utc":utc(),"host":socket.gethostname(),"pid":os.getpid(),"startticks":ticks,"boot_id":pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip(),"source_sha256":hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),"endpoint":"http://127.0.0.1:8547","max_attempts":MAX_ATTEMPTS,"base_charge_calls":BASE_CALLS,"base_charge_bytes":BASE_BYTES,"target_disk_percent":percentage,"pool_only":POOLS})
    assert int(rpc("eth_chainId",[]),16)==4663
    assert rpc("eth_syncing",[]) is False
    latest=rpc("eth_getBlockByNumber",["latest",False]);assert N<=int(latest["number"],16)-100
    parent_ok(rpc("eth_getBlockByNumber",[hex(N-1),False]))
    for pool in POOLS:
        entry={}
        for field,method in [("code","eth_getCode"),("nonce","eth_getTransactionCount"),("balance","eth_getBalance")]:
            value=rpc(method,[pool,hex(N-1)]);assert isinstance(value,str) and value.startswith("0x")
            if field=="code":assert value!="0x" and len(value)%2==0;bytes.fromhex(value[2:])
            else:assert int(value,16)>=0
            entry[field]=value
        accounts[pool]={"parent_number":N-1,"parent_hash":PARENT_HASH,"values":entry}
    parent_ok(rpc("eth_getBlockByNumber",[hex(N-1),False]))
    status="CAPTURED";reason="parent accounts captured; no replay verdict"
except Exception as exc:
    reason=type(exc).__name__+":"+str(exc)
finally:
    exclusive(OUT/"result.json",{"status":status,"reason":reason,"utc":utc(),"accounts":accounts,"attempts":calls,"response_bytes":used,"charge_calls":BASE_CALLS+calls,"charge_bytes":BASE_BYTES+used,"rpc_type":"real-family-local-readonly","replayed":False,"g1":"UNKNOWN"})
    print(json.dumps({"status":status,"attempts":calls,"response_bytes":used,"out":str(OUT)}))
sys.exit(0 if status=="CAPTURED" else 2)
