#!/usr/bin/env python3
"""Offline, reproducible Solidity compiler and deployed-bytecode audit for T009."""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, time
from pathlib import Path
from Crypto.Hash import keccak

SOURCES = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_weth_sources')
SUMMARY = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/nativeproof_keccak_actual1/sanitized_summary.json')
DEFAULT_OUT = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/compilerclosure_luna1')
DEFAULT_SOLC = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/compilerproof_agy3/solc-macosx-amd64-v0.8.16+commit.07a7930e')
LIST_URL = 'https://binaries.soliditylang.org/macosx-amd64/list.json'
SOLC_NAME = 'solc-macosx-amd64-v0.8.16+commit.07a7930e'
SOLC_SHA256 = '7d471cb9bae9a7f29c7ebf402f7e16fa8226b17ba9ab68a88ce107114479dc4d'
SOLC_KECCAK = '0xf3dd3636e7bca007430e091bcacc2dd9b9af72edb838a0e0d77de9610169f7c3'
SPEC = 'https://docs.soliditylang.org/en/v0.8.16/metadata.html'

def sha256(data: bytes) -> str: return hashlib.sha256(data).hexdigest()
def keccak256(data: bytes) -> str:
    h=keccak.new(digest_bits=256); h.update(data); return '0x'+h.hexdigest()
def flatten(x, path=''):
    out={}
    if isinstance(x,dict):
        for k,v in x.items(): out.update(flatten(v, path+'/'+str(k).replace('~','~0').replace('/','~1')))
    elif isinstance(x,list):
        for i,v in enumerate(x): out.update(flatten(v,path+'/'+str(i)))
    else: out[path or '/']=x
    return out

def cbor_decode(data: bytes):
    """Decode CBOR values needed for Solidity auxdata; fail closed on unsupported/truncated input."""
    def read_uint(ai, pos):
        if ai < 24: return ai,pos
        sizes={24:1,25:2,26:4,27:8}
        if ai not in sizes: raise ValueError('indefinite/reserved CBOR length')
        n=sizes[ai]
        if pos+n>len(data): raise ValueError('truncated CBOR integer')
        return int.from_bytes(data[pos:pos+n],'big'),pos+n
    def item(pos):
        if pos>=len(data): raise ValueError('truncated CBOR item')
        initial=data[pos]; pos+=1; major=initial>>5; ai=initial&31
        if major in (0,1):
            v,pos=read_uint(ai,pos); return (v if major==0 else -1-v),pos
        if major in (2,3):
            n,pos=read_uint(ai,pos)
            if pos+n>len(data): raise ValueError('truncated CBOR string')
            b=data[pos:pos+n]; pos+=n
            return (b if major==2 else b.decode('utf-8')),pos
        if major==4:
            n,pos=read_uint(ai,pos); a=[]
            for _ in range(n): v,pos=item(pos); a.append(v)
            return a,pos
        if major==5:
            n,pos=read_uint(ai,pos); m={}
            for _ in range(n): k,pos=item(pos); v,pos=item(pos); m[k]=v
            return m,pos
        if major==6:
            tag,pos=read_uint(ai,pos); v,pos=item(pos); return {'tag':tag,'value':v},pos
        if major==7:
            if ai==20:return False,pos
            if ai==21:return True,pos
            if ai==22:return None,pos
            raise ValueError('unsupported CBOR simple/float value')
        raise ValueError('unsupported CBOR major type')
    value,end=item(0)
    if end != len(data): raise ValueError('trailing bytes inside CBOR payload')
    return value

def extract_auxdata(code: bytes):
    result={'parse_status':'Unknown','cbor_length_bytes':None,'cbor_start_offset':None,'logic_length_bytes':None,'metadata':None,'trailer_hex':None,'error':None}
    if len(code)<3: result['error']='bytecode too short for CBOR length trailer'; return result
    n=int.from_bytes(code[-2:],'big')
    if n==0 or n+2>len(code): result['error']='invalid CBOR length trailer'; return result
    start=len(code)-n-2; payload=code[start:-2]
    try: decoded=cbor_decode(payload)
    except Exception as exc: result['error']=str(exc); return result
    if not isinstance(decoded,dict): result['error']='CBOR auxdata is not a map'; return result
    allowed={'ipfs','bzzr0','bzzr1','solc','experimental'}
    if set(decoded)-allowed or not isinstance(decoded.get('solc'),bytes) or len(decoded['solc'])!=3:
        result['error']='unsupported Solidity auxdata map shape'; return result
    if not any(isinstance(decoded.get(k),bytes) and len(decoded[k])==34 for k in ('ipfs','bzzr0','bzzr1')):
        result['error']='unsupported or missing Solidity metadata hash'; return result
    if 'experimental' in decoded and not isinstance(decoded['experimental'],bool):
        result['error']='unsupported experimental flag type'; return result
    json_metadata={k:(v.hex() if isinstance(v,bytes) else v) for k,v in decoded.items()}
    result.update({'parse_status':'parsed','cbor_length_bytes':n+2,'cbor_start_offset':start,'logic_length_bytes':start,'metadata':json_metadata,'trailer_hex':code[-min(11,n+2):].hex()})
    return result

