# 127.0.0.1-only read-only JSON-RPC stub (HTTP proxy style). Never serves eth_sendRawTransaction.
import json,sys,time,http.server
from pathlib import Path
CAND=Path(sys.argv[1]);PORT=int(sys.argv[2]);NONCE=int(sys.argv[3]);LOG=Path(sys.argv[4])
sys.path.insert(0,str(CAND));sys.dont_write_bytecode=True
import native_wei as nw,create_entrypoint as ce,early_smoke as es
RUNTIME=(CAND/'runtime.bin').read_bytes()
CONTRACT='0x1111111111111111111111111111111111111111';HASH='0x'+'ab'*32;N=100;BF=100_000_000
BAL=2_000_000_000_000_000_000
def handle(m,p):
    if m=='eth_chainId':return hex(nw.CHAIN_ID),None
    if m=='eth_syncing':return False,None
    if m=='eth_getBlockByNumber':return {'number':hex(N),'hash':HASH,'baseFeePerGas':hex(BF),'timestamp':hex(int(time.time()))},None
    if m=='eth_blockNumber':return hex(N),None
    if m=='eth_getTransactionCount':return hex(NONCE),None
    if m=='eth_getBalance':return hex(BAL),None
    if m=='eth_getCode':return '0x'+RUNTIME.hex(),None
    if m=='eth_getStorageAt':return hex(1 if p[1]=='0x2' else 0),None
    if m=='eth_call':
        tx=p[0];data=tx.get('data','');to=tx.get('to','').lower()
        if to==CONTRACT:
            if data[:10]=='0x8da5cb5b':return '0x'+'0'*24+nw.EOA[2:].lower(),None
            if data[:10]=='0xe30c3978':return '0x'+'0'*64,None
            if data[:10]=='0xdc4c90d3':return '0x'+'0'*24+ce.PM[2:].lower(),None
        if to==es.NODE_INTERFACE.lower():return '0x'+(1000).to_bytes(32,'big').hex()+BF.to_bytes(32,'big').hex()+(1).to_bytes(32,'big').hex(),None
        return '0x'+(777).to_bytes(32,'big').hex(),None
    if m=='eth_estimateGas':return None,{'code':3,'message':'execution reverted: BAD_LEG_COUNT'}
    if m=='eth_simulateV1':return [{'calls':[{'status':'0x0','logs':[],'gasUsed':hex(32767),'error':{'code':3,'message':'execution reverted: BAD_LEG_COUNT'}}]}],None
    return None,{'code':-32601,'message':'stub-unsupported '+m}
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        b=self.rfile.read(int(self.headers['Content-Length']));r=json.loads(b)
        if r['method']=='eth_sendRawTransaction':raise SystemExit('SEND ATTEMPTED')
        res,err=handle(r['method'],r['params'])
        out={'jsonrpc':'2.0','id':r['id']};
        if err:out['error']=err
        else:out['result']=res
        with open(LOG,'a') as f:f.write(json.dumps({'method':r['method'],'target':self.path,'client':self.client_address[0]})+'\n')
        d=json.dumps(out).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(d)));self.end_headers();self.wfile.write(d)
    def log_message(self,*a):pass
http.server.ThreadingHTTPServer(('127.0.0.1',PORT),H).serve_forever()
