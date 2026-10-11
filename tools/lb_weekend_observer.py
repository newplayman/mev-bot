#!/usr/bin/env python3
"""Read-only RH/HL xyz and verified V3 pool observer. Never signs or submits."""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, math, os, pathlib, signal, sys, time, urllib.error, urllib.request, threading
from concurrent.futures import ThreadPoolExecutor

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if os.environ.get('LB_TEST_HARNESS_PORT'):
    try:
        import tests.fake_localhost_harness as harness
        harness.install(int(os.environ['LB_TEST_HARNESS_PORT']))
    except Exception as e:
        sys.stderr.write(f"Failed to install test harness: {e}\n")

try:
    import tools.lb_state_rpc as state_rpc
except ModuleNotFoundError:
    import lb_state_rpc as state_rpc

RH = 'https://api.robinhood.com'
HL = 'https://api.hyperliquid.xyz/info'
UNKNOWN = 'UNKNOWN'

class StrictNoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"HTTP redirect to {newurl} forbidden", headers, fp)

STRICT_OPENER = urllib.request.build_opener(StrictNoRedirectHandler())
if os.environ.get('LB_TEST_HARNESS_PORT'):
    try:
        import tests.fake_localhost_harness as harness
        STRICT_OPENER = harness.build_localhost_opener(int(os.environ['LB_TEST_HARNESS_PORT']))
    except Exception as e:
        sys.stderr.write(f"Failed to install test harness opener: {e}\n")

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z')

def req(url, data=None, timeout=8, secret=None):
    import urllib.parse
    u = urllib.parse.urlparse(url)
    local = u.hostname in ('127.0.0.1', 'localhost')
    is_alchemy = (u.scheme == 'https' and (u.hostname or '').endswith('.g.alchemy.com'))
    is_home = (u.scheme == 'http' and u.hostname == '192.168.3.111' and u.port == 8547)
    allowed = (
        (u.scheme == 'https' and ((u.hostname == 'api.robinhood.com' and u.path.startswith('/rhj/'))
                                  or (u.hostname == 'api.hyperliquid.xyz' and u.path == '/info')
                                  or u.hostname == 'rpc.mainnet.chain.robinhood.com'
                                  or is_alchemy))
        or (local and u.scheme == 'http')
        or is_home
    )
    method = 'GET' if data is None else 'POST'
    if not allowed:
        return {'url': '[ALLOWLIST_BLOCKED]', 'request_utc': utc(), 'recv_utc': utc(), 'roundtrip_ns': 0, 'http_status': None, 'request_json': data, 'raw': {'blocked_endpoint': True}, 'security_error': 'endpoint not allowlisted'}
    if u.hostname == 'api.robinhood.com' and method != 'GET':
        return {'url': url, 'request_utc': utc(), 'recv_utc': utc(), 'roundtrip_ns': 0, 'http_status': None, 'request_json': data, 'raw': {'blocked_method': True}, 'security_error': 'RH allows GET only'}
    if u.hostname == 'api.hyperliquid.xyz' and (method != 'POST' or not isinstance(data, dict) or data.get('type') not in ('metaAndAssetCtxs', 'allMids', 'l2Book')):
        return {'url': url, 'request_utc': utc(), 'recv_utc': utc(), 'roundtrip_ns': 0, 'http_status': None, 'request_json': data, 'raw': {'blocked_method': True}, 'security_error': 'HL info read type not allowlisted'}
    if (u.hostname == 'rpc.mainnet.chain.robinhood.com' or is_alchemy or is_home) and (method != 'POST' or not isinstance(data, dict) or data.get('method') not in ('eth_chainId', 'eth_call', 'eth_blockNumber', 'eth_syncing') or any(k.lower() in ('privatekey', 'signedtransaction', 'rawtransaction') for k in data)):
        return {'url': '[ALLOWLIST_BLOCKED]', 'request_utc': utc(), 'recv_utc': utc(), 'roundtrip_ns': 0, 'http_status': None, 'request_json': data, 'raw': {'blocked_method': True}, 'security_error': 'RPC read method not allowlisted'}

    body = None if data is None else json.dumps(data).encode()
    q = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'}, method='GET' if body is None else 'POST')
    m = time.monotonic_ns()
    t = utc()
    try:
        with STRICT_OPENER.open(q, timeout=timeout) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read()
        except Exception:
            raw = b''
    except Exception as e:
        raw = json.dumps({'transport_error': state_rpc.sanitize_str(str(e), secret)}).encode()
        status = None

    recv = utc()
    elapsed = time.monotonic_ns() - m
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except Exception:
        parsed = {'_raw_text': state_rpc.sanitize_str(raw.decode('utf8', 'replace'), secret)}
    parsed = state_rpc.sanitize_obj(parsed, secret)
    safe_url = 'key2_rh' if is_alchemy else ('home_rh' if is_home else url)
    return {'url': safe_url, 'request_utc': t, 'recv_utc': recv, 'roundtrip_ns': elapsed, 'http_status': status, 'request_json': data, 'raw': parsed}

def save(path, x):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a') as f:
        f.write(json.dumps(x, sort_keys=True, separators=(',', ':')) + '\n')

def finite_positive(x):
    try:
        y = float(x)
        return y > 0 and math.isfinite(y)
    except (TypeError, ValueError):
        return False

def age_ms(source, recv):
    try:
        return (dt.datetime.fromisoformat(recv.replace('Z', '+00:00')) - dt.datetime.fromisoformat(source.replace('Z', '+00:00'))).total_seconds() * 1000
    except Exception:
        return UNKNOWN

def decode_slot0(word):
    return decode_slot0_layout(word)['sqrtPriceX96']

