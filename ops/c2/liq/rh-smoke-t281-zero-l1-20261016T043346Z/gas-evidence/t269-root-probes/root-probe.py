import json,urllib.request,socket,time,hashlib
requests=[{'jsonrpc': '2.0', 'id': 1, 'method': 'eth_getBlockByNumber', 'params': ['0x555b482', False]}, {'jsonrpc': '2.0', 'id': 2, 'method': 'eth_call', 'params': [{'to': '0x00000000000000000000000000000000000000C8', 'data': '0x77d488a2000000000000000000000000fa63e26dcd9524fe7b55ff69b9bf13934f919abe000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000600000000000000000000000000000000000000000000000000000000000000104ac832dd5000000000000000000000000000000000000000000000000000000000000002000000000000000000000000000000000000000000000000000000000000000c00000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad730000000000000000000000000000000000000000000000000000000000000001000000000000000000000000000000000000000000000000000012309ce54000000000000000000000000000000000000000000000000000000000006ad134a3000000000000000000000000000000000000000000000000000000000555b483000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'}, '0x555b482']}, {'jsonrpc': '2.0', 'id': 3, 'method': 'eth_simulateV1', 'params': [{'blockStateCalls': [{'calls': [{'from': '0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A', 'to': '0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A', 'value': '0x0', 'data': '0x'}]}], 'validation': False}, '0x555b482']}]
old=socket.socket.connect
def guarded(self,address):
 if address not in [('127.0.0.1',8547)]:raise RuntimeError('SOCKET_NOT_WHITELISTED')
 return old(self,address)
socket.socket.connect=guarded
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));rows=[]
for request in requests:
 assert request['method'] in ['eth_getBlockByNumber','eth_call','eth_simulateV1']
 raw=json.dumps(request,separators=(',',':')).encode();req=urllib.request.Request('http://127.0.0.1:8547',data=raw,headers={'Content-Type':'application/json','User-Agent':'c2-liq-offline-gas-semantics/1'})
 started=time.monotonic_ns()
 with opener.open(req,timeout=15) as res:
  body=res.read(262145);assert len(body)<=262144
 rows.append({'request':request,'request_sha256':hashlib.sha256(raw).hexdigest(),'response':json.loads(body),'response_sha256':hashlib.sha256(body).hexdigest(),'response_raw_utf8':body.decode(),'elapsed_ns':time.monotonic_ns()-started})
 time.sleep(.5)
print(json.dumps({'endpoint':'family self-hosted 127.0.0.1:8547 via d3-111-claude','requests':len(rows),'maximum_rps':2,'socket_whitelist':[['127.0.0.1',8547]],'rows':rows,'signed':False,'sent_transaction':False},ensure_ascii=False,indent=2))
