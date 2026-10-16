#!/usr/bin/env python3
"""Offline by default. Explicit future stage only; never invokes collector or bootstrap."""
import argparse, hashlib, json, os, pathlib, re, stat, tarfile, sys
DATA2=pathlib.Path('/data2')
DEST=pathlib.Path('/data2/liq-t640-prepared-20261016T225217Z')
EXPECTED_TAR_SHA256='225dae434056f3a1533f8218184b5ece97e257a78946e2dd9d87b3f1947e76d6'
EXPECTED_MANIFEST_SHA256='edfdcb4051a64480deccbe0fce81cd92970beb34a1b291c8f01b9f108cc13ff1'
EXPECTED_FILES={'ACTUAL-REQUESTS.json': {'bytes': 3052, 'sha256': '2a67aab27a11b49f67241ddba285cd4f6da7a03e3afbef5a9a5eb54e748d5c42'}, 'APPROVAL-CONTRACT-UNAPPROVED.json': {'bytes': 3936, 'sha256': '5ec5e31e5ad31ace8cac605424889536d0ffce719b795a2da238a5333752f875'}, 'PACKAGE-MANIFEST.json': {'bytes': 5383, 'sha256': 'edfdcb4051a64480deccbe0fce81cd92970beb34a1b291c8f01b9f108cc13ff1'}, 'README-PACKAGE.txt': {'bytes': 514, 'sha256': '98333d4ebc479082f4c4dd600928e6d7d56d8e221d8799baf679f7e363b9ff2a'}, 'REQUEST-INDEX.json': {'bytes': 1498, 'sha256': '0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2'}, 'SOURCE-MAP.json': {'bytes': 8132, 'sha256': '4a61c653b44cfe0a04f116ef0e8224b3ee974689aecaaf5f02ad09d0843deb23'}, 'actual-requests/6310-eth_chainId.json': {'bytes': 62, 'sha256': '197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a'}, 'actual-requests/6311-eth_getBlockByNumber.json': {'bytes': 85, 'sha256': 'b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f'}, 'actual-requests/6312-eth_syncing.json': {'bytes': 62, 'sha256': '1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937'}, 'actual-requests/6313-debug_traceCall.json': {'bytes': 20707, 'sha256': 'fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10'}, 'actual-requests/6314-eth_getBlockByNumber.json': {'bytes': 88, 'sha256': 'c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45'}, 'inputs/T1K-DIRECTED-NOTES.txt': {'bytes': 2621, 'sha256': '9b60209cfa9082dcc54884b1db7f6f13ae07b53698f04c24e67f7e9c88939e7a'}, 'inputs/T629-FINAL-STATE.json': {'bytes': 950, 'sha256': '74d0b338441995435305b8bddf50f96cd9146a769c48850f04f18cece4a32d3f'}, 'inputs/T629-preflight-argv.json': {'bytes': 814, 'sha256': '456218aa09ad611bd459cc96a97b88b4307930285c95129e14befc94e92ffe72'}, 'inputs/T629-preflight-stdout.raw': {'bytes': 937, 'sha256': '30e46cb0e1ab406a039f2dced2af2c3d611ce399950f6b7243ed204fb8e04f57'}, 'inputs/baseline-source-pin.json': {'bytes': 705, 'sha256': 'ea0e6712bfc37c5949a9b4acc61b5aa61590674e41620d6fb1a27d6093c723c7'}, 'inputs/bootstrap_first_init.py.txt': {'bytes': 6703, 'sha256': 'cd7c71c869a0a9b11d7c282baa984e472a27d25c8f4d8fc1eca4e23c68ff9472'}, 'inputs/carry.jsonl': {'bytes': 27772, 'sha256': 'aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f'}, 'inputs/original-request.json': {'bytes': 2740, 'sha256': 'f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434'}, 'inputs/original-response.json': {'bytes': 30592, 'sha256': '914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631'}, 'inputs/proof.json': {'bytes': 1082, 'sha256': '78926496025887c4691c61f5e1a8c9126889d8b1cfab9b3f3511b39788cfd654'}, 'remaining5_reader.py': {'bytes': 38885, 'sha256': '1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee'}, 'requests/6310-eth_chainId.json': {'bytes': 62, 'sha256': '197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a'}, 'requests/6311-eth_getBlockByNumber.json': {'bytes': 85, 'sha256': 'b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f'}, 'requests/6312-eth_syncing.json': {'bytes': 62, 'sha256': '1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937'}, 'requests/6313-debug_traceCall.json': {'bytes': 18938, 'sha256': 'c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02'}, 'requests/6314-eth_getBlockByNumber.json': {'bytes': 88, 'sha256': 'c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45'}, 'test_remaining5.py': {'bytes': 50468, 'sha256': '003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8'}, 'token_storage_tracer.js': {'bytes': 17366, 'sha256': '6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f'}}
def sha(b): return hashlib.sha256(b).hexdigest()
def safe_member(n):
    q=pathlib.PurePosixPath(n)
    return bool(n) and not q.is_absolute() and all(x not in ('','..','.') for x in q.parts) and not re.match(r'^[A-Za-z]:',n)
def stage(archive,dest=DEST):
    ap=pathlib.Path(archive).absolute()
    if any(q.is_symlink() for q in ap.parents) or ap.is_symlink() or sha(ap.read_bytes())!=EXPECTED_TAR_SHA256: raise RuntimeError('tar_sha_or_parent_symlink_refused')
    if dest.exists() or dest.is_symlink(): raise RuntimeError('stage_destination_exists_refused')
    allow=EXPECTED_FILES
    verified={}
    with tarfile.open(archive,'r:gz') as tf:
        members=tf.getmembers(); names=set()
        for x in members:
            if not x.name.startswith('package/'): raise RuntimeError('tar_member_package_prefix_refused:'+x.name)
            relative=x.name[len('package/'):]
            if not x.isfile() or not safe_member(x.name) or not safe_member(relative) or relative not in allow or relative in names: raise RuntimeError('tar_member_type_path_or_allowlist_refused:'+x.name)
            names.add(relative)
        if names!=set(allow): raise RuntimeError('tar_manifest_set_mismatch')
        for name,meta in allow.items():
            x=next(y for y in members if y.name=='package/'+name); b=tf.extractfile(x).read()
            if len(b)!=meta['bytes'] or sha(b)!=meta['sha256']: raise RuntimeError('payload_sha_or_size_mismatch:'+name)
            verified[name]=b
    if DATA2.is_symlink() or not DATA2.is_dir(): raise RuntimeError('data2_parent_invalid')
    dest.mkdir(mode=0o700)
    if stat.S_IMODE(dest.stat().st_mode)!=0o700: raise RuntimeError('stage_directory_mode_wrong')
    for name,b in verified.items():
        out=dest/name; out.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.fchmod(fd,0o600)
        with os.fdopen(fd,'wb') as f: f.write(b); f.flush(); os.fsync(f.fileno())
    return {'members':len(allow),'destination':str(dest)}
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--stage-reviewed-tar',metavar='TAR'); a=ap.parse_args()
    if not a.stage_reviewed_tar: ap.print_help(); return 0
    try: print(json.dumps(stage(a.stage_reviewed_tar),sort_keys=True)); return 0
    except Exception as e: print('STOP:'+str(e),file=sys.stderr); return 2
if __name__=='__main__': raise SystemExit(main())
