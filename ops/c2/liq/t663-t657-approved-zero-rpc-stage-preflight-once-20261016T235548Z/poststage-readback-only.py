import os,stat,fcntl,hashlib,json
ROOT="/data2/liq-t640-prepared-20261016T225217Z"
EXPECTED={'ACTUAL-REQUESTS.json': {'bytes': 3052, 'sha256': '2a67aab27a11b49f67241ddba285cd4f6da7a03e3afbef5a9a5eb54e748d5c42'}, 'APPROVAL-CONTRACT-UNAPPROVED.json': {'bytes': 3936, 'sha256': '5ec5e31e5ad31ace8cac605424889536d0ffce719b795a2da238a5333752f875'}, 'PACKAGE-MANIFEST.json': {'bytes': 5383, 'sha256': 'edfdcb4051a64480deccbe0fce81cd92970beb34a1b291c8f01b9f108cc13ff1'}, 'README-PACKAGE.txt': {'bytes': 514, 'sha256': '98333d4ebc479082f4c4dd600928e6d7d56d8e221d8799baf679f7e363b9ff2a'}, 'REQUEST-INDEX.json': {'bytes': 1498, 'sha256': '0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2'}, 'SOURCE-MAP.json': {'bytes': 8132, 'sha256': '4a61c653b44cfe0a04f116ef0e8224b3ee974689aecaaf5f02ad09d0843deb23'}, 'actual-requests/6310-eth_chainId.json': {'bytes': 62, 'sha256': '197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a'}, 'actual-requests/6311-eth_getBlockByNumber.json': {'bytes': 85, 'sha256': 'b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f'}, 'actual-requests/6312-eth_syncing.json': {'bytes': 62, 'sha256': '1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937'}, 'actual-requests/6313-debug_traceCall.json': {'bytes': 20707, 'sha256': 'fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10'}, 'actual-requests/6314-eth_getBlockByNumber.json': {'bytes': 88, 'sha256': 'c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45'}, 'inputs/T1K-DIRECTED-NOTES.txt': {'bytes': 2621, 'sha256': '9b60209cfa9082dcc54884b1db7f6f13ae07b53698f04c24e67f7e9c88939e7a'}, 'inputs/T629-FINAL-STATE.json': {'bytes': 950, 'sha256': '74d0b338441995435305b8bddf50f96cd9146a769c48850f04f18cece4a32d3f'}, 'inputs/T629-preflight-argv.json': {'bytes': 814, 'sha256': '456218aa09ad611bd459cc96a97b88b4307930285c95129e14befc94e92ffe72'}, 'inputs/T629-preflight-stdout.raw': {'bytes': 937, 'sha256': '30e46cb0e1ab406a039f2dced2af2c3d611ce399950f6b7243ed204fb8e04f57'}, 'inputs/baseline-source-pin.json': {'bytes': 705, 'sha256': 'ea0e6712bfc37c5949a9b4acc61b5aa61590674e41620d6fb1a27d6093c723c7'}, 'inputs/bootstrap_first_init.py.txt': {'bytes': 6703, 'sha256': 'cd7c71c869a0a9b11d7c282baa984e472a27d25c8f4d8fc1eca4e23c68ff9472'}, 'inputs/carry.jsonl': {'bytes': 27772, 'sha256': 'aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f'}, 'inputs/original-request.json': {'bytes': 2740, 'sha256': 'f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434'}, 'inputs/original-response.json': {'bytes': 30592, 'sha256': '914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631'}, 'inputs/proof.json': {'bytes': 1082, 'sha256': '78926496025887c4691c61f5e1a8c9126889d8b1cfab9b3f3511b39788cfd654'}, 'remaining5_reader.py': {'bytes': 38885, 'sha256': '1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee'}, 'requests/6310-eth_chainId.json': {'bytes': 62, 'sha256': '197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a'}, 'requests/6311-eth_getBlockByNumber.json': {'bytes': 85, 'sha256': 'b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f'}, 'requests/6312-eth_syncing.json': {'bytes': 62, 'sha256': '1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937'}, 'requests/6313-debug_traceCall.json': {'bytes': 18938, 'sha256': 'c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02'}, 'requests/6314-eth_getBlockByNumber.json': {'bytes': 88, 'sha256': 'c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45'}, 'test_remaining5.py': {'bytes': 50468, 'sha256': '003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8'}, 'token_storage_tracer.js': {'bytes': 17366, 'sha256': '6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f'}}
def read_file(p,cap):
 fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
 try:
  s=os.fstat(fd)
  if not stat.S_ISREG(s.st_mode) or s.st_size>cap: raise RuntimeError('not_regular_or_cap:'+p)
  b=b''
  while len(b)<s.st_size:
   z=os.read(fd,s.st_size-len(b))
   if not z:raise RuntimeError('partial_read:'+p)
   b+=z
  f=os.fstat(fd)
  if (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)!=(f.st_dev,f.st_ino,f.st_size,f.st_mtime_ns):raise RuntimeError('changed:'+p)
  return b
 finally:os.close(fd)
if os.path.islink(ROOT) or not os.path.isdir(ROOT):raise RuntimeError('stage_root_invalid')
rows=[]
for n,e in EXPECTED.items():
 p=ROOT+'/'+n
 parent=os.path.dirname(p)
 while parent!=ROOT:
  if os.path.islink(parent):raise RuntimeError('parent_symlink')
  parent=os.path.dirname(parent)
 b=read_file(p,e['bytes']); h=hashlib.sha256(b).hexdigest()
 if len(b)!=e['bytes'] or h!=e['sha256']:raise RuntimeError('member_diff:'+n)
 rows.append({'path':n,'bytes':len(b),'sha256':h})
lfd=os.open('/data2/liq-research-scope/carry.lock',os.O_RDONLY|os.O_NOFOLLOW)
try:
 if not stat.S_ISREG(os.fstat(lfd).st_mode):raise RuntimeError('lock_not_regular')
 fcntl.flock(lfd,fcntl.LOCK_SH|fcntl.LOCK_NB)
 b=read_file('/data2/liq-research-scope/carry.jsonl',1048576)
 h=hashlib.sha256(b).hexdigest()
 if h!='aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f':raise RuntimeError('carry_changed')
 if len(b.splitlines())!=55:raise RuntimeError('carry_rows_changed')
finally:os.close(lfd)
print(json.dumps({'status':'POST_STAGE_29_SHA_AND_SHARED_CARRY_UNCHANGED','members':rows,'carry_sha256':h,'carry_rows':55,'network_rpc_called':False},sort_keys=True))