def analyze(raw: bytes, compiled: bytes, refs=None):
    degenerate=(not raw or not compiled)
    min_len=min(len(raw),len(compiled)); offsets=[i for i in range(min_len) if raw[i]!=compiled[i]]
    length_delta=len(compiled)-len(raw)
    aux_raw=extract_auxdata(raw); aux_comp=extract_auxdata(compiled)
    parseable=aux_raw['parse_status']=='parsed' and aux_comp['parse_status']=='parsed'
    if parseable:
        lr=aux_raw['logic_length_bytes']; lc=aux_comp['logic_length_bytes']
        logic_match=lr==lc and raw[:lr]==compiled[:lc]
        metadata_raw=aux_raw['metadata']; metadata_comp=aux_comp['metadata']
        digest_r=metadata_raw.get('ipfs') if isinstance(metadata_raw,dict) else None
        digest_c=metadata_comp.get('ipfs') if isinstance(metadata_comp,dict) else None
        digest_match=(digest_r==digest_c)
    else:
        logic_match=None; digest_r=None; digest_c=None; digest_match=None
    if degenerate: verdict='DEGENERATE'
    elif raw==compiled: verdict='EXACT_BYTE_IDENTICAL'
    elif parseable and logic_match and not digest_match: verdict='LOGIC_BYTES_IDENTICAL_CBOR_METADATA_DIFF'
    else: verdict='BYTECODE_DIFF'
    return {'degenerate':degenerate,'raw_bytes':len(raw),'compiled_bytes':len(compiled),'length_delta_compiled_minus_raw':length_delta,
      'compared_bytes':min_len,'equal_bytes_in_overlap':min_len-len(offsets),'diff_bytes_in_overlap':len(offsets),'length_only_extra_bytes':abs(length_delta),
      'diff_offsets':offsets,'raw_sha256':sha256(raw),'compiled_sha256':sha256(compiled),'full_bytes_equal':raw==compiled,
      'raw_cbor':aux_raw,'compiled_cbor':aux_comp,'cbor_parseable_both':parseable,'logic_bytes_equal':logic_match,
      'raw_ipfs_value':digest_r.hex() if isinstance(digest_r,bytes) else digest_r,
      'compiled_ipfs_value':digest_c.hex() if isinstance(digest_c,bytes) else digest_c,'cbor_ipfs_equal':digest_match,
      'verdict':verdict,'references_present':bool(refs)}

def diff_metadata(stored, compiled):
    a,b=flatten(stored),flatten(compiled); keys=sorted(set(a)|set(b))
    diffs=[{'pointer':k,'stored':a.get(k),'compiled':b.get(k),'status':'same' if k in a and k in b and a[k]==b[k] else 'different'} for k in keys if not(k in a and k in b and a[k]==b[k])]
    return {'stored_pointer_count':len(a),'compiled_pointer_count':len(b),'identical_pointer_count':len(keys)-len(diffs),'differing_pointer_count':len(diffs),'differences':diffs,'fields_equal':not diffs}

def compiler_verify(solc: Path, list_file: Path):
    listing=json.loads(list_file.read_text()); entry=next((x for x in listing.get('builds',[]) if x.get('path')==SOLC_NAME),None)
    if entry is None: raise ValueError(f'official list.json has no build {SOLC_NAME}')
    raw=solc.read_bytes(); actual_sha=sha256(raw); actual_keccak=keccak256(raw)
    expected_sha=str(entry.get('sha256','')).lower().removeprefix('0x'); expected_keccak=str(entry.get('keccak256','')).lower()
    run=subprocess.run([str(solc),'--version'],capture_output=True,text=True,check=False)
    return {'source_url':LIST_URL,'list_json_path':str(list_file),'list_json_sha256':sha256(list_file.read_bytes()),'list_entry':entry,
      'compiler_path':str(solc),'compiler_bytes':len(raw),'compiler_sha256':actual_sha,'compiler_keccak256':actual_keccak,
      'list_sha256_matches':actual_sha==expected_sha,'list_keccak256_matches':actual_keccak.lower()==expected_keccak,
      'pinned_sha256_matches':actual_sha==SOLC_SHA256,'pinned_keccak256_matches':actual_keccak.lower()==SOLC_KECCAK,
      'version_exit':run.returncode,'version_stdout':run.stdout.strip(),'version_stderr':run.stderr.strip(),
      'verified':(actual_sha==expected_sha and actual_keccak.lower()==expected_keccak and actual_sha==SOLC_SHA256 and run.returncode==0 and '0.8.16+commit.07a7930e' in run.stdout)}

