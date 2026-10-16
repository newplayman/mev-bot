#!/usr/bin/env python3
"""READ-ONLY collector of raw archive-node evidence for the frozen RH daily-ledger bootstrap.

Two phases, strictly separated:
  collect   (network)  : talks ONLY to the home RH archive node (via a local ssh -L tunnel to
                         127.0.0.1:18547 -> d3-111-claude:127.0.0.1:8547). Whitelisted read methods only,
                         <=3 rps, <=2000 requests, one retry per request. Appends every attempt to requests.jsonl.
  assemble  (OFFLINE)  : builds daily-rebuild-input.json / daily-bootstrap-proof.json from requests.jsonl only,
                         using the frozen native_ledger_rebuild.rebuild() (imported, never modified).
Nothing is signed, no key is read, no wallet lock is touched, no mock data is generated.
Fields that were not observed stay absent (e.g. 'syncing' unless --with-syncing was run) and the frozen
rebuild then fails closed with REQUIRED_RECORD_MISSING:<role>.
"""
from __future__ import annotations
import argparse, hashlib, json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta, date
from pathlib import Path

EOA = '0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'
CHAIN_ID = 4663
WINDOW_START_DAY = '2026-10-14'
WHITELIST = {'eth_getBlockByNumber', 'eth_getBalance', 'eth_getTransactionCount', 'eth_getTransactionReceipt',
             'eth_getTransactionByHash', 'eth_getLogs', 'eth_call', 'debug_traceTransaction', 'eth_blockNumber',
             'eth_chainId'}
# eth_syncing is NOT in the user whitelist; it is only reachable through the explicit --with-syncing flag.
EXTRA_ONLY_WITH_FLAG = {'eth_syncing'}
MAX_REQ = 2000
MIN_INTERVAL = 0.4  # <=2.5 rps (limit 3)
SOURCE_LABEL = 'home-rh-archive-node d3-111-claude 127.0.0.1:8547 (ssh -L 127.0.0.1:18547)'


