"""Local rate-limited read-only proxy: forge -> 127.0.0.1:PORT -> home archive node (single flight, >=0.25s spacing).
Only read methods are forwarded; anything that could write/sign is refused."""
import json, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, '.')
import t1r_rpc
ALLOW_PREFIX = ('eth_call', 'eth_getCode', 'eth_getStorageAt', 'eth_getBalance', 'eth_getTransactionCount', 'eth_getBlockBy', 'eth_getTransactionBy',
                'eth_getTransactionReceipt', 'eth_chainId', 'eth_blockNumber', 'eth_getLogs', 'eth_gasPrice', 'eth_estimateGas', 'net_version',
                'eth_getProof', 'eth_feeHistory', 'eth_maxPriorityFeePerGas', 'web3_clientVersion', 'eth_getBlockReceipts', 'debug_traceTransaction', 'eth_syncing')
def one(req):
    m = req.get('method', '')
    if not m.startswith(ALLOW_PREFIX):
        return {'jsonrpc': '2.0', 'id': req.get('id'), 'error': {'code': -32601, 'message': 'method not allowed by T1R proxy: ' + m}}
    r = t1r_rpc.rpc(m, req.get('params', []), 'forge_proxy', log=False)
    if 'transport_error' in r: return {'jsonrpc': '2.0', 'id': req.get('id'), 'error': {'code': -32000, 'message': r['transport_error']}}
    r['id'] = req.get('id'); return r
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('content-length', 0))))
        out = [one(b) for b in body] if isinstance(body, list) else one(body)
        data = json.dumps(out).encode()
        self.send_response(200); self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *a): pass
if __name__ == '__main__':
    port = int(sys.argv[1]); HTTPServer(('127.0.0.1', port), H).serve_forever()
