"""T116 finite stage1: reuse T107 narrow RPC/lock/raw framework; only research data targets changed.
No simulation/signing/production operation; unknown failures charge full per-call reserve.
"""
import datetime,fcntl,hashlib,json,os,pathlib,socket,sys,time,urllib.request
N=81839154
PARENT_HASH="0xbaa5d0ed7bd7b8276fc479cb20a59aaac9db4470316ad84afe6dcc76b1240912"
POOLS=["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca","0x8803c117ccae7b5146297876c2a25df135141c4d"]
BASE_CALLS=271
BASE_BYTES=67647809
LIMIT_CALLS=480
LIMIT_BYTES=268435456
MAX_ATTEMPTS=18
BODY_RESERVE=1048576
STAGE_BYTE_CAP=33554432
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
CANDIDATES=[(81711493, 1, '0xd70ffbb41ac79f410158dc6dde15929ea4f18c7fa59eb064a2d03787db08082d'), (81714821, 9, '0x86882f7dd8eda8c2dee8580299f3162ee031846eaf6747abe5a158212dc6dfff'), (81718038, 4, '0x07776b4c84c52077d007b037ce14bf88c7e3720e33aebf2dacf3c97abbc36954'), (81718214, 8, '0xef331fcb7d66d7dfaccf6103179fb9977a5a61b1ccff813b997ec2cf92ac09c1'), (81718894, 7, '0xc95f5d22b1f3a29a6dd6b1b33df6dce699e58affc0cd1da25b5a3d8d6b5f1598')]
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
    assert BASE_BYTES+used+BODY_RESERVE<=LIMIT_BYTES and used+BODY_RESERVE<=STAGE_BYTE_CAP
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
        used+=len(body) if error is None else max(len(body),BODY_RESERVE)
        with (OUT/(str(calls)+".raw.json")).open("xb") as f:f.write(body)
        append(post,{"id":calls,"bytes":len(body),"sha256":hashlib.sha256(body).hexdigest(),"charged_bytes":len(body) if error is None else max(len(body),BODY_RESERVE),"utc":utc(),"error":error})
    return value
def parent_ok(h):
    assert isinstance(h,dict) and int(h["number"],16)==N-1 and h["hash"].lower()==PARENT_HASH
try:
    stat=os.statvfs(ROOT);percentage=(stat.f_blocks-stat.f_bfree)/(stat.f_blocks-stat.f_bfree+stat.f_bavail)*100
    assert percentage<84.0,"target mount at or near 85% df stop gate"
    ticks=pathlib.Path("/proc/self/stat").read_text().rsplit(")",1)[1].split()[19]
    exclusive(OUT/"meta.json",{"utc":utc(),"host":socket.gethostname(),"pid":os.getpid(),"startticks":ticks,"boot_id":pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip(),"source_sha256":hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),"endpoint":"http://127.0.0.1:8547","max_attempts":MAX_ATTEMPTS,"base_charge_calls":BASE_CALLS,"base_charge_bytes":BASE_BYTES,"target_disk_percent":percentage,"candidate_blocks":[x[0] for x in CANDIDATES]})
    assert int(rpc("eth_chainId",[]),16)==4663
    syncing=rpc("eth_syncing",[])
    # Level1 historical gate: normal Nitro catch-up is allowed only with already-executed history.
    # This object shape was read from this family node; unknown/initial-sync shapes fail closed.
    if syncing is not False:
        assert isinstance(syncing,dict) and all(k in syncing for k in ("blockNum","messageOfLastBlock","executionSyncTarget","consensusMaxMessageCount")), "unknown syncing shape"
        fields={k:int(v,16) if isinstance(v,str) else int(v) for k,v in syncing.items()}
        assert fields["blockNum"]>=N+100 and fields["messageOfLastBlock"]>=N+100, "history not executed"
        assert fields["blockNum"]<=fields["executionSyncTarget"]<=fields["consensusMaxMessageCount"], "inconsistent sync progress"

    latest=rpc("eth_getBlockByNumber",["latest",False]);assert N<=int(latest["number"],16)-100
    for target,index,txhash in CANDIDATES:
        block=rpc("eth_getBlockByNumber",[hex(target),True])
        receipt=rpc("eth_getTransactionReceipt",[txhash])
        parent=rpc("eth_getBlockByNumber",[hex(target-1),False])
        assert int(block["number"],16)==target and int(parent["number"],16)==target-1
        assert block["parentHash"].lower()==parent["hash"].lower()
        assert len(block["hash"])==66 and len(parent["hash"])==66
        assert receipt["blockHash"].lower()==block["hash"].lower() and int(receipt["blockNumber"],16)==target
        assert receipt["transactionHash"].lower()==txhash and int(receipt["transactionIndex"],16)==index and int(receipt["status"],16)==1
        txs=block["transactions"]; assert len(txs)>index
        arb=txs[index];assert arb["hash"].lower()==txhash and int(arb["transactionIndex"],16)==index
        assert arb["blockHash"].lower()==block["hash"].lower() and int(arb["blockNumber"],16)==target
        prefix=txs[:index]
        assert [int(t["transactionIndex"],16) for t in prefix]==list(range(index))
        assert all(t["blockHash"].lower()==block["hash"].lower() and int(t["blockNumber"],16)==target for t in prefix)
        standard=[{"index":i,"hash":t["hash"],"type":t["type"]} for i,t in enumerate(prefix) if int(t.get("type","-0x1"),16) in (0,2)]
        accounts[str(target)]={"block_hash":block["hash"],"parent_hash":parent["hash"],"arb_hash":txhash,"arb_index":index,"prefix_n":len(prefix),"prefix_types":[t.get("type") for t in prefix],"standard_trigger_candidates":standard,"has_standard_prefix":bool(standard),"replayed":False}
    status="CAPTURED";reason="five candidate block/receipt/parent captures; no replay verdict"
except Exception as exc:
    reason=type(exc).__name__+":"+str(exc)
finally:
    exclusive(OUT/"result.json",{"status":status,"reason":reason,"utc":utc(),"accounts":accounts,"attempts":calls,"response_bytes":used,"charge_calls":BASE_CALLS+calls,"charge_bytes":BASE_BYTES+used,"rpc_type":"real-family-local-readonly","replayed":False,"g1":"UNKNOWN"})
    print(json.dumps({"status":status,"attempts":calls,"response_bytes":used,"out":str(OUT)}))
sys.exit(0 if status=="CAPTURED" else 2)
