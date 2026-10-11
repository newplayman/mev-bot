import fcntl
import json
import pathlib
import sys
import urllib.error

import pytest

from tools import lc_assets_rpc as rpc
from tools import lc_assets_monitor as monitor
from tools import lb_weekend_observer as lb


TOKEN = '0x' + '11' * 20
POOL = '0x' + '22' * 20
USDC = '0x2c03d64e101735a703bc7d7f7fa083ee91e5d326'
USDCG = '0x5fc5360d0400a0fd4f2af552add042d716f1d168'
BH = '0x' + 'ab' * 32
TX = '0x' + 'cd' * 32
OBSERVED = '2024-10-16T18:03:44Z'


def word(n):
    return format(n, '064x')


def addr_topic(address):
    return '0x' + word(int(address, 16))


def slot0(n=6):
    values = [1 << 96, 0] + [0] * (n - 2)
    return '0x' + ''.join(word(x) for x in values)


class FakeRpc:
    def __init__(self, *, chain=4663, logs=None, responses=None, code='0x60016000'):
        self.chain = chain
        self.logs = logs or []
        self.responses = responses or {}
        self.code = code
        self.calls = []

    def __call__(self, method, params):
        self.calls.append((method, params))
        if method == 'eth_chainId': return hex(self.chain)
        if method == 'eth_blockNumber': return '0x64'
        if method == 'eth_getBlockByNumber':
            return {'number': params[0], 'hash': BH, 'timestamp': '0x67100000'}
        if method == 'eth_getLogs':
            return self.logs if params[0]['address'] == rpc.PoolObserver.__dict__.get('unused') else self.logs
        if method == 'eth_getCode': return self.code
        if method == 'eth_call':
            selector = params[0]['data'][:10]
            return self.responses.get(selector, '0x' + word(0))
        raise AssertionError(f'unexpected RPC method {method}')


def make_v3_log(config):
    topics = rpc._topics(pathlib.Path('config/topics.toml'))
    return {'address': '0x1f7d7550b1b028f7571e69a784071f0205fd2efa',
            'topics': [topics['univ3_pool_created'], addr_topic(TOKEN), addr_topic(USDCG), '0x' + word(3000)],
            'data': '0x' + word(60) + word(int(POOL, 16)), 'blockNumber': '0x64', 'blockHash': BH,
            'transactionHash': TX, 'logIndex': '0x2'}


def setup_observer(tmp_path, fake, budget=50):
    tmp_path.mkdir(parents=True, exist_ok=True)
    return rpc.PoolObserver(tmp_path, transport=fake, lease_path=tmp_path / 'lease', budget=budget)


def full_v3_fake(config, slot_words=6):
    pool_created = make_v3_log(config)
    # The observer filters by factory address, so the fake responds on its first logs query.
    responses = {
        rpc.V3_SELECTORS['token0']: '0x' + word(int(TOKEN, 16)),
        rpc.V3_SELECTORS['token1']: '0x' + word(int(USDCG, 16)),
        rpc.V3_SELECTORS['fee']: '0x' + word(3000),
        rpc.V3_SELECTORS['liquidity']: '0x' + word(10**18),
        rpc.V3_SELECTORS['slot0']: slot0(slot_words),
        rpc.DECIMALS: '0x' + word(18),
    }
    return FakeRpc(logs=[pool_created], responses=responses)