def compile_target(name, response_file: Path, solc: Path, out: Path):
    response=json.loads(response_file.read_text()); std=response['stdJsonInput']; inp={'language':std.get('language','Solidity'),'sources':std['sources'],'settings':dict(std['settings'])}
    inp['settings']['outputSelection']={'*':{'*':['metadata','evm.deployedBytecode']}}
    inbytes=json.dumps(inp,indent=2).encode(); input_path=out/f'{name}_standard_input.json'; raw_path=out/f'{name}_compile.rawstdout.json'; log_path=out/f'{name}_compile.stdout.txt'; parsed_path=out/f'{name}_compile.stdout.json'
    for p in (input_path,raw_path,log_path,parsed_path):
        if p.exists(): raise FileExistsError(f'refusing to overwrite {p}')
    input_path.write_bytes(inbytes); t=time.monotonic(); proc=subprocess.run([str(solc),'--standard-json'],input=inbytes,capture_output=True,check=False); elapsed=time.monotonic()-t
    raw_path.write_bytes(proc.stdout); text=proc.stdout.decode('utf-8',errors='replace'); (out/f'{name}_compile.stderr.txt').write_bytes(proc.stderr)
    try: parsed=json.loads(text)
    except Exception as exc: raise RuntimeError(f'{name} compiler stdout is not JSON: {exc}')
    parsed_path.write_text(json.dumps(parsed,indent=2)+'\n'); log_path.write_text(f'COMMAND: {solc} --standard-json\nEXIT: {proc.returncode}\nELAPSED_SECONDS: {elapsed:.6f}\nSTDIN_BYTES: {len(inbytes)}\nSTDOUT_BYTES: {len(proc.stdout)}\nSTDERR_BYTES: {len(proc.stderr)}\n')
    contracts=parsed.get('contracts',{}); wanted='TransparentUpgradeableProxy' if name=='proxy' else 'aeWETH'; found=[c for values in contracts.values() for cn,c in values.items() if cn==wanted]
    if proc.returncode or parsed.get('errors') and any(e.get('severity')=='error' for e in parsed['errors']) or not found: raise RuntimeError(f'{name} compile failed: exit={proc.returncode}, contract_found={bool(found)}')
    c=found[0]; deployed=c['evm']['deployedBytecode']; code=bytes.fromhex(deployed['object'].removeprefix('0x'))
    # source closure checks use actual content hashes against metadata source hashes
    src_meta=response.get('metadata',{}).get('sources',{}); checks=[]
    for path,src in sorted(std['sources'].items()):
        digest=keccak256(src['content'].encode()); expected=src_meta.get(path,{}).get('keccak256'); checks.append({'path':path,'keccak256':digest,'metadata_keccak256':expected,'match':digest.lower()==str(expected).lower()})
    return {'exit':proc.returncode,'elapsed_seconds':elapsed,'stdin_bytes':len(inbytes),'stdout_bytes':len(proc.stdout),'stderr_bytes':len(proc.stderr),'errors':sum(e.get('severity')=='error' for e in parsed.get('errors',[])),'warnings':sum(e.get('severity')=='warning' for e in parsed.get('errors',[])),'contract':wanted,'deployed_bytes':len(code),'deployed_hex':code.hex(),'metadata':c.get('metadata'),'immutable_references':deployed.get('immutableReferences',{}),'link_references':deployed.get('linkReferences',{}),'source_checks':checks,'source_hash_mismatch_count':sum(not x['match'] for x in checks),'raw_stdout_sha256':sha256(proc.stdout)}

