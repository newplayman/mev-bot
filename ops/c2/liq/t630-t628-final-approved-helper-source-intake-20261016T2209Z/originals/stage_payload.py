#!/usr/bin/env python3
"""Offline by default. Explicit future stage only; never invokes collector or bootstrap."""
import argparse, hashlib, json, os, pathlib, re, stat, tarfile, sys
DATA2=pathlib.Path('/data2')
DEST=pathlib.Path('/data2/liq-t600-source143-trace-20261016T204000Z')
EXPECTED_TAR_SHA256='ba10bf7ee3be188ceadae293400ee5c5594ff5c85411ca95188a1bb90a58c10b'
EXPECTED_MANIFEST_SHA256='9b3b776dadaa1807369aba140e54e47a4c891111144a514760e592a2b0b58655'
EXPECTED_FILES={
    'collector_t618.py': {'bytes': 23346, 'sha256': 'a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32'},
    'request-package/REQUEST-INDEX.json': {'bytes': 10348, 'sha256': 'ae2810ae581161032f6fa99f3b4af4c4964cf55db1db2e1688b19cf81f293d50'},
    'request-package/requests/01-health-chain.json': {'bytes': 63, 'sha256': '3d50ecee762ecf8661eb835d5740e9fde4af3c718599faf00563b4126f550b18'},
    'request-package/requests/02-health-latest.json': {'bytes': 86, 'sha256': 'a33377648bf8c9c0d1ef82225699d77d80581f620680ec1fdf1e12b7568c6950'},
    'request-package/requests/03-health-sync.json': {'bytes': 63, 'sha256': '761026e9c953d02225a0758e7e3e526931740a5ef77d30d79b7561a573e9d2e0'},
    'request-package/requests/04-N-header-before.json': {'bytes': 89, 'sha256': 'c7c4024bc6652db97993ff21a3f1a6dcd962886dd9d5ce7f1323bed8b46e0842'},
    'request-package/requests/05-N-executor-code.json': {'bytes': 119, 'sha256': '446afa2f27306884d12ef5756eb526312445ff6ac3ba5f030dd4515b74c73797'},
    'request-package/requests/06-N-token1-code.json': {'bytes': 119, 'sha256': '2425e90e0b25fb8b11452bce6b5b3d316cb777ac2aba003a7d699c0de3550431'},
    'request-package/requests/07-N-token2-code.json': {'bytes': 119, 'sha256': '94fe8dde3f0336dd9618f9044c1fde2589bac85d727e5017ab589c250ac36630'},
    'request-package/requests/08-N-token3-code.json': {'bytes': 119, 'sha256': 'dc765cc0143a63b84a0fc9a03f09bca4d1e98f44fd42df4d9bbd294ffbecd3ec'},
    'request-package/requests/09-N-pool1-code.json': {'bytes': 119, 'sha256': '6540543b6d739d6a5a1a7b80fe3c8e790df063daf7cf63b5d1c8d285d979f45d'},
    'request-package/requests/10-N-pool2-code.json': {'bytes': 119, 'sha256': 'cbd151421bd7db03de718e6115a2bab5972e985c9ff66e502ce12688d81bdc0b'},
    'request-package/requests/11-N-pool3-code.json': {'bytes': 119, 'sha256': '7769ff4cd75de664d2b36ec38b0ebbcf27f9309f6504b6fcdc68c2cfed5b59d4'},
    'request-package/requests/12-N-address1-implementation-slot.json': {'bytes': 193, 'sha256': 'a68f9e9ae879568f39a92916fb1df8a4ab4d4882825806089acc4b1e14d67925'},
    'request-package/requests/13-N-address2-implementation-slot.json': {'bytes': 193, 'sha256': '6ee6c9a0b0545527b6bb25373c8f7875dcafa4783210a836b27ce6b4913e7b36'},
    'request-package/requests/14-N-address3-implementation-slot.json': {'bytes': 193, 'sha256': '6b0d5e552149def3844fd7da7ba7950beed971b0f9fa1529dfe06be8247c22b7'},
    'request-package/requests/15-N-address4-implementation-slot.json': {'bytes': 193, 'sha256': 'fd9e6b4d0acb1394baaa7cf032dfb31748927c8b55113ebd7c3230456d85c9af'},
    'request-package/requests/16-N-address5-implementation-slot.json': {'bytes': 193, 'sha256': 'e31f89ca64145da9d6b064e8d589ead9af827292a325c8aa1e64a1daab513879'},
    'request-package/requests/17-N-address6-implementation-slot.json': {'bytes': 193, 'sha256': 'fd7799ed8a85c2359fa4a50fb967a884112c7d98e79b97dab547dfa24c217d68'},
    'request-package/requests/18-N-address1-beacon-slot.json': {'bytes': 193, 'sha256': 'ca22a94312f3c1534425fdcae69c69ff42b2cb5ecbc71ae3075616375fc91a78'},
    'request-package/requests/19-N-address2-beacon-slot.json': {'bytes': 193, 'sha256': '9764e21176dd5b2bfffb2dc86b57dfc868ea957e7148057a4250df4abb73d235'},
    'request-package/requests/20-N-address3-beacon-slot.json': {'bytes': 193, 'sha256': '6cad9a98698a177109ae81447ce48e6d653c9617e85849496a85b0a622af6159'},
    'request-package/requests/21-N-address4-beacon-slot.json': {'bytes': 193, 'sha256': '2174661e0310a45481b5e41ea8a11e9bdfd5016b6ad8abdd591061f5595095f9'},
    'request-package/requests/22-N-address5-beacon-slot.json': {'bytes': 193, 'sha256': '19388c137c7e81b10b48640da7ec8c9713ec7f53bb678e548898a4c159fab51b'},
    'request-package/requests/23-N-address6-beacon-slot.json': {'bytes': 193, 'sha256': 'e3aae3e80667176750601b22ee70b2e5a84d985f657e13aa62d192943bab4226'},
    'request-package/requests/24-N-known-historical-implementation1-code.json': {'bytes': 119, 'sha256': '391c500539c50037ec31c6c84d47ead84737fe429ffd61865de5b54dfd7fb5a4'},
    'request-package/requests/25-N-known-historical-implementation2-code.json': {'bytes': 119, 'sha256': 'f5dfb1198fd60b51d4ec7ea686a969273523bb20bbb43c25c56ceb7f76486810'},
    'request-package/requests/26-source143-original-final-callTracer.json': {'bytes': 2740, 'sha256': 'f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434'},
    'request-package/requests/27-N-header-after.json': {'bytes': 89, 'sha256': '0799b847a16e0a0b848f385de4fb2b3fb71831d0a61d9194a6f7f270c5963a93'},
}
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
    with tarfile.open(archive,'r:') as tf:
        members=tf.getmembers(); names=set()
        for x in members:
            if not x.isfile() or not safe_member(x.name) or x.name not in allow or x.name in names: raise RuntimeError('tar_member_type_path_or_allowlist_refused:'+x.name)
            names.add(x.name)
        if names!=set(allow): raise RuntimeError('tar_manifest_set_mismatch')
        for name,meta in allow.items():
            x=next(y for y in members if y.name==name); b=tf.extractfile(x).read()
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