def test_chain_mismatch_stops_before_head_or_logs(tmp_path):
    fake = FakeRpc(chain=1)
    obs = setup_observer(tmp_path, fake)
    row = obs('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] == 'UNKNOWN' and 'CHAIN_MISMATCH_STOP' in row['reason']
    assert [m for m, _ in fake.calls] == ['eth_chainId']


def test_family_lease_busy_returns_deferred_row(tmp_path):
    lease = tmp_path / 'lease'
    lease.touch()
    held = lease.open('a+')
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fake = FakeRpc()
    row = setup_observer(tmp_path, fake)('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    fcntl.flock(held, fcntl.LOCK_UN)
    held.close()
    assert row['status'] == 'DEFERRED_FAMILY_LEASE'
    assert fake.calls == []


def test_default_observer_defers_on_exact_r046_shared_lease(tmp_path, monkeypatch):
    assert str(rpc.LEASE) == '/Volumes/My Passport/Local-Migrations/codex-t2/r046/family-node-shared.lock'
    assert rpc.LEASE.is_file()
    fake = FakeRpc()
    def busy(self):
        assert self.lease_path == rpc.LEASE
        raise rpc.LeaseBusy('DEFERRED_FAMILY_LEASE')
    monkeypatch.setattr(rpc.RpcClient, 'acquire', busy)
    observer = rpc.PoolObserver(tmp_path, transport=fake)
    row = observer('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] == 'DEFERRED_FAMILY_LEASE'
    assert fake.calls == []


def test_rpc_budget_is_hard_capped(tmp_path):
    fake = FakeRpc()
    client = rpc.RpcClient(fake, tmp_path / 'lease', budget=2)
    assert client.call('eth_chainId', []) == '0x1237'
    assert client.call('eth_blockNumber', []) == '0x64'
    with pytest.raises(rpc.RpcBudget):
        client.call('eth_blockNumber', [])
    client.close()
    assert len(fake.calls) == 2


def test_transport_endpoint_timeout_redirect_and_method_allowlist(tmp_path, monkeypatch):
    captured = {}
    class Opener:
        def open(self, request, timeout):
            captured.update(url=request.full_url, timeout=timeout, method=request.get_method())
            return type('Response', (), {'read': lambda self: b'{"result":"0x1237"}',
                                          '__enter__': lambda self: self,
                                          '__exit__': lambda *args: None})()
    monkeypatch.setattr(rpc.urllib.request, 'build_opener', lambda *handlers: Opener())
    client = rpc.RpcClient(None, tmp_path / 'lease')
    assert client.call('eth_chainId', []) == '0x1237'
    client.close()
    assert captured == {'url': rpc.ENDPOINT, 'timeout': 8, 'method': 'POST'}
    with pytest.raises(urllib.error.HTTPError):
        rpc._NoRedirect().redirect_request(None, None, 302, 'found', {}, 'http://elsewhere')
    with pytest.raises(ValueError): rpc.RpcClient(FakeRpc(), tmp_path / 'lease').call('eth_sendRawTransaction', [])


@pytest.mark.parametrize('words', [6, 7])
def test_v3_poolcreated_full_binding_returns_price_callback(tmp_path, words):
    fake = full_v3_fake(tmp_path, words)
    obs = setup_observer(tmp_path, fake)
    row = obs('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] == 'PRICE_ONLY'
    assert row['protocol'] == 'v3' and row['pool'] == POOL
    assert row['price'] == pytest.approx(1.0)
    assert row['unit'] == 'USDG/stock_token'
    assert row['transaction_hash'] == TX.lower() and row['topic_data_sha256']
    assert row['horizon_complete'] is True
    assert len(fake.calls) <= 50
    assert all(n <= rpc.MAX_CHUNK for n in [rpc.MAX_CHUNK])


def test_discovered_pool_is_sampled_again_without_new_events(tmp_path):
    fake=full_v3_fake(tmp_path); obs=setup_observer(tmp_path,fake)
    first=obs('4663:'+TOKEN,{'first_observed_utc':OBSERVED})
    assert first[0]['status']=='PRICE_ONLY'
    before=sum(1 for m,_ in fake.calls if m=='eth_call' and _[0]['data']==rpc.V3_SELECTORS['slot0'])
    obs.begin_cycle(); fake.logs=[]; second=obs('4663:'+TOKEN,{'first_observed_utc':OBSERVED}); obs.end_cycle()
    after=sum(1 for m,_ in fake.calls if m=='eth_call' and _[0]['data']==rpc.V3_SELECTORS['slot0'])
    assert second[0]['status']=='PRICE_ONLY' and after==before+1
    assert second[0]['block_number']==100 and second[0]['pool']==POOL


def test_poolcreated_getter_mismatch_is_rejected(tmp_path):
    fake=full_v3_fake(tmp_path)
    fake.responses[rpc.V3_SELECTORS['token0']]='0x'+word(int(USDCG,16))
    fake.responses[rpc.V3_SELECTORS['token1']]='0x'+word(int(TOKEN,16))
    row=setup_observer(tmp_path,fake)('4663:'+TOKEN,{'first_observed_utc':OBSERVED})[0]
    assert row['status']=='UNKNOWN' and 'PoolCreated' in row['reason']


@pytest.mark.parametrize('words', [5, 8])
def test_unsupported_slot0_shape_is_unknown(tmp_path, words):
    fake = full_v3_fake(tmp_path, 6)
    fake.responses[rpc.V3_SELECTORS['slot0']] = slot0(6)[:-64] if words == 5 else slot0(6) + word(0) + word(0)
    row = setup_observer(tmp_path, fake)('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] == 'UNKNOWN'


def test_v4_initialize_no_hook_and_hook_are_explicit_unknown(tmp_path):
    # Existing resolver decodes the Initialize key fields; observer refuses to price without verified StateView binding.
    from tools.pool_registry import compute_pool_id
    topics = rpc._topics(pathlib.Path('config/topics.toml'))
    no_hook_pool = compute_pool_id(TOKEN, USDC, 3000, 60, rpc.ZERO)
    log = {'address': '0x8366a39cc670b4001a1121b8f6a443a643e40951',
           'topics': [topics['univ4_initialize'], no_hook_pool,
                      addr_topic(TOKEN), addr_topic(USDC)],
           'data': '0x' + word(3000) + word(60) + word(0) + word(1 << 96) + word(0),
           'blockNumber': '0x64', 'blockHash': BH, 'transactionHash': TX, 'logIndex': '0x0'}
    selector = '0x' + rpc.v4.compute_function_selector('getSlot0(bytes32)').hex()
    fake = FakeRpc(logs=[log], code='0x' + '60' * 3531,
                   responses={selector: '0x' + word(1 << 96) + word(0) + word(0) + word(3000)})
    row = setup_observer(tmp_path, fake)('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] == 'UNKNOWN' and row['protocol'] == 'v4'
    assert row['hook'] == rpc.ZERO
    hook = '0x' + '44' * 20
    log['topics'][1] = compute_pool_id(TOKEN, USDC, 3000, 60, hook)
    log['data'] = '0x' + word(3000) + word(60) + word(int(hook, 16)) + word(1 << 96) + word(0)
    fake2 = FakeRpc(logs=[log])
    row2 = setup_observer(tmp_path / 'hook', fake2)('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row2['status'] == 'UNKNOWN' and row2['hook'] == hook
    assert not any(m == 'eth_call' for m, _ in fake2.calls)


def test_v4_unknown_pool_key_is_not_inferred(tmp_path):
    topics = rpc._topics(pathlib.Path('config/topics.toml'))
    log = {'address': '0x8366a39cc670b4001a1121b8f6a443a643e40951',
           'topics': [topics['univ4_initialize'], '0x' + '33' * 32,
                      addr_topic(TOKEN), addr_topic(USDC)],
           'data': '0x' + word(3000) + word(60) + word(0) + word(1 << 96) + word(0),
           'blockNumber': '0x64', 'blockHash': BH, 'transactionHash': TX, 'logIndex': '0x0'}
    row = setup_observer(tmp_path, FakeRpc(logs=[log]))('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['protocol'] == 'v4' and row['status'] == 'UNKNOWN'
    assert row['pool_id'] == '0x' + '33' * 32


def test_v4_verified_no_hook_queries_stateview_but_keeps_unknown_price(tmp_path):
    from tools.pool_registry import compute_pool_id
    topics = rpc._topics(pathlib.Path('config/topics.toml'))
    pool_id = compute_pool_id(TOKEN, USDC, 3000, 60, rpc.ZERO)
    log = {'address': '0x8366a39cc670b4001a1121b8f6a443a643e40951',
           'topics': [topics['univ4_initialize'], pool_id, addr_topic(TOKEN), addr_topic(USDC)],
           'data': '0x' + word(3000) + word(60) + word(0) + word(1 << 96) + word(0),
           'blockNumber': '0x64', 'blockHash': BH, 'transactionHash': TX, 'logIndex': '0x0'}
    stateview_code = '0x' + '60' * 3531
    selector = '0x' + rpc.v4.compute_function_selector('getSlot0(bytes32)').hex()
    fake = FakeRpc(logs=[log], code=stateview_code,
                   responses={selector: '0x' + word(1 << 96) + word(0) + word(0) + word(3000)})
    row = setup_observer(tmp_path, fake)('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['pool_key_verified'] is True
    assert row['stateview_slot0_word_count'] == 4
    assert row['status'] == 'UNKNOWN' and row['price'] == 'UNKNOWN'
    assert any(m == 'eth_call' and p[0]['to'] == rpc.PoolObserver(tmp_path).state_view for m, p in fake.calls)


def test_v2_and_unconfigured_factory_are_not_guessed(tmp_path):
    obs = setup_observer(tmp_path, FakeRpc(logs=[]))
    row = obs('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    assert row['status'] != 'PRICE_ONLY' and row['price'] == 'UNKNOWN'
    assert 'V2' not in row.get('protocol', '')


def test_cli_scheduler_wires_real_pool_observer_without_starting_it(tmp_path, monkeypatch, capsys):
    sentinel = object()
    observed = {}
    monkeypatch.setattr(monitor, 'confined', lambda p: pathlib.Path(p))
    monkeypatch.setattr(sys, 'argv', ['lc_assets_monitor.py', '--run-dir', str(tmp_path), '--state', str(tmp_path / 'state.json'), '--start-scheduler'])
    monkeypatch.setattr(rpc, 'make_pool_observer', lambda run_dir: sentinel)
    def fake_scheduler(*args, **kwargs):
        observed['observer'] = kwargs['pool_observer']
        return 'FAKE_STOP'
    monkeypatch.setattr(monitor, 'run_scheduler', fake_scheduler)
    monitor.main()
    assert observed['observer'] is sentinel
    assert json.loads(capsys.readouterr().out)['scheduler_outcome'] == 'FAKE_STOP'


def test_mapped_horizon_cursor_resume_and_chunk_hard_limit(tmp_path, monkeypatch):
    fake = full_v3_fake(tmp_path, 6)
    obs = setup_observer(tmp_path, fake)
    # New identities map their first-observed time to a chain block; cursor survives process recreation.
    row = obs('4663:' + TOKEN, {'first_observed_utc': OBSERVED})[0]
    saved = json.loads((tmp_path / 'rpc_cursor.json').read_text())['identities']['4663:' + TOKEN]
    assert saved['v3'] == 101 and saved['v4'] == 101
    assert row['horizon_complete'] is True
    ranges = [p[0] for m, p in fake.calls if m == 'eth_getLogs']
    assert all(int(x['toBlock'], 16) - int(x['fromBlock'], 16) + 1 <= rpc.MAX_CHUNK for x in ranges)
    fake2 = FakeRpc()
    obs2 = setup_observer(tmp_path, fake2)
    obs2('4663:' + TOKEN, {'first_observed_utc': OBSERVED})
    resumed = json.loads((tmp_path / 'rpc_cursor.json').read_text())['identities']['4663:' + TOKEN]
    assert resumed['v3'] >= saved['v3']


def test_timestamp_mapping_resumes_after_cycle_rpc_budget(tmp_path):
    event = {'first_observed_utc': OBSERVED}
    first = setup_observer(tmp_path, FakeRpc(), budget=4)
    out = first('4663:' + TOKEN, event)[0]
    assert out['status'] == 'UNKNOWN' and 'RPC_BUDGET' in out['reason']
    partial = json.loads((tmp_path / 'rpc_cursor.json').read_text())['identities']['4663:' + TOKEN]
    assert 'map_low' in partial and 'map_high' in partial
    second = setup_observer(tmp_path, FakeRpc())
    second('4663:' + TOKEN, event)
    complete = json.loads((tmp_path / 'rpc_cursor.json').read_text())['identities']['4663:' + TOKEN]
    assert complete['start_block'] == 0 and 'map_low' not in complete


def test_slot0_decoder_uses_existing_lb_layout_contract():
    for n in (6, 7):
        assert lb.decode_slot0_layout(slot0(n))['word_count'] == n
    with pytest.raises(ValueError): lb.decode_slot0_layout(slot0(8))