def decode_slot0_layout(word):
    if not isinstance(word, str) or not word.startswith('0x') or len(word[2:]) % 64:
        raise ValueError('slot0 ABI data has partial word')
    try:
        raw = bytes.fromhex(word[2:])
    except ValueError as e:
        raise ValueError('slot0 ABI data is not hex') from e
    n = len(raw) // 32
    if n not in (6, 7):
        raise ValueError(f'unsupported slot0 ABI word count: {n}')
    w = [int.from_bytes(raw[i * 32:(i + 1) * 32], 'big') for i in range(n)]
    if w[0] >> 160:
        raise ValueError('sqrtPriceX96 uint160 padding nonzero')
    if w[1] >> 24 != ((1 << 232) - 1 if w[1] & (1 << 23) else 0):
        raise ValueError('tick int24 sign extension invalid')
    tick = w[1] & ((1 << 24) - 1)
    tick = tick - (1 << 24) if tick & (1 << 23) else tick
    if w[0] <= 0:
        raise ValueError('sqrtPriceX96 is not positive')
    return {'sqrtPriceX96': w[0], 'tick': tick, 'layout': f'candidate_{n}_word_slot0', 'word_count': n}

def validate_route_binding(route, official_asset):
    official = next((d.get('contractAddress') for d in official_asset.get('deployments', []) if d.get('chainId') == 4663), None)
    if not official or route.get('asset', '').lower() != official.lower():
        return False
    if route.get('live_token0', '').lower() != route.get('expected_token0', '').lower() or route.get('live_token1', '').lower() != route.get('expected_token1', '').lower():
        return False
    if route.get('asset', '').lower() not in (route.get('live_token0', '').lower(), route.get('live_token1', '').lower()):
        return False
    if route.get('quote_address', '').lower() not in (route.get('live_token0', '').lower(), route.get('live_token1', '').lower()):
        return False
    checks = route.get('checks', {})
    return all(checks.get(k) is True for k in ('code_nonempty', 'token0_match', 'token1_match', 'fee_match', 'liquidity_positive', 'slot0_decoded', 'chain_4663'))

def pool_quote_per_token(route, word):
    sq = decode_slot0(word)
    d0 = int(route['decimals0'])
    d1 = int(route['decimals1'])
    if not 0 <= d0 <= 36 or not 0 <= d1 <= 36:
        raise ValueError('token decimals outside supported range')
    p = (sq / (2 ** 96)) ** 2 * 10 ** (d0 - d1)
    if route['live_token1'].lower() == route['asset'].lower():
        return 1 / p
    if route['live_token0'].lower() == route['asset'].lower():
        return p
    raise ValueError('pool asset address does not match bound RH token')

def normalize_rh(symbol, response, asset):
    r = response.get('raw', {})
    q = (r.get('quotes', [{}])[0] if isinstance(r, dict) and isinstance(r.get('quotes'), list) and r['quotes'] else r) or {}
    ident = q.get('tokenSymbol', q.get('symbol', UNKNOWN))
    ok = ident == symbol
    bid = q.get('bid_price', q.get('bid'))
    ask = q.get('ask_price', q.get('ask'))
    mult = asset.get('currentMultiplier', UNKNOWN)
    currency = q.get('currency', asset.get('priceUnit', UNKNOWN))
    halt = q.get('isTradingHalt', UNKNOWN)
    source = q.get('generatedAt', UNKNOWN)
    good = ok and currency == 'USD' and finite_positive(mult) and finite_positive(bid) and finite_positive(ask) and float(bid) <= float(ask)
    return {
        'symbol': symbol,
        'response_symbol': ident,
        'mapping_valid': ok,
        'bid_raw': bid if ok and finite_positive(bid) else UNKNOWN,
        'ask_raw': ask if ok and finite_positive(ask) else UNKNOWN,
        'bid_normalized': float(bid) * float(mult) if good else UNKNOWN,
        'ask_normalized': float(ask) * float(mult) if good else UNKNOWN,
        'currentMultiplier': mult,
        'priceUnit': currency,
        'priceIncludesMultiplier': False,
        'bid_token_usd': float(bid) * float(mult) if good else UNKNOWN,
        'ask_token_usd': float(ask) * float(mult) if good else UNKNOWN,
        'bid_share_usd': float(bid) if good else UNKNOWN,
        'ask_share_usd': float(ask) if good else UNKNOWN,
        'isTradingHalt': halt,
        'source_time': source,
        'recv_time': response.get('recv_utc', UNKNOWN),
        'monotonic_ns': response.get('monotonic_ns', UNKNOWN),
        'roundtrip_ns': response.get('roundtrip_ns', UNKNOWN),
        'http_status': response.get('http_status', UNKNOWN),
        'tradable': False,
        'basis': 'RH raw underlying USD/share; multiply by currentMultiplier only for token USD; compare HL per-share on share basis',
    }

def choose_symbols(assets, max_symbols=6):
    rows = assets if isinstance(assets, list) else assets.get('assets', []) if isinstance(assets, dict) else []
    valid = [x for x in rows if isinstance(x, dict) and x.get('symbol')]
    if any('depth_rank' in x for x in valid):
        valid.sort(key=lambda x: (x.get('depth_rank', math.inf), x.get('symbol', '')))
    return valid[:max_symbols]

def depth_slippage(levels, side, target):
    if not target or not levels:
        return {'slippage_bps': UNKNOWN, 'visible_depth_usd': UNKNOWN, 'covers_target': False}
    try:
        best = float(levels[0]['px'])
        remaining = float(target) / best
        qty = remaining
        quote = 0.0
        depth = 0.0
        for x in levels:
            px = float(x['px'])
            sz = float(x['sz'])
            if not math.isfinite(px) or not math.isfinite(sz) or px <= 0 or sz <= 0:
                return {'slippage_bps': UNKNOWN, 'visible_depth_usd': UNKNOWN, 'covers_target': False}
            depth += px * sz
            take = min(remaining, sz)
            quote += take * px
            remaining -= take
            if remaining <= 1e-12:
                break
        if remaining > 1e-12:
            return {'slippage_bps': UNKNOWN, 'visible_depth_usd': depth, 'covers_target': False}
        vwap = quote / qty
        return {
            'slippage_bps': ((vwap / best) - 1) * 10000 if side == 'asks' else ((best / vwap) - 1) * 10000,
            'visible_depth_usd': depth,
            'covers_target': True,
        }
    except (TypeError, ValueError, ZeroDivisionError):
        return {'slippage_bps': UNKNOWN, 'visible_depth_usd': UNKNOWN, 'covers_target': False}

