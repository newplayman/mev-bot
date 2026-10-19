import sys, json
sys.path.insert(0, '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/rh-atomic-arbitrage-expansion-91d583/reports/rhinc_t1r_20261019')
from t1r_rpc import *
W = json.load(open('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/rh-atomic-arbitrage-expansion-91d583/reports/rhinc_t1r_20261019/window.json'))
FZ = W['freeze_block']
MORPHO = '0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
def ec(to, data, blk=None, label=''):
    return call('eth_call', [{'to': to, 'data': data}, hex(blk if blk is not None else FZ)], label)
def ecs(to, data, blk=None, label=''):
    try: return ec(to, data, blk, label)
    except RpcError as e: return None
def words(r): return [r[2+i*64:2+(i+1)*64] for i in range((len(r)-2)//64)]
def addr(w): return '0x' + w[-40:]
def decstr(x):
    if x is None: return None
    try:
        b = bytes.fromhex(x[2:])
        if len(b) >= 64:
            n = int.from_bytes(b[32:64], 'big'); return b[64:64+n].decode(errors='replace')
        return b.rstrip(b'\0').decode(errors='replace')
    except Exception: return x[:30]
def tinfo(a, blk=None):
    o = {'address': a}
    for n, sel in [('name', '06fdde03'), ('symbol', '95d89b41'), ('decimals', '313ce567'), ('totalSupply', '18160ddd')]:
        r = ecs(a, '0x' + sel, blk)
        if r is None: o[n] = None
        elif n in ('decimals', 'totalSupply'): o[n] = int(r, 16) if len(r) > 2 else None
        else: o[n] = decstr(r)
    return o
def mparams(mid, blk=None):
    w = words(ec(MORPHO, '0x2c3c9157' + mid[2:], blk))
    return {'loan': addr(w[0]), 'coll': addr(w[1]), 'oracle': addr(w[2]), 'irm': addr(w[3]), 'lltv': int(w[4], 16)}
def mstate(mid, blk=None):
    w = words(ec(MORPHO, '0x5c60e39a' + mid[2:], blk))
    k = ['totalSupplyAssets', 'totalSupplyShares', 'totalBorrowAssets', 'totalBorrowShares', 'lastUpdate', 'fee']
    return {a: int(b, 16) for a, b in zip(k, w)}
