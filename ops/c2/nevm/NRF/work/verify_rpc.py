#!/usr/bin/env python3
"""Read-only, sequential public-RPC probes; emits raw request/response evidence."""
import json, time, datetime, urllib.request, urllib.error, sys
CFG='/home/u00/mev-research/nevm/t106_nc/code_poly/tools/onchain_research/nc_rpc_pools.json'
VAULT='0xBA12222222228d8Ba445958a75a0704d566BF2C8'
MORPHO='0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb'
AAVE='0x794a61358D6845594F94dc1DB02A252b5b4814aD'
SELECTORS={'collector':'0xd2946c2b','fee':'0xd877845c','aave_premium':'0x074b2e43','morpho_domain':'0x3644e515','balance':'0x70a08231'}
TARGETS=[('137','poly'),('369','pulse'),('8453','base'),('5042','arc'),('999','hyper'),('143','monad')]
# JSON maps chain id to the top observed profit-token addresses, at most five per chain.
TOKENS={
  "137": [
    "0x0d500b1d8e8ef31e21c99d1db9a6444d3adf1270",
    "0xe261d618a959afffd53168cd07d12e37b26761db",
    "0xc2132d05d31c914a87c6611c10748aeb04b58e8f",
    "0x8f3cf7ad23cd3cadbd9735aff958023239c6a063",
    "0xe0aea583266584dafbb3f9c3211d5588c73fea8d"
  ],
  "369": [
    "0xa1077a294dde1b09bb078844df40758a5d0f9a27",
    "0xefd766ccb38eaf1dfd701853bfce31359239f305",
    "0x2b591e99afe9f32eaa6214f7b7629768c40eeb39",
    "0x15d38573d2feeb82e7ad5187ab8c1d52810b1f07",
    "0x6b175474e89094c44da98b954eedeac495271d0f"
  ],
  "8453": [
    "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
    "0x4200000000000000000000000000000000000006",
    "0x07b3d902783c3c12b077508c3b5c00113d1291d0",
    "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",
    "0xfde4c96c8593536e31f229ea8f37b2ada2699bb2"
  ],
  "5042": [
    "0xfffffffffffffffffffffffffffffffffffffffe",
    "0x3600000000000000000000000000000000000000",
    "0x171a4217b86a807a64eb94757db6849fb4bdbaa0",
    "0xece5ca8bf9220718e5727754026757512212cb3c",
    "0x128cc466b61f542da60c70e3aa11c10e19b84edb"
  ],
  "999": [
    "0x5555555555555555555555555555555555555555",
    "0xb8ce59fc3717ada4c02eadf9682a9e934f625ebb",
    "0xb88339cb7199b77e23db6e890353e22632ba630f",
    "0x9b498c3c8a0b8cd8ba1d9851d40d186f1872b44e",
    "0x27ec642013bcb3d80ca3706599d3cda04f6f4452"
  ],
  "143": [
    "0x3bd359c1119da7da1d913d1c4d2b7c461115433a",
    "0x754704bc059f8c67012fed69bc8a327a5aafb603",
    "0xee8c0e9f1bffb4eb878d8f15f368a02a35481242",
    "0x00000000efe302beaa2b3e6e1b18d08d69a9012a",
    "0x111111d2bf19e43c34263401e0cad979ed1cdb61"
  ]
}
cfg=json.load(open(CFG)); allout=[]
for cid,alias in TARGETS:
    ch=cfg['chains'][cid]; endpoints=ch['endpoints']; ep=endpoints[0]
    url=ep['url']; calls=[]; stopped=False
    def rpc(method,params):
        nonlocal_dummy=None
        nonlocal_vars=None
        global last_call
        if calls: time.sleep(max(0,1.0-(time.time()-last_call)))
        reqobj={'jsonrpc':'2.0','id':len(calls)+1,'method':method,'params':params}
        entry={'timestamp_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'chain_id':int(cid),'endpoint_alias':ep.get('alias'),'method':method,'params':params}
        try:
            req=urllib.request.Request(url,data=json.dumps(reqobj).encode(),headers={'Content-Type':'application/json','User-Agent':cfg.get('user_agent','nrf-readonly-verification')})
            with urllib.request.urlopen(req,timeout=20) as resp:
                body=resp.read().decode(errors='replace'); entry['http_status']=resp.status; entry['response']=json.loads(body)
                if resp.status in (403,429): entry['stop_chain']=True
        except urllib.error.HTTPError as e:
            body=e.read().decode(errors='replace'); entry.update(http_status=e.code,response_text=body[:1500])
            if e.code in (403,429): entry['stop_chain']=True
        except Exception as e: entry['error']=type(e).__name__+': '+str(e)
        calls.append(entry); last_call=time.time()
        return entry
    last_call=0
    def call(to,data): return rpc('eth_call',[{'to':to,'data':data},'latest'])
    def code(addr): return rpc('eth_getCode',[addr,'latest'])
    rpc('eth_chainId',[])
    if not calls[-1].get('stop_chain'):
        code(VAULT)
        if not calls[-1].get('stop_chain'):
            col=call(VAULT,SELECTORS['collector'])
            result=col.get('response',{}).get('result','')
            collector='0x'+result[-40:] if isinstance(result,str) and len(result)>=42 else None
            if collector:
                code(collector)
                if not calls[-1].get('stop_chain'): call(collector,SELECTORS['fee'])
            code(MORPHO)
            if not calls[-1].get('stop_chain'): call(MORPHO,SELECTORS['morpho_domain'])
            if cid=='137':
                code(AAVE)
                if not calls[-1].get('stop_chain'): call(AAVE,SELECTORS['aave_premium'])
            sources=[('balancer_vault',VAULT)]
            if cid in ('137','8453','999','143'): sources.append(('morpho_blue',MORPHO))
            if cid=='137': sources.append(('aave_v3_pool',AAVE))
            for token in TOKENS.get(cid,[]):
                for name,holder in sources:
                    if len(calls)>=40 or calls[-1].get('stop_chain'): break
                    data=SELECTORS['balance']+holder[2:].lower().rjust(64,'0')
                    call(token,data)
                if len(calls)>=40 or calls[-1].get('stop_chain'): break
    allout.append({'chain_id':int(cid),'chain_name':alias,'calls':calls,'stopped_403_429':bool(calls and calls[-1].get('stop_chain'))})
    print(json.dumps(allout[-1],separators=(',',':')),flush=True)
