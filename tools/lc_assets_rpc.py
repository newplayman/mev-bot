#!/usr/bin/env python3
"""Bounded, leased, read-only RH pool observer for lc_assets_monitor."""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import pathlib
import tomllib
import urllib.error
import urllib.request

from tools import lb_weekend_observer as lb
from tools import v4_poolkey_resolver as v4

ENDPOINT = 'http://192.168.3.111:8547'
CHAIN_ID = 4663
LEASE = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/r046/family-node-shared.lock')
ALLOWED_METHODS = frozenset({'eth_chainId', 'eth_blockNumber', 'eth_getLogs', 'eth_getCode', 'eth_call', 'eth_getBlockByNumber', 'eth_getTransactionReceipt'})
MAX_REQUESTS = 50
MAX_CHUNK = 10_000
ZERO = '0x' + '0' * 40
V3_SELECTORS = {'token0': '0x0dfe1681', 'token1': '0xd21220a7', 'fee': '0xddca3f43', 'liquidity': '0x1a686502', 'slot0': '0x3850c7bd'}
DECIMALS = '0x313ce567'


def _hexint(value):
    return int(value, 16) if isinstance(value, str) else int(value)


def _address_word(value):
    return '0x' + format(int(value, 16), '064x')


def _word_address(word):
    raw = word[2:] if word.startswith('0x') else word
    if len(raw) != 64 or int(raw[:24], 16) != 0:
        raise ValueError('invalid ABI address word')
    return '0x' + raw[-40:].lower()


