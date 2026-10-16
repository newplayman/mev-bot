from pathlib import Path
import shutil,subprocess,json,hashlib,sys,socket,importlib.util
src=Path("/data2/liq-t378-luna-20261016T055950Z");root=Path("/data2/liq-t381-root-replay-20261016T063252Z");shutil.copytree(src,root)
manifest=json.loads((src/"MANIFEST.json").read_bytes());assert all(hashlib.sha256((src/x["path"]).read_bytes()).hexdigest()==x["sha256"] for x in manifest["files"])
q=subprocess.run([sys.executable,str(root/"tests/run_t378_checks_v9.py"),str(root)],capture_output=True)
(root/"root-replay.stdout").open("xb").write(q.stdout);(root/"root-replay.stderr").open("xb").write(q.stderr);(root/"root-replay.exit").open("x").write(str(q.returncode))
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"scripts"));spec=importlib.util.spec_from_file_location("rootcli",root/"scripts/liq_posthoc_candidate_cli_v10.py");module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
socket.socket=lambda *a,**k: (_ for _ in ()).throw(RuntimeError("ROOT_NETWORK_BLOCKED"))
probes={"unlisted_source":module.source_binding({"case_id":"NEW_NATURAL_EVENT"},None)}
try:module.rpc_candidate({"diagnostic":False},None,{},root,None)
except Exception as e:probes["natural_rpc_reject"]=str(e)
class HealthyProgress:
 def call(self,method,params):
  return {"result":{"eth_chainId":"0x1237","eth_syncing":False,"eth_blockNumber":"0x1234","eth_getBlockByNumber":{"number":"0x1235","timestamp":hex(int(__import__("time").time()))}}[method]}
probes["fresh_advancing_head"]=module.health_cycle(HealthyProgress())
(root/"ROOT-PROBES.json").open("x").write(json.dumps(probes,indent=2))
print(json.dumps({"root":str(root),"original_pins":len(manifest["files"]),"mismatch":0,"run_returncode":q.returncode,"stdout":q.stdout.decode(),"stderr":q.stderr.decode(),"probes":probes}))