def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def hx(v): return int(v, 16)
def utc_iso(): return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
def midnight(d: str) -> int: return int(datetime.strptime(d, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp())
def day_str(ts: int) -> str: return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d')
def next_day(d: str) -> str: return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


class Rpc:
    def __init__(self, url: str, out: Path, with_syncing: bool):
        self.url = url; self.out = out; self.with_syncing = with_syncing
        self.store: dict[tuple, dict] = {}   # (method, canonical params) -> record (last good)
        self.next_id = 1; self.attempts = 0; self.last = 0.0
        self.log = out / 'requests.jsonl'
        # resume ids from an existing log so ids stay unique across runs
        if self.log.exists():
            for line in self.log.read_text().splitlines():
                r = json.loads(line); self.next_id = max(self.next_id, r['request']['id'] + 1); self.attempts += 1
                if r.get('ok'):
                    self.store[(r['request']['method'], json.dumps(r['request']['params']))] = r

    def call(self, method, params, *, fresh=False):
        key = (method, json.dumps(params))
        if method not in WHITELIST and not (method in EXTRA_ONLY_WITH_FLAG and self.with_syncing):
            raise SystemExit('METHOD_NOT_WHITELISTED:' + method)
        if not fresh and key in self.store:
            return self.store[key]
        rid = self.next_id; self.next_id += 1
        body = json.dumps({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params}, separators=(',', ':')).encode()
        last_err = None
        for attempt in (1, 2):
            if self.attempts >= MAX_REQ: raise SystemExit('REQUEST_BUDGET_EXHAUSTED')
            wait = MIN_INTERVAL - (time.monotonic() - self.last)
            if wait > 0: time.sleep(wait)
            self.last = time.monotonic(); self.attempts += 1
            t0 = utc_iso(); status = None; raw = None; ok = False; err = None
            try:
                req = urllib.request.Request(self.url, data=body, headers={'Content-Type': 'application/json', 'User-Agent': 'rh-bootstrap-collector/1.0'}, method='POST')
                with urllib.request.urlopen(req, timeout=15) as r:
                    status = r.status; raw = r.read(8 * 1024 * 1024)
            except urllib.error.HTTPError as e:
                status = e.code; raw = e.read(1 << 20); err = 'HTTP_%d' % e.code
            except Exception as e:
                err = type(e).__name__
            rec = {'request': json.loads(body), 'attempt': attempt, 'started_utc': t0, 'ended_utc': utc_iso(), 'http_status': status,
                   'response_raw': raw.decode() if raw is not None else None,
                   'response_sha256': sha(raw) if raw is not None else None,
                   'request_sha256': sha(body), 'transport_error': err, 'source': SOURCE_LABEL}
            if status == 200 and raw is not None:
                try:
                    d = json.loads(raw)
                    ok = d.get('id') == rid and d.get('error') is None and 'result' in d
                    if not ok: err = 'JSONRPC_ID_OR_ERROR'; rec['transport_error'] = err
                except Exception:
                    err = 'JSON_INVALID'; rec['transport_error'] = err
            rec['ok'] = ok
            with open(self.log, 'a') as f: f.write(json.dumps(rec, sort_keys=True) + '\n'); f.flush(); os.fsync(f.fileno())
            if ok:
                self.store[key] = rec; return rec
            last_err = err
            if err == 'JSONRPC_ID_OR_ERROR': break  # a well-formed JSON-RPC error is not retried
        raise SystemExit('RPC_FAILED_AFTER_RETRY:%s:%s' % (method, last_err))

    def result(self, method, params, **kw):
        return json.loads(self.call(method, params, **kw)['response_raw'])['result']


def collect(a):
    out = Path(a.out); rpc = Rpc(a.url, out, a.with_syncing)
    st_path = out / 'collect-state.json'
    state = json.loads(st_path.read_text()) if st_path.exists() else {}
    if a.with_syncing:
        rpc.call('eth_syncing', [])  # single extra record, only on explicit flag
        print('syncing recorded:', rpc.result('eth_syncing', []))
        return
    chain = hx(rpc.result('eth_chainId', []))
    if chain != CHAIN_ID: raise SystemExit('CHAIN_ID_MISMATCH')
    if st_path.exists():
        raise SystemExit('collect-state.json exists; refusing to overwrite (use a new out dir)')
    head = rpc.result('eth_getBlockByNumber', ['latest', False])
    H = hx(head['number']); Hts = hx(head['timestamp']); target = day_str(Hts)
    if a.day and a.day != target: raise SystemExit('REQUESTED_DAY_NOT_HEAD_DAY head_day=%s' % target)
    days = []
    d = WINDOW_START_DAY
    while d <= target: days.append(d); d = next_day(d)

    def hdr(n):
        r = rpc.result('eth_getBlockByNumber', [hex(n), False]); assert hx(r['number']) == n
        return hx(r['timestamp'])

    def first_ge(T, lo_hint):
        """smallest n with ts(n) >= T. lo = block with ts < T, hi = block with ts >= T."""
        hi = H; hits = Hts
        if hits < T: raise SystemExit('HEAD_BEFORE_TARGET')
        lo = None
        if lo_hint is not None:
            lo = lo_hint
            if hdr(lo) >= T: raise SystemExit('LO_HINT_NOT_BEFORE_TARGET')
        else:
            step = 400_000
            while True:
                cand = max(1, hi - step)
                if hdr(cand) < T: lo = cand; break
                hi = cand; step *= 2
                if cand == 1: raise SystemExit('NO_LO')
        lots = hdr(lo); hits = hdr(hi); prev_w = hi - lo; use_mid = False
        steps = 0
        while hi - lo > 1:
            steps += 1
            if steps > 80: raise SystemExit('SEARCH_DID_NOT_CONVERGE')
            if use_mid or hits == lots: n = (lo + hi) // 2
            else: n = lo + (T - lots) * (hi - lo) // (hits - lots)
            n = min(max(n, lo + 1), hi - 1)
            t = hdr(n)
            if t >= T: hi, hits = n, t
            else: lo, lots = n, t
            w = hi - lo
            use_mid = (w > prev_w // 2) and not use_mid  # interpolation not halving -> one bisect step
            prev_w = w
        return hi

    first = {}
    prev = None
    for dd in days:
        first[dd] = first_ge(midnight(dd), prev if prev is not None else None) if prev is None else first_ge(midnight(dd), prev)
        prev = first[dd]
        hdr(first[dd] - 1); hdr(first[dd])
        print('boundary', dd, 'first_block', first[dd], 'ts', hdr(first[dd]), 'parent_ts', hdr(first[dd] - 1))
    # per-day state anchors
    txs = {}
    for dd in days:
        start_parent = first[dd] - 1
        rpc.call('eth_getTransactionCount', [EOA, hex(start_parent)]); rpc.call('eth_getBalance', [EOA, hex(start_parent)])
        if dd != target:
            end_parent = first[next_day(dd)] - 1
            rpc.call('eth_getTransactionCount', [EOA, hex(end_parent)]); rpc.call('eth_getBalance', [EOA, hex(end_parent)])
            n0 = hx(rpc.result('eth_getTransactionCount', [EOA, hex(start_parent)])); n1 = hx(rpc.result('eth_getTransactionCount', [EOA, hex(end_parent)]))
            lo_b, hi_b = start_parent, end_parent
        else:
            rpc.call('eth_getTransactionCount', [EOA, hex(H)]); rpc.call('eth_getTransactionCount', [EOA, 'pending'], fresh=False)
            rpc.call('eth_getBalance', [EOA, hex(H)])
            n0 = hx(rpc.result('eth_getTransactionCount', [EOA, hex(start_parent)])); n1 = hx(rpc.result('eth_getTransactionCount', [EOA, hex(H)]))
            lo_b, hi_b = start_parent, H
        txs[dd] = []
        for k in range(n0, n1):  # find the block where EOA nonce first exceeds k, then the tx itself
            a_, b_ = lo_b, hi_b
            while b_ - a_ > 1:
                m = (a_ + b_) // 2
                if hx(rpc.result('eth_getTransactionCount', [EOA, hex(m)])) > k: b_ = m
                else: a_ = m
            blk = rpc.result('eth_getBlockByNumber', [hex(b_), True])
            cand = [t for t in blk['transactions'] if t['from'].lower() == EOA.lower() and hx(t['nonce']) == k]
            if len(cand) != 1: raise SystemExit('TX_DISCOVERY_FAILED nonce=%d' % k)
            h = cand[0]['hash']
            rpc.call('eth_getTransactionByHash', [h]); rpc.call('eth_getTransactionReceipt', [h]); rpc.call('eth_getBlockByNumber', [hex(b_), False])
            txs[dd].append({'nonce': k, 'hash': h, 'block': b_})
    state = {'schema': 'bootstrap-collector-state/v1', 'collected_utc': utc_iso(), 'target_day': target, 'days': days,
             'head_number': H, 'head_ts': Hts, 'first_block_of_day': first, 'known_txs': txs,
             'total_http_attempts': rpc.attempts, 'with_syncing': a.with_syncing, 'source': SOURCE_LABEL}
    st_path.write_text(json.dumps(state, indent=1, sort_keys=True) + '\n')
    print('DONE attempts', rpc.attempts)


# ---------------------------------------------------------------- assemble (offline)
def assemble(a):
    sys.dont_write_bytecode = True
    out = Path(a.out); frozen = Path(a.frozen); sys.path.insert(0, str(frozen))
    import native_wei as nw, native_ledger_rebuild as rb
    state = json.loads((out / 'collect-state.json').read_text())
    store = {}
    for line in (out / 'requests.jsonl').read_text().splitlines():
        r = json.loads(line)
        if r.get('ok'): store[(r['request']['method'], json.dumps(r['request']['params']))] = r
    def R(method, params, optional=False):
        r = store.get((method, json.dumps(params)))
        if r is None:
            if optional: return None
            raise SystemExit('RAW_RECORD_NOT_COLLECTED:%s:%s' % (method, params))
        return {'request': r['request'], 'response_raw': r['response_raw'], 'response_sha256': r['response_sha256'],
                'http_status': 200, 'new_attempt': False, 'source_class': 'archive',
                'source_endpoint': r['source'], 'collected_utc': r['ended_utc']}
    first = state['first_block_of_day']; target = state['target_day']; H = state['head_number']
    program_sha = nw.REBUILD_PROGRAM_SHA
    diag = bool(getattr(a, 'diag_placeholder_syncing', False))
    bdir = out / ('diagnostic-NOT-A-PROOF-placeholder-syncing' if diag else 'bootstrap-dir'); bdir.mkdir(exist_ok=True)
    for n in ('bootstrap-root-reconciled.json', 'sender-r2-root-audit.json', 'root-sample.stdout', 'bootstrap-readonly.stdout', 'prod-raw-rpc-evidence.json'):
        t = bdir / n
        if not t.exists(): t.write_bytes((frozen / 'bootstrap-evidence' / n).read_bytes())
    t = bdir / 'native_ledger_rebuild.py'
    if not t.exists(): t.write_bytes((frozen / 'native_ledger_rebuild.py').read_bytes())
    legacy = nw.validate_legacy_reconciliation(bdir)
    inputs = {}; proofs = {}
    def build(day, mode):
        records = {}; roles = {}
        def put(role, method, params, optional=False):
            rec = R(method, params, optional)
            if rec is None: return
            rid = str(rec['request']['id']); records[rid] = rec; roles[role] = rid
        put('chain_id', 'eth_chainId', [])
        put('syncing', 'eth_syncing', [], optional=True)   # absent unless --with-syncing was collected
        if diag and 'syncing' not in roles:
            # DIAGNOSTIC ONLY: NOT an observation. Lets the frozen rebuild exercise every OTHER check.
            rid_ = 900001; raw_ = '{"jsonrpc":"2.0","id":900001,"result":false}'
            records[str(rid_)] = {'request': {'jsonrpc': '2.0', 'id': rid_, 'method': 'eth_syncing', 'params': []}, 'response_raw': raw_,
                                  'response_sha256': sha(raw_.encode()), 'http_status': 200, 'new_attempt': False, 'source_class': 'archive',
                                  'DIAGNOSTIC_PLACEHOLDER_NOT_OBSERVED': True}
            roles['syncing'] = str(rid_)
        sp = first[day] - 1
        put('day_start_parent', 'eth_getBlockByNumber', [hex(sp), False]); put('first_day_block', 'eth_getBlockByNumber', [hex(first[day]), False])
        put('nonce_at_day_start', 'eth_getTransactionCount', [nw.EOA, hex(sp)]); put('balance_at_day_start', 'eth_getBalance', [nw.EOA, hex(sp)])
        known = []
        if mode == 'historical_closed_day':
            ep = first[next_day(day)] - 1
            put('day_end_parent', 'eth_getBlockByNumber', [hex(ep), False]); put('first_next_day_block', 'eth_getBlockByNumber', [hex(ep + 1), False])
            put('nonce_at_day_end', 'eth_getTransactionCount', [nw.EOA, hex(ep)]); put('balance_at_day_end', 'eth_getBalance', [nw.EOA, hex(ep)])
        else:
            put('current_head', 'eth_getBlockByNumber', ['latest', False]); put('nonce_latest', 'eth_getTransactionCount', [nw.EOA, hex(H)])
            put('nonce_pending', 'eth_getTransactionCount', [nw.EOA, 'pending']); put('balance_latest', 'eth_getBalance', [nw.EOA, hex(H)])
        for tx in state['known_txs'][day]:
            tr = R('eth_getTransactionByHash', [tx['hash']]); rc = R('eth_getTransactionReceipt', [tx['hash']]); cb = R('eth_getBlockByNumber', [hex(tx['block']), False])
            for x in (tr, rc, cb): records[str(x['request']['id'])] = x
            known.append({'hash': tx['hash'], 'transaction': tr, 'receipt': rc, 'canonical_block': cb})
        inp = {'schema': rb.SCHEMA, 'rebuild_program_sha256': program_sha, 'utc_day': day, 'proof_mode': mode, 'day_start_parent_number': sp,
               'records': records, 'record_ids': roles, 'new_rpc_count': 0, 'new_rpc_record_ids': [], 'legacy_reconciliation': legacy,
               'known_transactions': known, 'prior_daily_proofs': []}
        if mode == 'historical_closed_day': inp['day_end_parent_number'] = ep
        return inp
    prior = []
    for day in state['days']:
        mode = 'current_day' if day == target else 'historical_closed_day'
        inp = build(day, mode); inp['prior_daily_proofs'] = list(prior)
        inputs[day] = inp
        try:
            proof = rb.rebuild(inp, expected_program_sha256=program_sha, actual_program_sha256=nw.sha256((frozen / 'native_ledger_rebuild.py').read_bytes()))
        except Exception as e:
            print('REBUILD_BLOCKED day=%s mode=%s reason=%s:%s' % (day, mode, type(e).__name__, e))
            (out / ('rebuild-blocked-%s.txt' % day)).write_text('%s:%s\n' % (type(e).__name__, e))
            (out / ('daily-rebuild-input-UNPROVEN-%s.json' % day)).write_text(json.dumps(inp, sort_keys=True))
            return 3
        proofs[day] = proof
        if mode == 'historical_closed_day': prior.append({'input': inp, 'proof': proof})
    (bdir / 'daily-rebuild-input.json').write_text(json.dumps(inputs[target], sort_keys=True))
    (bdir / 'daily-bootstrap-proof.json').write_bytes(nw.canonical_json(proofs[target]) + b'\n')
    print('ASSEMBLED proof_sha256', proofs[target]['proof_sha256'], 'balance_delta', proofs[target]['balance_delta_wei'])
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('phase', choices=['collect', 'assemble'])
    ap.add_argument('--out', required=True)
    ap.add_argument('--url', default='http://127.0.0.1:18547')
    ap.add_argument('--day')
    ap.add_argument('--with-syncing', action='store_true')
    ap.add_argument('--diag-placeholder-syncing', action='store_true', help='assemble only: write a clearly-labelled NON-proof diagnostic set')
    ap.add_argument('--frozen', default='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-t154-review-evidence-20261015T102631Z')
    a = ap.parse_args()
    if a.phase == 'collect': collect(a)
    else: sys.exit(assemble(a))