def report_text(compiler, proxy, impl, metadata, diffs, provenance):
    lines=['# T009 离线编译器与字节码复核','',f'- 执行结论由实际数据生成；源码 commit: `{provenance["commit"]}`；clean: `{provenance["clean"]}`。',
      f'- 官方 `list.json`：`{compiler["source_url"]}`；本地原件 `{compiler["list_json_path"]}`；SHA256 `{compiler["list_json_sha256"]}`；解析出的目标 entry 与 compiler 实测摘要匹配：`{compiler["verified"]}`。',
      f'- solc 运行 exit `{compiler["version_exit"]}`；版本输出 `{compiler["version_stdout"]}`；SHA256 `{compiler["compiler_sha256"]}`；Keccak256 `{compiler["compiler_keccak256"]}`。',
      f'- Proxy 编译 exit `{proxy["exit"]}`，errors `{proxy["errors"]}`，deployed bytes `{proxy["deployed_bytes"]}`，raw stdout SHA256 `{proxy["raw_stdout_sha256"]}`。',
      f'- Implementation 编译 exit `{impl["exit"]}`，errors `{impl["errors"]}`，deployed bytes `{impl["deployed_bytes"]}`，raw stdout SHA256 `{impl["raw_stdout_sha256"]}`。','',
      '## 字节码比较','']
    for label,d in [('Proxy',diffs['proxy']),('Implementation',diffs['implementation'])]:
        lines += [f'### {label}',f'- 判据：`{d["verdict"]}`；退化：`{d["degenerate"]}`。',f'- 全量长度 raw/compiled：`{d["raw_bytes"]}` / `{d["compiled_bytes"]}`；差值：`{d["length_delta_compiled_minus_raw"]}`。',f'- 重叠区比较 `{d["compared_bytes"]}` bytes，相同 `{d["equal_bytes_in_overlap"]}`，不同 `{d["diff_bytes_in_overlap"]}`；全量相等：`{d["full_bytes_equal"]}`。',f'- CBOR 可解析两侧：`{d["cbor_parseable_both"]}`；raw/compiled CBOR 长度：`{d["raw_cbor"]["cbor_length_bytes"]}` / `{d["compiled_cbor"]["cbor_length_bytes"]}`；逻辑区长度 raw/compiled：`{d["raw_cbor"]["logic_length_bytes"]}` / `{d["compiled_cbor"]["logic_length_bytes"]}`；逻辑字节相等：`{d["logic_bytes_equal"]}`。',f'- IPFS CBOR 值相同：`{d["cbor_ipfs_equal"]}`；不同偏移计数：`{len(d["diff_offsets"])}`。','']
    lines += ['## Metadata 与因果','',f'- Proxy metadata differing pointers: `{metadata["proxy"]["differing_pointer_count"]}`；implementation: `{metadata["implementation"]["differing_pointer_count"]}`。',f'- Implementation 字段相同且 CBOR digest 相同：`{metadata["implementation"]["fields_equal"] and diffs["implementation"]["cbor_ipfs_equal"]}`。',
      f'- 差异原因判据：`{metadata["implementation_cause"]}`。此值由 metadata pointer 差异、CBOR digest 对比及输入中明文 deployment metadata 的存在性计算。',
      '- 空编译码/原始码导致的判据退化标记为 `DEGENERATE`，应从总体判定中排除。',
      '- 编译字节一致性不证明兑付、管理员状态、现金流或净 EV。','',
      '## 源码闭包','',f'- Proxy source hash mismatch count: `{proxy["source_hash_mismatch_count"]}`；implementation: `{impl["source_hash_mismatch_count"]}`。','',
      '## 复现边界','',f'- 编译器：`{compiler["compiler_path"]}`（复用已存在 native solc；本次未复制编译器）。',f'- list 原件 URL：`{compiler["source_url"]}`；SHA256 `{compiler["list_json_sha256"]}`。',
      '- 运行范围：Mac 本地离线编译与文件审计；无 SSH、RPC、部署、签名或资金操作。','']
    return '\n'.join(lines)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--output-dir',type=Path,default=DEFAULT_OUT); ap.add_argument('--solc',type=Path,default=DEFAULT_SOLC); ap.add_argument('--list-json',type=Path,default=None); ap.add_argument('--sources-dir',type=Path,default=SOURCES); ap.add_argument('--summary',type=Path,default=SUMMARY); args=ap.parse_args()
    out=args.output_dir.resolve(); out.mkdir(parents=True,exist_ok=True); list_file=(args.list_json or out/'solc_list.json').resolve()
    if not list_file.is_file(): raise FileNotFoundError(f'missing official list.json: {list_file}; fetch only from {LIST_URL}')
    if not args.solc.is_file(): raise FileNotFoundError(args.solc)
    compiler=compiler_verify(args.solc.resolve(),list_file); (out/'compiler_verification.json').write_text(json.dumps(compiler,indent=2)+'\n')
    if not compiler['verified']: raise RuntimeError('official compiler provenance verification failed')
    proxy=compile_target('proxy',args.sources_dir/'sourcify_response.json',args.solc.resolve(),out)
    impl=compile_target('implementation',args.sources_dir/'implementation_sourcify_response.json',args.solc.resolve(),out)
    responses={'proxy':json.loads((args.sources_dir/'sourcify_response.json').read_text()),'implementation':json.loads((args.sources_dir/'implementation_sourcify_response.json').read_text())}
    summary=json.loads(args.summary.read_text()); records=summary.get('records',[])
    code_by_addr={r.get('address','').lower():r for r in records if r.get('method')=='eth_getCode' and isinstance(r.get('address'),str)}
    rawcodes={}
    for k,addr in [('proxy','0x0bd7d308f8e1639fab988df18a8011f41eacad73'),('implementation','0xc6b81b429797e0f555440b70cd99e032d7ae947e')]:
        rawcodes[k]=bytes.fromhex(responses[k]['runtimeBytecode']['onchainBytecode'].removeprefix('0x'))
    diffs={'proxy':analyze(rawcodes['proxy'],bytes.fromhex(proxy['deployed_hex']),proxy['immutable_references']),'implementation':analyze(rawcodes['implementation'],bytes.fromhex(impl['deployed_hex']),impl['immutable_references'])}
    metadata={}
    for k,build in [('proxy',proxy),('implementation',impl)]:
        stored=responses[k].get('metadata',{}); stored=json.loads(stored) if isinstance(stored,str) else stored
        compiled=json.loads(build['metadata']) if build['metadata'] else {}
        md=diff_metadata(stored,compiled); metadata[k]=md
    impl_deployment_metadata=responses['implementation'].get('deploymentMetadata')
    if metadata['implementation']['differing_pointer_count']:
        metadata['implementation_cause']=f'METADATA_FIELDS_DIFFER(diff_pointers={metadata["implementation"]["differing_pointer_count"]})'
    elif diffs['implementation']['cbor_ipfs_equal'] is True:
        metadata['implementation_cause']='METADATA_AND_CBOR_MATCH'
    elif isinstance(impl_deployment_metadata,(str,dict)) and impl_deployment_metadata:
        metadata['implementation_cause']='DEPLOYMENT_METADATA_PRESENT_REQUIRES_FIELD_COMPARISON'
    else:
        metadata['implementation_cause']='Unknown'
        # no plaintext deployment metadata is present in these inputs; causation remains Unknown when digest differs
    (out/'bytecode_diff_analysis.json').write_text(json.dumps(diffs,indent=2)+'\n')
    (out/'metadata_pointer_diff_audit.json').write_text(json.dumps({'official_spec':SPEC,'proxy':metadata['proxy'],'implementation':metadata['implementation'],'deployment_metadata_evidence_present':bool(impl_deployment_metadata),'implementation_cause':metadata['implementation_cause']},indent=2)+'\n')
    commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(); clean=not subprocess.check_output(['git','status','--porcelain'],text=True).strip()
    provenance={'commit':commit,'clean':clean}
    (out/'REPORT.md').write_text(report_text(compiler,proxy,impl,metadata,diffs,provenance))
    script_out=out/'t009_compiler_proof.py'
    if script_out.exists(): raise FileExistsError(f'refusing to overwrite {script_out}')
    script_out.write_bytes(Path(__file__).read_bytes())
    filemap={}
    for p in sorted(out.iterdir()):
        if p.is_file() and p.name not in {'delivery.json','SHA256SUMS'}: filemap[p.name]={'bytes':p.stat().st_size,'sha256':sha256(p.read_bytes())}
    (out/'SHA256SUMS').write_text(''.join(f'{v["sha256"]}  {k}\n' for k,v in sorted(filemap.items())))
    delivery={'status':'COMPLETE','provenance':provenance,'compiler':compiler,'compilation':{'proxy':{k:proxy[k] for k in ['exit','errors','warnings','deployed_bytes','stdout_bytes','raw_stdout_sha256','source_hash_mismatch_count']},'implementation':{k:impl[k] for k in ['exit','errors','warnings','deployed_bytes','stdout_bytes','raw_stdout_sha256','source_hash_mismatch_count']}},'verdicts':{k:v['verdict'] for k,v in diffs.items()},'net_ev':'Unknown; not measured or certified','files':filemap}
    (out/'delivery.json').write_text(json.dumps(delivery,indent=2)+'\n')
    print(f'COMPLETE output={out} compiler_verified={compiler["verified"]} proxy={diffs["proxy"]["verdict"]} implementation={diffs["implementation"]["verdict"]} commit={commit} clean={clean}')
if __name__=='__main__':
    try: main()
    except Exception as exc: print(f'ERROR: {type(exc).__name__}: {exc}',file=sys.stderr); sys.exit(1)