def quote_fresh(age, limit):
    return isinstance(age, (int, float)) and math.isfinite(age) and 0 <= age <= limit

def valid_book(coin, requested, stamp, recv, bids, asks, limit):
    age = age_ms(stamp, recv)
    def levels_ok(rows, reverse):
        if not isinstance(rows, list) or not rows:
            return False
        try:
            px = [float(x['px']) for x in rows]
            sz = [float(x['sz']) for x in rows]
            return all(math.isfinite(a) and a > 0 for a in px + sz) and all((px[i] >= px[i + 1] if reverse else px[i] <= px[i + 1]) for i in range(len(px) - 1))
        except (KeyError, TypeError, ValueError):
            return False
    return coin == requested and quote_fresh(age, limit) and levels_ok(bids, True) and levels_ok(asks, False) and float(bids[0]['px']) <= float(asks[0]['px']) and age >= 0

def assess_window(rows, expected=6, min_same=4, min_samples=3, net_threshold=0):
    by = {}
    for r in rows:
        day = r.get('weekend') or r.get('weekend_key')
        fields = (r.get('fri_close'), r.get('mon_open'), r.get('net_edge'), r.get('roundtrip_cost'), r.get('predicted_direction'))
        if not day or any(v in (None, UNKNOWN) for v in fields):
            continue
        try:
            close, op, edge, cost = map(float, fields[:4])
            if not all(math.isfinite(v) for v in (close, op, edge, cost)) or close <= 0 or op <= 0 or cost < 0 or str(fields[4]).upper() not in ('UP', 'DOWN', 'FLAT'):
                continue
        except (TypeError, ValueError):
            continue
        by.setdefault(str(day), []).append(r)
    valid = {k: v for k, v in by.items() if len(v) >= min_samples}
    base = {'observed_weekends': len(by), 'valid_weekends': len(valid), 'expected_weekends': expected, 'min_samples_per_weekend': min_samples, 'included_in_total': False}
    correct = 0
    noedge = 0
    edge_weeks = 0
    joint_weeks = 0
    for samples in valid.values():
        direction_ok = sum(str(r['predicted_direction']).upper() == ('UP' if float(r['mon_open']) > float(r['fri_close']) else 'DOWN' if float(r['mon_open']) < float(r['fri_close']) else 'FLAT') for r in samples) >= min_samples
        if direction_ok:
            correct += 1
        qualified = []
        for r in samples:
            edge = float(r['net_edge'])
            cost = float(r['roundtrip_cost'])
            if edge > 2 * cost and edge >= float(r.get('net_threshold', net_threshold)):
                qualified.append(edge)
        if qualified:
            edge_weeks += 1
        if direction_ok and qualified:
            joint_weeks += 1
        elif all(not (float(r['net_edge']) > 2 * float(r['roundtrip_cost']) and float(r['net_edge']) >= float(r.get('net_threshold', net_threshold))) for r in samples):
            noedge += 1
    if noedge >= min_same:
        return {**base, 'state': 'STOP', 'confirmed_no_netedge_weekends': noedge, 'reason': f'{noedge} valid weekends met the no-net-edge stop criterion'}
    if len(valid) < expected:
        return {**base, 'state': 'DEGENERATE', 'correct_direction_weekends': correct, 'net_edge_weekends': edge_weeks, 'reason': f'valid weekend denominator {len(valid)} is below required {expected}'}
    state = 'PASS' if joint_weeks >= min_same else 'NO_PASS'
    return {
        **base,
        'state': state,
        'correct_direction_weekends': correct,
        'net_edge_weekends': edge_weeks,
        'joint_qualifying_weekends': joint_weeks,
        'confirmed_no_netedge_weekends': noedge,
        'included_in_total': True,
        'criteria': {
            'correct_direction_min': min_same,
            'netedge_min': min_same,
            'net_edge_gt_2x_roundtrip_cost': True,
            'net_threshold': net_threshold,
        },
    }