def _words(data, minimum=1):
    if not isinstance(data, str) or not data.startswith('0x') or len(data[2:]) % 64:
        raise ValueError('malformed ABI return')
    out = [data[2+i*64:2+(i+1)*64] for i in range(len(data[2:]) // 64)]
    if len(out) < minimum:
        raise ValueError('short ABI return')
    return out


def _utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace('+00:00', 'Z')


def _topics(path):
    with path.open('rb') as f:
        return tomllib.load(f)['pools']


class RpcBudget(Exception):
    pass


class LeaseBusy(Exception):
    pass


class RpcClient:
    def __init__(self, transport=None, lease_path=LEASE, budget=MAX_REQUESTS):
        self.transport = transport
        self.lease_path = pathlib.Path(lease_path)
        self.budget = budget
        self.requests = 0
        self.lease_fd = None

    def acquire(self):
        if self.lease_fd is not None:
            return
        fd = self.lease_path.open('a+')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fd.close()
            raise LeaseBusy('DEFERRED_FAMILY_LEASE')
        self.lease_fd = fd

    def close(self):
        if self.lease_fd is not None:
            fcntl.flock(self.lease_fd, fcntl.LOCK_UN)
            self.lease_fd.close()
            self.lease_fd = None

    def call(self, method, params):
        if method not in ALLOWED_METHODS:
            raise ValueError('RPC method not allowlisted')
        if self.requests >= self.budget:
            raise RpcBudget('RPC_BUDGET_EXHAUSTED')
        self.acquire()
        self.requests += 1
        payload = json.dumps({'jsonrpc': '2.0', 'id': self.requests, 'method': method, 'params': params}).encode()
        if self.transport is not None:
            result = self.transport(method, params)
        else:
            req = urllib.request.Request(ENDPOINT, payload, {'Content-Type': 'application/json'}, method='POST')
            opener = urllib.request.build_opener(_NoRedirect())
            try:
                with opener.open(req, timeout=8) as response:
                    result = json.loads(response.read())
            except (urllib.error.URLError, TimeoutError, ValueError):
                raise RuntimeError('RPC_TRANSPORT_OR_RESPONSE_ERROR') from None
        if isinstance(result, dict) and 'error' in result:
            raise RuntimeError('RPC error')
        return result.get('result') if isinstance(result, dict) and 'result' in result else result


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(ENDPOINT, code, 'redirect forbidden', headers, fp)


class PoolObserver:
    """Callable suitable for run_scheduler; cursor advances incrementally per family."""
    def __init__(self, run_dir, *, transport=None, lease_path=LEASE, config_dir=None, budget=MAX_REQUESTS):
        self.run_dir = pathlib.Path(run_dir)
        self.cursor_path = self.run_dir / 'rpc_cursor.json'
        self.transport = transport
        self.lease_path = lease_path
        self.config_dir = pathlib.Path(config_dir or pathlib.Path(__file__).resolve().parents[1] / 'config')
        self.budget = budget
        self.client = None
        self.chain_ok = False
        self.head = None
        self.head_row = None
        self.topic = _topics(self.config_dir / 'topics.toml')
        with (self.config_dir / 'contracts.toml').open('rb') as f:
            self.contracts = tomllib.load(f)
        self.v3_factory = self.contracts['protocols']['uniswap_v3']['factory'].lower()
        self.v4_manager = self.contracts['protocols']['uniswap_v4']['pool_manager'].lower()
        self.state_view = self.contracts['protocols']['uniswap_v4']['state_view'].lower()
        self.quote_tokens = {x['address'].lower(): x for x in self.contracts['tokens'].values()}
        self.routes = {}

    def _rpc(self, method, params):
        return self.client.call(method, params)

    def _start(self):
        if self.client is None:
            self.client = RpcClient(self.transport, self.lease_path, self.budget)
        if self.head is not None:
            return
        chain = _hexint(self._rpc('eth_chainId', []))
        if chain != CHAIN_ID:
            raise RuntimeError('CHAIN_MISMATCH_STOP')
        self.chain_ok = True
        self.head = _hexint(self._rpc('eth_blockNumber', []))
        self.head_row = self._rpc('eth_getBlockByNumber', [hex(self.head), False])
        if not isinstance(self.head_row, dict) or not self.head_row.get('hash') or not self.head_row.get('timestamp'):
            raise RuntimeError('HEAD_BLOCK_INCOMPLETE')

    def _cursor(self):
        try:
            value = json.loads(self.cursor_path.read_text())
            return value if isinstance(value.get('identities'), dict) else {'identities': {}}
        except (FileNotFoundError, ValueError): return {'identities': {}}

    def _save_cursor(self, value):
        self.cursor_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.cursor_path.with_suffix('.tmp')
        temp.write_text(json.dumps(value, sort_keys=True) + '\n')
        os.replace(temp, self.cursor_path)

    def _scan_family(self, family, address, topic0, start, asset):
        if start is None:
            return [], self.head, False
        rows = []
        cursor = start
        complete = True
        while cursor <= self.head:
            end = min(cursor + MAX_CHUNK - 1, self.head)
            token_topic = _address_word(asset)
            topic_filters = ([topic0, token_topic, None], [topic0, None, token_topic])
            chunk_rows = []
            try:
                for topics in topic_filters:
                    logs = self._rpc('eth_getLogs', [{'fromBlock': hex(cursor), 'toBlock': hex(end), 'address': address, 'topics': topics}])
                    if not isinstance(logs, list):
                        raise ValueError('eth_getLogs did not return a list')
                    chunk_rows.extend(logs)
            except RpcBudget:
                complete = False
                break
            # Same log can match either indexed currency position.
            unique = {(str(x.get('blockHash')).lower(), str(x.get('transactionHash')).lower(), str(x.get('logIndex')).lower()): x for x in chunk_rows if isinstance(x, dict)}
            rows.extend(unique.values())
            cursor = end + 1
        return rows, cursor, complete

    def _event_identity(self, log, protocol, pool):
        try:
            bn = _hexint(log['blockNumber'])
            return {'protocol': protocol, 'pool': pool, 'block_number': bn, 'block_hash': log['blockHash'].lower(),
                    'transaction_hash': log['transactionHash'].lower(), 'log_index': _hexint(log['logIndex']),
                    'topic_data_sha256': hashlib.sha256((json.dumps(log.get('topics', []), separators=(',', ':')) + str(log.get('data', ''))).encode()).hexdigest()}
        except Exception:
            return None

    def _binding_v3(self, pool, asset_address, block_tag=None, expected=None):
        block_tag = block_tag or hex(self.target_block)
        code = self._rpc('eth_getCode', [pool, block_tag])
        if not isinstance(code, str) or code in ('0x', '0x0'):
            raise ValueError('pool code empty')
        values = {name: self._rpc('eth_call', [{'to': pool, 'data': selector}, block_tag]) for name, selector in V3_SELECTORS.items()}
        token0, token1 = _word_address(_words(values['token0'])[0]), _word_address(_words(values['token1'])[0])
        fee, liquidity = int(_words(values['fee'])[0], 16), int(_words(values['liquidity'])[0], 16)
        if asset_address not in (token0, token1) or not liquidity:
            raise ValueError('pool token/liquidity binding failed')
        if fee > 1_000_000:
            raise ValueError('invalid pool fee')
        if expected and (token0 != expected['token0'] or token1 != expected['token1'] or fee != expected['fee']):
            raise ValueError('PoolCreated token/fee differs from current pool getters')
        dec0 = int(_words(self._rpc('eth_call', [{'to': token0, 'data': DECIMALS}, block_tag]))[0], 16)
        dec1 = int(_words(self._rpc('eth_call', [{'to': token1, 'data': DECIMALS}, block_tag]))[0], 16)
        if not 0 <= dec0 <= 36 or not 0 <= dec1 <= 36:
            raise ValueError('token decimals unsupported')
        rawslot = values['slot0']; decoded = lb.decode_slot0_layout(rawslot)
        quote = token0 if token1 == asset_address else token1
        if quote not in self.quote_tokens:
            raise ValueError('quote token has no configured unit')
        route = {'asset': asset_address, 'live_token0': token0, 'live_token1': token1,
                 'expected_token0': expected['token0'] if expected else token0, 'expected_token1': expected['token1'] if expected else token1, 'quote_address': quote,
                 'decimals0': dec0, 'decimals1': dec1,
                 'checks': {'code_nonempty': True, 'token0_match': True, 'token1_match': True,
                            'fee_match': True, 'liquidity_positive': True, 'slot0_decoded': True,
                            'chain_4663': self.chain_ok, 'factory_identity': True}}
        price = lb.pool_quote_per_token(route, rawslot)
        return {'token0': token0, 'token1': token1, 'fee': fee, 'liquidity': liquidity,
                'decimals0': dec0, 'decimals1': dec1, 'slot0': rawslot, 'price': price,
                'unit': self.quote_tokens[quote]['symbol'] + '/stock_token', 'route': route, 'tick': decoded['tick']}

    def __call__(self, identity, event):
        standalone = self.client is None
        if standalone and self.transport is None:
            return {'status': 'UNKNOWN', 'reason': 'RPC_REQUIRES_SCHEDULER_LAUNCH'}
        try:
            return self._observe(identity, event)
        except LeaseBusy:
            return [{'status': 'DEFERRED_FAMILY_LEASE', 'reason': 'DEFERRED_FAMILY_LEASE'}]
        except RpcBudget:
            return [{'status': 'UNKNOWN', 'reason': 'RPC_BUDGET_EXHAUSTED'}]
        except Exception as exc:
            return [{'status': 'UNKNOWN', 'reason': f'{type(exc).__name__}: {exc}'}]
        finally:
            if self.client and standalone:
                self.client.close()
                self.client = None

    def begin_cycle(self):
        if self.client:
            self.client.close()
        self.client = RpcClient(self.transport, self.lease_path, self.budget)
        self.chain_ok = False
        self.head = None
        self.head_row = None

    def end_cycle(self):
        if self.client:
            self.client.close()
            self.client = None

    def _observe(self, identity, event):
        self._start()
        asset = identity.split(':', 1)[1].lower()
        saved = self._cursor()
        cursor = saved['identities'].setdefault(identity, {'v3': None, 'v4': None, 'pools': {}})
        cursor.setdefault('pools', {})
        # Locate the first chain block at/after the API identity's first-observed time.
        # Persist the binary-search bracket so a tight cycle budget can resume it.
        if cursor.get('start_block') is None:
            stamp = dt.datetime.fromisoformat(event['first_observed_utc'].replace('Z', '+00:00')).timestamp()
            if _hexint(self.head_row['timestamp']) < stamp:
                cursor['start_block'] = self.head + 1
                cursor['timestamp_mapping_complete'] = False
            else:
                cursor.setdefault('map_low', 0)
                cursor.setdefault('map_high', self.head)
                cursor.setdefault('map_head', self.head)
                if cursor['map_head'] != self.head:
                    cursor.update(map_low=0, map_high=self.head, map_head=self.head)
                while cursor['map_low'] < cursor['map_high']:
                    mid = (cursor['map_low'] + cursor['map_high']) // 2
                    block = self._rpc('eth_getBlockByNumber', [hex(mid), False])
                    if not isinstance(block, dict) or not block.get('timestamp'):
                        raise ValueError('timestamp-to-block lookup incomplete')
                    if _hexint(block['timestamp']) < stamp:
                        cursor['map_low'] = mid + 1
                    else:
                        cursor['map_high'] = mid
                    self._save_cursor(saved)
                cursor['start_block'] = cursor['map_low']
                cursor['timestamp_mapping_complete'] = True
                cursor.pop('map_low', None); cursor.pop('map_high', None); cursor.pop('map_head', None)
            self._save_cursor(saved)
        for family in ('v3', 'v4'):
            if cursor[family] is None:
                cursor[family] = cursor['start_block']
        v3logs, v3next, v3complete = self._scan_family('v3', self.v3_factory, self.topic['univ3_pool_created'], cursor['v3'], asset)
        v4logs, v4next, v4complete = self._scan_family('v4', self.v4_manager, self.topic['univ4_initialize'], cursor['v4'], asset)
        cursor.update(v3=v3next, v4=v4next)
        self._save_cursor(saved)
        matches = []
        for log in v3logs:
            try:
                if log.get('address', '').lower() != self.v3_factory: continue
                t = log['topics']; t0 = _word_address(t[1]); t1 = _word_address(t[2])
                words = _words(log.get('data', ''), 2)
                pool = _word_address('0x' + words[1])
                if asset in (t0, t1): matches.append(('v3', log, pool, {'event_fee': int(t[3], 16)}))
            except Exception: continue
        for log in v4logs:
            try:
                if log.get('address', '').lower() != self.v4_manager: continue
                decoded = v4.decode_initialize_log(log)
                if decoded and asset in (decoded['currency0'].lower(), decoded['currency1'].lower()):
                    matches.append(('v4', log, decoded['pool_id'], decoded))
            except Exception: continue
        base = {'block_number': self.head, 'block_hash': self.head_row['hash'].lower(),
                'block_time_utc': _utc(_hexint(self.head_row['timestamp'])), 'factory': self.v3_factory,
                'hook': 'UNKNOWN', 'decimals0': None, 'decimals1': None, 'slot0_sha256': None,
                'price': 'UNKNOWN', 'unit': 'UNKNOWN', 'raw_amount0': None, 'raw_amount1': None,
                'scan_complete': bool(v3complete and v4complete),
                'horizon_complete': bool(v3complete and v4complete and cursor.get('timestamp_mapping_complete')),
                'status': 'UNKNOWN', 'reason': 'no supported V3/V4 pool event matched; V2 and other factories unsupported'}
        for protocol, log, pool, decoded in matches:
            eventid = self._event_identity(log, protocol, pool)
            if eventid is None: continue
            if protocol == 'v3':
                try:
                    e = {'token0': _word_address(log['topics'][1]), 'token1': _word_address(log['topics'][2]), 'fee': _hexint(log['topics'][3])}
                    event_block=self._rpc('eth_getBlockByNumber',[hex(eventid['block_number']),False])
                    if not isinstance(event_block,dict) or event_block.get('hash','').lower()!=eventid['block_hash']:
                        continue
                    cursor['pools'][pool.lower()] = dict(eventid, protocol='v3', pool=pool.lower(), factory=self.v3_factory, hook=ZERO, **e)
                    self._save_cursor(saved)
                except Exception: continue
            else:
                hook = decoded['hooks'].lower()
                key = {'currency0': decoded['currency0'].lower(), 'currency1': decoded['currency1'].lower(), 'fee': decoded['fee'], 'tickSpacing': decoded['tickSpacing'], 'hooks': hook}
                key_ok, computed = v4.verify_pool_key(pool, key)
                cursor['pools'][pool.lower()] = dict(eventid, protocol='v4', pool_id=pool, factory=self.v4_manager, token0=decoded['currency0'].lower(), token1=decoded['currency1'].lower(), fee=decoded['fee'], hook=hook, pool_key_verified=key_ok, computed_pool_id=computed)
                self._save_cursor(saved)
        rows = []
        for pool, binding in sorted(cursor['pools'].items()):
            current = dict(base); current.update(binding)
            current.update(block_number=self.head, block_hash=self.head_row['hash'].lower(), block_time_utc=_utc(_hexint(self.head_row['timestamp'])), raw_amount0=None, raw_amount1=None)
            if binding['protocol'] != 'v3':
                current.update(status='UNKNOWN', price='UNKNOWN', unit='UNKNOWN', reason='V4 StateView layout not supported by required 6/7-word decoder')
                if binding.get('pool_key_verified') and binding.get('hook') == ZERO:
                    code=self._rpc('eth_getCode',[self.state_view,hex(self.head)])
                    expected_len=int(self.contracts['protocols']['uniswap_v4']['state_view_code_len_bytes_verified'])
                    if isinstance(code,str) and len(code[2:])//2==expected_len:
                        selector='0x'+v4.compute_function_selector('getSlot0(bytes32)').hex()
                        raw=self._rpc('eth_call',[{'to':self.state_view,'data':selector+binding['pool_id'][2:]},hex(self.head)])
                        current['stateview_slot0_sha256']=hashlib.sha256(bytes.fromhex(raw[2:])).hexdigest()
                        current['stateview_slot0_word_count']=len(_words(raw,4))
            else:
                try:
                    bound = self._binding_v3(pool, asset, hex(self.head), binding)
                    current.update(token0=bound['token0'], token1=bound['token1'], fee=bound['fee'], decimals0=bound['decimals0'], decimals1=bound['decimals1'], slot0_sha256=hashlib.sha256(bytes.fromhex(bound['slot0'][2:])).hexdigest(), price=bound['price'], unit=bound['unit'], status='PRICE_ONLY', reason='current-head V3 price; raw swap amounts absent')
                except Exception as exc:
                    current.update(status='UNKNOWN', price='UNKNOWN', unit='UNKNOWN', reason=f'V3 binding unknown: {exc}')
            rows.append(current)
        return rows or [base]


def make_pool_observer(run_dir, **kwargs):
    return PoolObserver(run_dir, **kwargs)
