from pathlib import Path
import hashlib,json,difflib,subprocess,re
p=Path("/data2/liq-g2-stagec-live-20261015T220500Z");pkg=p/"deliver/g2-live-shadow-pkg-aarch64-20261016T001000Z";z={"package_files":[],"root_new_rpc":0}
for line in (pkg/"SHA256SUMS").read_text().splitlines():
 h,n=line.split(None,1);n=n.strip().lstrip("*");q=pkg/n;z["package_files"].append({"path":n,"sha256":hashlib.sha256(q.read_bytes()).hexdigest(),"match":hashlib.sha256(q.read_bytes()).hexdigest()==h})
a=(p/"out/g2_stage_a_runtime.rs.PRE-c_char-4318178e").read_text().splitlines();b=(p/"src-copy/worktree/rh_preexec/src/g2_stage_a_runtime.rs").read_text().splitlines();z["runtime_diff"]=list(difflib.unified_diff(a,b));z["runtime_sha"]=hashlib.sha256((p/"src-copy/worktree/rh_preexec/src/g2_stage_a_runtime.rs").read_bytes()).hexdigest()
z["test_tails"]={n:(p/"out"/n).read_text()[-420:] for n in ["TEST-STAGEA-after-cchar.txt","TEST-LIVE-after-cchar.txt","TEST-LIVE-unit.txt"]}
z["smoke_exit"]=(p/"w/smoke-cchar/rc.txt").read_text();z["t9_files"]=[str(q.relative_to(p)) for q in (p/"w/t9-permstop").rglob("*") if q.is_file()];z["t10_files"]=[str(q.relative_to(p)) for q in (p/"w/t10-pidguard").rglob("*") if q.is_file()];z["root_manifest_sha"]=hashlib.sha256((p/"MANIFEST.json").read_bytes()).hexdigest()
z["bash_n"]={}
for n in ["start-live-shadow.sh","stop-live-shadow.sh"]:
 q=pkg/"bin"/n;x=subprocess.run(["bash","-n",str(q)],capture_output=True,text=True);z["bash_n"][n]={"rc":x.returncode,"stderr":x.stderr}
print(json.dumps(z))
