#!/usr/bin/env python3
"""Fixed Linux import-only probe; never calls the PERF harness entrypoint."""
import hashlib, importlib.util, json, platform, socket, sys
from pathlib import Path

INTERPRETER = "/home/ubuntu/probe_venv/bin/python3"
BUNDLE = Path("/home/ubuntu/ohio_research/t677-cursor-perf-20261017T003438Z/stage/bundle")
EXPECTED_PERF_SHA = "c38762bd78cc55b0f8e3f045e28fa6ab8d7507c62842548e6f52a060691b8a78"
REQUIRED_MODULES = ("eth_utils", "Crypto")
LAZY_SIGNER_MODULES = ("eth_account",)
DISTS = {"eth_utils":"eth-utils", "eth_hash":"eth-hash", "eth_typing":"eth-typing", "cytoolz":"cytoolz", "toolz":"toolz", "pydantic":"pydantic", "pydantic_core":"pydantic-core", "annotated_types":"annotated-types", "typing_extensions":"typing-extensions", "typing_inspection":"typing-inspection", "Crypto":"pycryptodome", "eth_account":"eth-account", "eth_abi":"eth-abi", "hexbytes":"hexbytes", "rlp":"rlp"}

class Refusal(Exception): pass

def _sha(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def _abi():
    return {"implementation":platform.python_implementation(),"version":".".join(map(str,sys.version_info[:3])),"system":platform.system(),"machine":platform.machine(),"platform":sys.platform}

def _check_abi(value=None):
    value=value or _abi()
    if value != {"implementation":"CPython","version":"3.14.4","system":"Linux","machine":"aarch64","platform":"linux"}:
        raise Refusal("LINUX_ABI_MISMATCH")
    return value

def _guard_network():
    def deny(*args,**kwargs): raise RuntimeError("IMPORT_ONLY_NETWORK_BLOCKED")
    socket.create_connection=deny
    for name in ("connect","connect_ex","send","sendall","sendto","sendmsg"):
        if hasattr(socket.socket,name): setattr(socket.socket,name,deny)

def _file_evidence(name, module):
    raw=getattr(module,"__file__",None)
    if not isinstance(raw,str) or not raw: raise Refusal("MODULE_PATH_MISSING:"+name)
    path=Path(raw)
    if path.is_symlink() or not path.is_file(): raise Refusal("MODULE_PATH_INVALID:"+name)
    real=path.resolve()
    return {"module":name,"path":str(real),"sha256":_sha(real)}

def verify_loaded(module, root=BUNDLE, modules=None):
    """Validate real loaded-module evidence; root/modules are private offline-test seams."""
    root=Path(root).resolve(); target=root/"perf_cursor.py"
    if getattr(module,"__name__",None)=="__main__": raise Refusal("HARNESS_IMPORTED_AS_MAIN")
    raw=getattr(module,"__file__",None)
    if not isinstance(raw,str) or not raw: raise Refusal("PERF_MODULE_PATH_MISSING")
    module_path=Path(raw)
    if module_path.is_symlink() or not module_path.is_file() or module_path.resolve()!=target:
        raise Refusal("PERF_MODULE_PATH_MISMATCH")
    if _sha(module_path)!=EXPECTED_PERF_SHA: raise Refusal("PERF_MODULE_BINDING")
    if getattr(module,"main",None) is None: raise Refusal("HARNESS_MODULE_MISMATCH")
    if getattr(module,"NETWORK_ATTEMPTS",None)!=0: raise Refusal("NETWORK_ATTEMPT_DURING_IMPORT")
    loaded=sys.modules if modules is None else modules
    absent=[name for name in REQUIRED_MODULES if name not in loaded]
    if absent: raise Refusal("RUNTIME_IMPORT_MISSING:"+",".join(absent))
    third_party={}
    for name in sorted(loaded):
        top=name.split(".")[0]
        if top not in DISTS: continue
        evidence=_file_evidence(name,loaded[name])
        third_party.setdefault(top,{"distribution":DISTS[top],"path":evidence["path"],"sha256":evidence["sha256"]})
    required_missing=[name for name in REQUIRED_MODULES if name not in third_party]
    if required_missing: raise Refusal("RUNTIME_MODULE_PATH_MISSING:"+",".join(required_missing))
    local=[]
    for name,obj in sorted(loaded.items()):
        raw=getattr(obj,"__file__",None)
        if not isinstance(raw,str): continue
        path=Path(raw)
        try: real=path.resolve()
        except OSError: continue
        if root in real.parents and path.is_file(): local.append({"module":name,"path":str(real),"sha256":_sha(real)})
    return {"status":"IMPORT_ONLY_NOT_PERF_NOT_C4","module_name":module.__name__,"harness_entrypoint_called":False,"network_attempts":0,"required_runtime_modules":list(REQUIRED_MODULES),"lazy_signer_modules_observed":{name:(name in loaded) for name in LAZY_SIGNER_MODULES},"abi_observed":_abi(),"local_modules":local,"third_party_modules":third_party}

def probe_import(root=BUNDLE):
    # root argument exists only as an offline fixture seam; CLI accepts no paths.
    sys.dont_write_bytecode=True
    _guard_network()
    abi=_check_abi()
    root=Path(root); target=root/"perf_cursor.py"
    if target.is_symlink() or not target.is_file() or _sha(target)!=EXPECTED_PERF_SHA:
        raise Refusal("PERF_MODULE_BINDING")
    spec=importlib.util.spec_from_file_location("t677_perf_cursor_import_only",target)
    if spec is None or spec.loader is None: raise Refusal("IMPORT_SPEC")
    module=importlib.util.module_from_spec(spec); sys.modules[spec.name]=module
    spec.loader.exec_module(module)  # import only; never call module.main/run
    result=verify_loaded(module,root,sys.modules)
    result["interpreter"]=INTERPRETER; result["abi"]=abi; result["bytecode_writes"]=False
    print(json.dumps(result,sort_keys=True))
    return result

def main():
    if sys.executable != INTERPRETER: raise Refusal("INTERPRETER_PATH_MISMATCH")
    _check_abi()
    probe_import(BUNDLE)
    return 0

if __name__=="__main__": raise SystemExit(main())
