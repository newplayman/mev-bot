import sys; sys.path.insert(0,'.')
from t1r_util import *
from Crypto.Hash import keccak
def k(b): return '0x'+keccak.new(digest_bits=256,data=b).hexdigest()
T={'MORPHO':MORPHO,'USDG':'0x5fc5360D0400a0Fd4f2af552ADD042D716f1d168','WWSNET':'0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA','WSNET':'0xb773ec2C326B7f98a5a83fc098825492F020a4c7','NET':'0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf','STAKING':'0xB078cc304A0B264C5F3680DC0488954ACcd02E87','PAIR':'0x59F95461E68e0c77605299791E1449f175165B54','FACTORY':'0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f','ORACLE':'0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16','IRM':'0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1'}
SLOTS={'impl1967':'0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc','admin1967':'0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103','beacon1967':'0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50'}
SEL={'owner':'0x8da5cb5b','paused':'0x5c975abb','admin':'0xf851a440','implementation':'0x5c60da1b','getOwner':'0x893d20e8'}
blocks={'ref_prev_83906332':83906332,'codex_frozen_90245994':90245994,'freeze':FZ}
out={}
for bn,b in blocks.items():
    out[bn]={}
    for n,a in T.items():
        code=call('eth_getCode',[a,hex(b)],'gate_code')
        r={'codehash':k(bytes.fromhex(code[2:])),'code_len':(len(code)-2)//2}
        for sn,s in SLOTS.items():
            v=call('eth_getStorageAt',[a,s,hex(b)],'gate_slot'); r[sn]=v if int(v,16) else '0'
        for sn,sel in SEL.items():
            x=ecs(a,sel,b,'gate_sel'); r[sn]=None if x is None else ('0x'+x[-40:] if sn!='paused' else int(x,16))
        out[bn][n]=r
    print(bn,'done',count(),flush=True)
# identity hash (abi.encode of bytes32[10] == concat)
order=['MORPHO','USDG','WWSNET','WSNET','NET','STAKING','PAIR','FACTORY','ORACLE','IRM']
for bn in out:
    out[bn]['_identity']=k(b''.join(bytes.fromhex(out[bn][n]['codehash'][2:]) for n in order))
json.dump(out,open('gates_drift.json','w'),indent=1)
for n in order:
    row=[out[b][n] for b in blocks]
    same=all(r['codehash']==row[0]['codehash'] and r['impl1967']==row[0]['impl1967'] and r['admin1967']==row[0]['admin1967'] for r in row)
    print(n, 'SAME' if same else 'DRIFT', row[2]['impl1967'][:20], row[2]['owner'], row[2]['paused'], row[2]['admin'])
print({b:out[b]['_identity'] for b in blocks})