class Observer:
    def __init__(
        self,
        out,
        interval=15,
        max_cycles=0,
        window_start=None,
        window_end=None,
        max_age_ms=15000,
        gross_threshold_bps=0,
        net_threshold_bps=0,
        cost_threshold_bps=0,
        target_notional_usd=None,
        assets_file=None,
        routes_file=None,
        max_symbols=6,
        state_source=None,
        budget_file=None,
        max_budget_cu=150000,
        max_run_http=500,
        run_id=None,
    ):
        self.out = pathlib.Path(out)
        self.interval = interval
        self.max_cycles = max_cycles
        self.window_start = window_start
        self.window_end = window_end
        self.max_age_ms = max_age_ms
        self.gross_threshold_bps = gross_threshold_bps
        self.net_threshold_bps = net_threshold_bps
        self.cost_threshold_bps = cost_threshold_bps
        self.target_notional_usd = target_notional_usd
        self.assets_file = pathlib.Path(assets_file) if assets_file else None
        self.routes_file = pathlib.Path(routes_file) if routes_file else None
        self.max_symbols = max_symbols
        self.state_source = state_source
        self.run_id = run_id
        self.ledger = self.out / 'request_ledger.jsonl'
        self.last = {'rh': 0.0, 'rpc': 0.0}
        self.locks = {'rh': threading.Lock(), 'rpc': threading.Lock()}
        self.stop_event = threading.Event()
        self.rpc_chain_ok = False
        self.stop_reason = None
        self.normal_end = False
        self.assets = {}
        self.symbols = []
        self.routes = {}
        self.rpc_url = None
        self.cycle_index = 0
        self.last_symbol_mono = {}
        self.current_selection_id = None

        if self.state_source in ('key2', 'auto') and not budget_file:
            raise ValueError('--budget-file is mandatory when --state-source is specified')

        self.budget_file = pathlib.Path(budget_file).resolve() if budget_file else None
        self.budget_mgr = (
            state_rpc.SharedBudgetManager(self.budget_file, max_shared_cu=max_budget_cu, max_run_http=max_run_http, run_id=self.run_id)
            if self.budget_file
            else None
        )
        self.key2_url = os.environ.get('STATE_RPC_URL')
        self.rpc_client = None
        self.source_selection_record = None
        self.active_source_label = 'rpc'

        if self.state_source in ('key2', 'auto'):
            self.rpc_client = state_rpc.StateRpcClient(
                mode=self.state_source,
                budget_manager=self.budget_mgr,
                key2_url=self.key2_url,
                stop_event=self.stop_event,
            )

    @property
    def stop(self):
        return self.stop_reason is not None

    def call(self, source, url, data=None):
        safe_url = 'key2_rh' if (self.rpc_client and self.active_source_label == 'key2_rh' and source == 'rpc') else ('home_rh' if (self.rpc_client and self.active_source_label == 'home_rh' and source == 'rpc') else url)
        if self.stop_event.is_set():
            t = utc()
            return {
                'url': safe_url,
                'request_utc': t,
                'recv_utc': t,
                'roundtrip_ns': 0,
                'http_status': None,
                'request_json': data,
                'raw': {'cancelled_after_stop': True},
                'source': source,
                'monotonic_ns': time.monotonic_ns(),
                'recv_time': t,
                'source_time': UNKNOWN,
                'age_ms': UNKNOWN,
                'event': 'CANCELLED_STOP',
                'state_source': self.state_source,
                'source_selection': self.active_source_label,
                'selection_id': self.current_selection_id,
            }

        lock = self.locks.get(source, threading.Lock())
        with lock:
            if self.stop_event.is_set():
                t = utc()
                return {
                    'url': safe_url,
                    'request_utc': t,
                    'recv_utc': t,
                    'roundtrip_ns': 0,
                    'http_status': None,
                    'request_json': data,
                    'raw': {'cancelled_after_stop': True},
                    'source': source,
                    'monotonic_ns': time.monotonic_ns(),
                    'recv_time': t,
                    'source_time': UNKNOWN,
                    'age_ms': UNKNOWN,
                    'event': 'CANCELLED_STOP',
                    'state_source': self.state_source,
                    'source_selection': self.active_source_label,
                    'selection_id': self.current_selection_id,
                }

            wait = 1.0 - (time.monotonic() - self.last.get(source, 0.0))
            if wait > 0:
                if self.stop_event.wait(wait):
                    t = utc()
                    return {
                        'url': safe_url,
                        'request_utc': t,
                        'recv_utc': t,
                        'roundtrip_ns': 0,
                        'http_status': None,
                        'request_json': data,
                        'raw': {'cancelled_after_stop': True},
                        'source': source,
                        'monotonic_ns': time.monotonic_ns(),
                        'recv_time': t,
                        'source_time': UNKNOWN,
                        'age_ms': UNKNOWN,
                        'event': 'CANCELLED_STOP',
                        'state_source': self.state_source,
                        'source_selection': self.active_source_label,
                        'selection_id': self.current_selection_id,
                    }

            if self.normal_end:
                t = utc()
                row = {
                    'url': safe_url,
                    'request_utc': t,
                    'recv_utc': t,
                    'roundtrip_ns': 0,
                    'http_status': None,
                    'raw': {'window_end_suppressed': True},
                    'source': source,
                    'monotonic_ns': time.monotonic_ns(),
                    'recv_time': t,
                    'source_time': UNKNOWN,
                    'age_ms': UNKNOWN,
                    'event': 'SUPPRESSED_WINDOW_END',
                    'state_source': self.state_source,
                    'source_selection': self.active_source_label,
                    'selection_id': self.current_selection_id,
                }
                save(self.ledger, row)
                save(self.out / 'raw' / f'{source}.jsonl', row)
                return row

            target_source_label = 'key2_rh' if (source == 'rpc' and self.active_source_label == 'key2_rh') else ('home_rh' if (source == 'rpc' and self.active_source_label == 'home_rh') else source)
            if self.budget_mgr:
                if source == 'rpc':
                    method = data.get('method') if isinstance(data, dict) else None
                    if not method or method not in state_rpc.ALLOWED_METHODS:
                        raise ValueError(f"RPC method {method} unknown or not in allowlist; fail-closed")
                else:
                    method = 'HTTP_GET' if data is None else 'HTTP_POST'

                try:
                    deduct = self.budget_mgr.pre_deduct(target_source_label, method)
                except (state_rpc.BudgetExhaustedError, state_rpc.RateLimit429Stop) as e:
                    is_429 = ('429' in str(e))
                    self.stop_reason = {'event': 'STOP_429' if is_429 else 'STOP_BUDGET', 'error': str(e)}
                    self.stop_event.set()
                    t = utc()
                    return {
                        'url': safe_url,
                        'request_utc': t,
                        'recv_utc': t,
                        'recv_time': t,
                        'source_time': UNKNOWN,
                        'age_ms': UNKNOWN,
                        'monotonic_ns': time.monotonic_ns(),
                        'roundtrip_ns': 0,
                        'http_status': 429 if is_429 else None,
                        'request_json': data,
                        'raw': {'budget_stopped': True, 'error': str(e)},
                        'source': target_source_label,
                        'event': 'STOP_429' if is_429 else 'STOP_BUDGET',
                        'state_source': self.state_source,
                        'source_selection': self.active_source_label,
                        'selection_id': self.current_selection_id,
                    }

            start_ns = time.monotonic_ns()
            start_utc = utc()
            x = req(url, data, secret=self.rpc_client.key2_secret if self.rpc_client else None)
            self.last[source] = time.monotonic()
            row = {
                **x,
                'request_utc': start_utc,
                'start_monotonic_ns': start_ns,
                'source': target_source_label,
                'monotonic_ns': time.monotonic_ns(),
                'recv_time': x['recv_utc'],
                'source_time': UNKNOWN,
                'age_ms': UNKNOWN,
                'state_source': self.state_source,
                'source_selection': self.active_source_label,
                'selection_id': self.current_selection_id,
            }
            save(self.ledger, row)
            save(self.out / 'raw' / f'{source}.jsonl', row)
            if x.get('http_status') == 429:
                if self.budget_mgr:
                    self.budget_mgr.record_429_halt(target_source_label)
                self.stop_reason = {
                    'event': 'STOP_429',
                    'source': target_source_label,
                    'url': target_source_label,
                    'http_status': 429,
                    'notify_file': str(self.out / 'notify.jsonl'),
                }
                self.stop_event.set()
                save(self.out / 'notify.jsonl', self.stop_reason)
            return row

    def record_selection_probes(self, sel):
        for probe in sel.get('probes', []):
            safe_probe = {
                **probe,
                'source_time': UNKNOWN,
                'age_ms': UNKNOWN,
                'state_source': self.state_source,
                'source_selection': sel.get('selected_source'),
            }
            save(self.ledger, safe_probe)
            save(self.out / 'raw' / 'rpc.jsonl', safe_probe)

        clean_sel = {k: v for k, v in sel.items() if k != 'probes'}
        self.source_selection_record = clean_sel
        self.current_selection_id = clean_sel.get('selection_id')
        save(self.out / 'source_selection.jsonl', clean_sel)

        if sel.get('auth_error'):
            self.rpc_chain_ok = False
            self.stop_reason = {'event': 'HOME_AUTH_ERROR_FAIL_STOP', 'detail': clean_sel}
            self.stop_event.set()
            return False

        if sel.get('decision_reason') == 'STOP_429' or self.stop_event.is_set():
            self.rpc_chain_ok = False
            self.stop_reason = {'event': 'STOP_429', 'detail': clean_sel}
            self.stop_event.set()
            return False

        if not sel.get('key2_chain_ok'):
            self.rpc_chain_ok = False
            self.stop_reason = {'event': 'KEY2_CHAIN_ID_FAIL_CLOSED', 'detail': clean_sel}
            self.stop_event.set()
            return False

        self.active_source_label = sel.get('selected_source', 'key2_rh')
        self.rpc_url = self.rpc_client.home_url if self.active_source_label == 'home_rh' else self.rpc_client.key2_url
        self.rpc_chain_ok = True
        return True

    def setup(self):
        a = self.call('rh', RH + '/rhj/assets')
        raw = a['raw']
        rows = raw if isinstance(raw, list) else raw.get('assets', raw.get('results', [])) if isinstance(raw, dict) else []
        self.assets = {str(z.get('tokenSymbol', z.get('symbol', ''))).upper(): z for z in rows if isinstance(z, dict)}
        if self.stop or self.normal_end:
            return
        h = self.call('hl', HL, {'type': 'metaAndAssetCtxs', 'dex': 'xyz'})
        if self.stop or self.normal_end:
            return
        univ = h['raw'][0].get('universe', []) if isinstance(h['raw'], list) and h['raw'] else []
        ctx = h['raw'][1] if isinstance(h['raw'], list) and len(h['raw']) > 1 else []
        ranked = []
        for i, u in enumerate(univ):
            coin = str(u.get('name', ''))
            sym = coin.split(':', 1)[1] if coin.startswith('xyz:') else ''
            if sym in self.assets and i < len(ctx):
                try:
                    vol = float(ctx[i].get('dayNtlVlm', 0))
                except (TypeError, ValueError):
                    vol = 0
                ranked.append((vol, sym, coin))
        ranked.sort(reverse=True)
        chosen = []
        if self.assets_file and self.assets_file.exists():
            try:
                chosen = [z['symbol'] for z in choose_symbols(json.loads(self.assets_file.read_text()), self.max_symbols)]
            except Exception:
                chosen = []
        eligible = {s for _, s, _ in ranked}
        fallback = [s for _, s, _ in ranked[:self.max_symbols]]
        self.symbols = chosen if len(chosen) >= 6 and len(set(chosen)) == len(chosen) and all(s in eligible for s in chosen) else (fallback if self.assets_file is None else [])
        for vol, s, coin in ranked:
            if s not in self.symbols:
                continue
            z = self.assets[s]
            save(self.out / 'sourcebindings.jsonl', {
                'symbol': s,
                'rh_contract': next((d.get('contractAddress') for d in z.get('deployments', []) if d.get('chainId') == 4663), UNKNOWN),
                'rh_multiplier': z.get('currentMultiplier', UNKNOWN),
                'hl_coin': coin,
                'hl_token_address': UNKNOWN,
                'hl_underlying_identity': 'UNKNOWN; exact xyz ticker only',
                'hl_dayNtlVlm': vol,
                'selection_basis': 'preflight visible depth rank; volume retained',
                'identity_status': 'symbol intersection only',
                'state_source': self.state_source,
                'source_selection': self.active_source_label,
                'selection_id': self.current_selection_id,
            })

        if self.routes_file and self.routes_file.exists():
            j = json.loads(self.routes_file.read_text())
            self.rpc_url = j.get('rpc_url')
            if self.rpc_client:
                sel = self.rpc_client.select_source()
                if not self.record_selection_probes(sel):
                    return
            else:
                if self.rpc_url != 'https://rpc.mainnet.chain.robinhood.com' and not (self.rpc_url and self.rpc_url.startswith(('http://127.0.0.1:', 'http://localhost:'))):
                    self.rpc_url = None

            route_rows = j.get('routes', [])
            route_chain = j.get('chain_id')
            route_rows = [dict(z, checks={**z.get('checks', {}), 'chain_4663': route_chain in (4663, '0x1237')}) for z in route_rows]
            rs = [z.get('symbol') for z in route_rows]
            self.routes = {} if len(rs) != len(set(rs)) else {z['symbol']: z for z in route_rows if z.get('symbol') in self.assets and validate_route_binding(z, self.assets[z['symbol']])}
            if self.routes and not self.stop and not self.rpc_client:
                ch = self.call('rpc', self.rpc_url, {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_chainId', 'params': []})
                self.rpc_chain_ok = (
                    ch.get('http_status') == 200
                    and isinstance(ch.get('raw'), dict)
                    and ch['raw'].get('jsonrpc') == '2.0'
                    and ch['raw'].get('id') == 1
                    and ch['raw'].get('result') == '0x1237'
                    and 'error' not in ch['raw']
                )

        save(self.out / 'normalized.jsonl', {
            'kind': 'setup',
            'utc': utc(),
            'monotonic_ns': time.monotonic_ns(),
            'common_count': len(ranked),
            'selected': self.symbols,
            'selection_ranked': [(s, v) for v, s, _ in ranked],
            'routes_bound': sorted(self.routes),
            'hl_identity': 'UNKNOWN',
            'round_robin_interval_seconds': self.interval,
            'per_symbol_interval_target_seconds': self.interval,
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })

    def rpc_slot(self, sym):
        r = self.routes.get(sym)
        if not r or not self.rpc_url or not self.rpc_chain_ok:
            return {'status': 'UNKNOWN', 'quote_per_token': UNKNOWN, 'quote_asset': UNKNOWN, 'price_usd': UNKNOWN, 'chain_id': UNKNOWN, 'state_source': self.state_source, 'source_selection': self.active_source_label, 'selection_id': self.current_selection_id}
        call = self.call('rpc', self.rpc_url, {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_call', 'params': [{'to': r['pool'], 'data': '0x3850c7bd'}, 'latest']})
        raw = call['raw']
        info = {
            'kind': 'pool_slot0',
            'symbol': sym,
            'pool': r['pool'],
            'method': 'eth_call slot0() selector 0x3850c7bd',
            'params': [{'to': r['pool'], 'data': '0x3850c7bd'}, 'latest'],
            'block_tag': 'latest',
            'raw_response': raw,
            'source_time': UNKNOWN,
            'recv_time': call['recv_time'],
            'monotonic_ns': call['monotonic_ns'],
            'age_ms': UNKNOWN,
            'roundtrip_ns': call['roundtrip_ns'],
            'http_status': call['http_status'],
            'chain_id': '0x1237',
            'quote_asset': r.get('quote', UNKNOWN),
            'quote_usd': UNKNOWN,
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        }
        try:
            if call['http_status'] != 200 or not isinstance(raw, dict) or raw.get('jsonrpc') != '2.0' or raw.get('id') != 1 or 'error' in raw:
                raise ValueError('RPC response envelope invalid')
            decoded = decode_slot0_layout(raw.get('result'))
            info.update(decoded)
            info['quote_per_token'] = pool_quote_per_token(r, raw['result'])
            info['status'] = 'OK'
        except Exception as e:
            info.update(status='UNKNOWN', error=str(e), quote_per_token=UNKNOWN)
        save(self.out / 'normalized.jsonl', info)
        return info

    def cycle(self):
        if self.stop_reason:
            return
        now = dt.datetime.now(dt.timezone.utc)
        if self.window_start and now < dt.datetime.fromisoformat(self.window_start.replace('Z', '+00:00')):
            return
        if self.window_end and now >= dt.datetime.fromisoformat(self.window_end.replace('Z', '+00:00')):
            self.normal_end = True
            return
        if len(self.symbols) < 6:
            self.stop_reason = {'event': 'SETUP_INSUFFICIENT_SYMBOLS', 'count': len(self.symbols)}
            save(self.out / 'normalized.jsonl', {'kind': 'cycle', 'status': 'BLOCKED', 'count': len(self.symbols), 'utc': utc(), 'state_source': self.state_source, 'source_selection': self.active_source_label, 'selection_id': self.current_selection_id})
            return

        batch_start = time.monotonic_ns()
        if self.rpc_client and self.state_source == 'auto':
            sel = self.rpc_client.select_source()
            if not self.record_selection_probes(sel):
                return

        mids = self.call('hl', HL, {'type': 'allMids', 'dex': 'xyz'})
        if self.stop or self.normal_end:
            return
        meta = self.call('hl', HL, {'type': 'metaAndAssetCtxs', 'dex': 'xyz'})
        if self.stop or self.normal_end:
            return

        with ThreadPoolExecutor(max_workers=min(8, len(self.symbols))) as ex:
            list(ex.map(lambda sym: self.cycle_symbol(sym, mids, meta), self.symbols))

        elapsed = time.monotonic_ns() - batch_start
        save(self.out / 'normalized.jsonl', {
            'kind': 'batch_timing',
            'cycle': self.cycle_index,
            'monotonic_ns': time.monotonic_ns(),
            'symbols': len(self.symbols),
            'elapsed_ns': elapsed,
            'target_interval_seconds': self.interval,
            'per_symbol_target_seconds': self.interval,
            'overrun_seconds': max(0, elapsed / 1e9 - self.interval),
            'utc': utc(),
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })
        self.cycle_index += 1

    def cycle_symbol(self, sym, mids, meta):
        if self.stop_reason or self.normal_end:
            return
        previous = self.last_symbol_mono.get(sym)
        if previous is not None:
            wait = self.interval - (time.monotonic() - previous)
            if wait > 0 and self.stop_event.wait(wait):
                return
        if self.stop_reason or self.normal_end:
            return
        started = time.monotonic_ns()
        self.last_symbol_mono[sym] = time.monotonic()
        p = self.call('rh', RH + f'/rhj/prices/{sym}')
        if self.stop or self.normal_end:
            return
        rh = normalize_rh(sym, p, self.assets.get(sym, {}))
        age = age_ms(rh['source_time'], rh['recv_time'])
        rh['age_ms'] = age
        rh['actual_symbol_interval_seconds'] = self.last_symbol_mono[sym] - previous if previous is not None else UNKNOWN
        rh['target_symbol_interval_seconds'] = self.interval
        save(self.out / 'normalized.jsonl', {
            'kind': 'rh_quote',
            **rh,
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })
        mid = mids['raw'].get('xyz:' + sym, UNKNOWN) if isinstance(mids['raw'], dict) else UNKNOWN
        save(self.out / 'normalized.jsonl', {
            'kind': 'hl_xyz_mid',
            'symbol': sym,
            'mid': mid,
            'source_time': UNKNOWN,
            'recv_time': mids['recv_time'],
            'monotonic_ns': mids['monotonic_ns'],
            'roundtrip_ns': mids['roundtrip_ns'],
            'http_status': mids['http_status'],
            'identity_valid': finite_positive(mid),
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })
        mark = UNKNOWN
        try:
            idx = [i for i, u in enumerate(meta['raw'][0]['universe']) if u.get('name') == 'xyz:' + sym]
            if len(idx) != 1:
                raise ValueError('HL xyz identity is not unique')
            mark = meta['raw'][1][idx[0]].get('markPx', UNKNOWN)
        except Exception:
            pass
        save(self.out / 'normalized.jsonl', {
            'kind': 'hl_xyz_mark',
            'symbol': sym,
            'mark': mark,
            'source_time': UNKNOWN,
            'recv_time': meta['recv_time'],
            'monotonic_ns': meta['monotonic_ns'],
            'roundtrip_ns': meta['roundtrip_ns'],
            'http_status': meta['http_status'],
            'identity_valid': finite_positive(mark),
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })
        l2 = self.call('hl', HL, {'type': 'l2Book', 'coin': 'xyz:' + sym})
        if self.stop or self.normal_end:
            return
        book = l2['raw'] if isinstance(l2['raw'], dict) else {}
        lv = book.get('levels', [])
        bids = lv[0] if len(lv) > 0 else []
        asks = lv[1] if len(lv) > 1 else []
        coin = book.get('coin', UNKNOWN)
        bt = book.get('time')
        source = dt.datetime.fromtimestamp(bt / 1000, dt.timezone.utc).isoformat().replace('+00:00', 'Z') if isinstance(bt, (int, float)) else UNKNOWN
        age = age_ms(source, l2['recv_time'])
        identity = coin == 'xyz:' + sym
        valid = l2['http_status'] == 200 and valid_book(coin, 'xyz:' + sym, source, l2['recv_time'], bids, asks, self.max_age_ms) and not (isinstance(bt, (int, float)) and bt > time.time() * 1000)
        rh_valid = p['http_status'] == 200 and rh['mapping_valid'] and rh['isTradingHalt'] is False and quote_fresh(rh['age_ms'], self.max_age_ms) and finite_positive(rh['bid_share_usd']) and finite_positive(rh['ask_share_usd']) and float(rh['bid_share_usd']) <= float(rh['ask_share_usd'])
        gross = UNKNOWN
        gross2 = UNKNOWN
        if valid and rh_valid and finite_positive(mid) and finite_positive(mark):
            gross = (float(rh['bid_share_usd']) / float(asks[0]['px']) - 1) * 10000
            gross2 = (float(bids[0]['px']) / float(rh['ask_share_usd']) - 1) * 10000
        pool = self.rpc_slot(sym)
        bid_slip = depth_slippage(bids, 'bids', self.target_notional_usd)
        ask_slip = depth_slippage(asks, 'asks', self.target_notional_usd)
        save(self.out / 'normalized.jsonl', {
            'kind': 'hl_executable_quote',
            'symbol': sym,
            'coin': coin,
            'identity_valid': identity,
            'source_time': source,
            'recv_time': l2['recv_time'],
            'monotonic_ns': l2['monotonic_ns'],
            'age_ms': age,
            'roundtrip_ns': l2['roundtrip_ns'],
            'http_status': l2['http_status'],
            'bid': bids[0].get('px', UNKNOWN) if bids else UNKNOWN,
            'ask': asks[0].get('px', UNKNOWN) if asks else UNKNOWN,
            'mark': mark,
            'mid': mid,
            'quote_basis': 'per share; RH raw bid/ask and HL xyz bid/ask',
            'gross_edge_rh_bid_vs_hl_ask': gross,
            'gross_edge_hl_bid_vs_rh_ask': gross2,
            'gross_threshold_bps': self.gross_threshold_bps,
            'net_edge': UNKNOWN,
            'roundtrip_cost': UNKNOWN,
            'cost_threshold_bps': self.cost_threshold_bps,
            'net_threshold_bps': self.net_threshold_bps,
            'pool_quote_per_token': pool.get('quote_per_token', UNKNOWN),
            'pool_quote_per_share': (pool.get('quote_per_token') / float(rh['currentMultiplier']) if pool.get('quote_per_token') != UNKNOWN and finite_positive(rh.get('currentMultiplier')) else UNKNOWN),
            'pool_quote_per_share_asset': pool.get('quote_asset', UNKNOWN),
            'pool_layout': pool.get('layout', UNKNOWN),
            'pool_word_count': pool.get('word_count', UNKNOWN),
            'pool_quote_asset': pool.get('quote_asset', UNKNOWN),
            'pool_price_usd': UNKNOWN,
            'status': 'GROSS_ONLY' if gross != UNKNOWN else 'UNKNOWN',
            'taker_fee': UNKNOWN,
            'depth_slippage': {
                'bid_bps': bid_slip['slippage_bps'],
                'ask_bps': ask_slip['slippage_bps'],
                'bid_visible_depth_usd': bid_slip['visible_depth_usd'],
                'ask_visible_depth_usd': ask_slip['visible_depth_usd'],
                'target_notional_usd': self.target_notional_usd if self.target_notional_usd is not None else UNKNOWN,
                'target_covered': bid_slip['covers_target'] and ask_slip['covers_target'],
            },
            'cycle_elapsed_ns': time.monotonic_ns() - started,
            'state_source': self.state_source,
            'source_selection': self.active_source_label,
            'selection_id': self.current_selection_id,
        })

    def run(self):
        self.setup()
        n = 0
        target = time.monotonic()
        while not self.stop_reason and (not self.max_cycles or n < self.max_cycles):
            if self.window_end and dt.datetime.now(dt.timezone.utc) >= dt.datetime.fromisoformat(self.window_end.replace('Z', '+00:00')):
                self.normal_end = True
                break
            if self.window_start and dt.datetime.now(dt.timezone.utc) < dt.datetime.fromisoformat(self.window_start.replace('Z', '+00:00')):
                time.sleep(min(1, (dt.datetime.fromisoformat(self.window_start.replace('Z', '+00:00')) - dt.datetime.now(dt.timezone.utc)).total_seconds()))
                continue
            target = time.monotonic()
            self.cycle()
            n += 1
            if self.stop_reason or self.normal_end or (self.max_cycles and n >= self.max_cycles):
                break
            self.stop_event.wait(max(0, target + self.interval - time.monotonic()))

        if not self.stop_reason and not self.normal_end:
            self.normal_end = True

        rows = []
        f = self.out / 'normalized.jsonl'
        if f.exists():
            for line in f.read_text().splitlines():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass

        valid_pool_rows = [r for r in rows if r.get('kind') == 'pool_slot0' and r.get('status') == 'OK']
        if self.symbols and not valid_pool_rows and not self.stop_reason:
            self.stop_reason = {'event': 'ALL_POOL_READS_INVALID', 'selected_symbols': len(self.symbols)}

        assessment = assess_window(rows, net_threshold=self.net_threshold_bps)
        assessment.update({
            'computed_utc': utc(),
            'stop_reason': self.stop_reason,
            'normal_end': self.normal_end,
            'state_source': self.state_source,
            'active_source': self.active_source_label,
            'criteria': {'net_edge_gt_2x_roundtrip_cost': True, 'same_direction_min': 4, 'weekend_denominator': 6},
        })
        (self.out / 'assessment.json').write_text(json.dumps(assessment, indent=2) + '\n')
        return n

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', default='out/lb/run')
    p.add_argument('--interval', type=float, default=15)
    p.add_argument('--cycles', type=int, default=0)
    p.add_argument('--max-symbols', type=int, default=6)
    p.add_argument('--window-start')
    p.add_argument('--window-end')
    p.add_argument('--max-age-ms', type=float, default=15000)
    p.add_argument('--target-notional-usd', type=float)
    p.add_argument('--assets-file', default='out/lb/high-20261011/selected-assets.json')
    p.add_argument('--routes-file', default='out/lb/preflight/routes.json')
    p.add_argument('--gross-threshold-bps', type=float, default=0)
    p.add_argument('--net-threshold-bps', type=float, default=0)
    p.add_argument('--cost-threshold-bps', type=float, default=0)
    p.add_argument('--state-source', choices=['key2', 'auto'], default=None)
    p.add_argument('--budget-file')
    p.add_argument('--max-budget-cu', type=int, default=150000)
    p.add_argument('--max-run-http', type=int, default=500)
    p.add_argument('--run-id', default=None)
    x = p.parse_args()

    if not 15 <= x.interval <= 20:
        p.error('interval must be within 15..20 seconds')
    if not 6 <= x.max_symbols <= 8:
        p.error('max-symbols must be within 6..8')
    if not (1 <= x.max_budget_cu <= 150000):
        p.error('max-budget-cu must be within 1..150000')
    if x.max_run_http <= 0:
        p.error('max-run-http must be positive')
    if x.state_source in ('key2', 'auto') and not x.budget_file:
        p.error('--budget-file is required when --state-source is specified')

    o = Observer(
        x.out,
        interval=x.interval,
        max_cycles=x.cycles,
        window_start=x.window_start,
        window_end=x.window_end,
        max_age_ms=x.max_age_ms,
        gross_threshold_bps=x.gross_threshold_bps,
        net_threshold_bps=x.net_threshold_bps,
        cost_threshold_bps=x.cost_threshold_bps,
        target_notional_usd=x.target_notional_usd,
        assets_file=x.assets_file,
        routes_file=x.routes_file,
        max_symbols=x.max_symbols,
        state_source=x.state_source,
        budget_file=x.budget_file,
        max_budget_cu=x.max_budget_cu,
        max_run_http=x.max_run_http,
        run_id=x.run_id,
    )
    signal.signal(signal.SIGTERM, lambda *_: (setattr(o, 'normal_end', True), o.stop_event.set()))
    n = o.run()
    f = o.out / 'normalized.jsonl'
    print(json.dumps({
        'cycles': n,
        'stopped_on_429': bool(o.stop_reason and o.stop_reason.get('event') == 'STOP_429'),
        'normal_end': o.normal_end,
        'stop_reason': o.stop_reason,
        'out': str(o.out),
        'sha256': hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None,
    }))
    return 2 if o.stop_reason else 0

if __name__ == '__main__':
    raise SystemExit(main())
