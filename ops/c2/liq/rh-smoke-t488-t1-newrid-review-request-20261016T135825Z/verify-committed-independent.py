from pathlib import Path
import sys,json,socket,hashlib
sys.dont_write_bytecode=True
repo=Path(sys.argv[1]);candidate=repo/'ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z';sys.path.insert(0,str(candidate))
attempts=[]
def deny(*a,**kw):attempts.append('network');raise RuntimeError('NETWORK_FORBIDDEN')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.create_connection=deny
import create_entrypoint as ce
path=Path(sys.argv[2]);review=json.loads(path.read_text());provenance={'art_git_commit':sys.argv[3],'art_review_path':str(path.relative_to(repo))}
result=ce.verify_review_provenance(path,review,provenance,author=ce.AUTHOR_UUID);assert not attempts
print(json.dumps({'state':'PASS','provenance_result':result,'network_events':attempts,'rpc':0,'production_actions':0},indent=2))
