import urllib.request
import json
import time
from eth_utils import keccak

RPC_URL = 'https://mainnet.base.org'
HEADERS = {
    'Content-Type': 'application/json',
    'User-Agent': 'mev-research-m2/1.0'
}

LOG_FILE = 'reports/base_t1b_20261019/M2_MOONWELL_PLATFORM_agy/rpc_log.jsonl'
OUTPUT_FILE = 'reports/base_t1b_20261019/M2_MOONWELL_PLATFORM_agy/m2_onchain.json'

def get_selector(sig):
    return '0x' + keccak(text=sig)[:4].hex()

def encode_address(addr):
    return addr.lower().replace('0x', '').zfill(64)

def rpc_call(method, params):
    req_payload = {
        'jsonrpc': '2.0',
        'id': int(time.time() * 1000),
        'method': method,
        'params': params
    }
    data = json.dumps(req_payload).encode('utf-8')
    req = urllib.request.Request(RPC_URL, data=data, headers=HEADERS)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp_body = resp.read().decode('utf-8')
            res = json.loads(resp_body)
            status_code = resp.status
    except Exception as e:
        res = {'error': str(e)}
        status_code = getattr(e, 'code', 500)
    duration = time.time() - t0

    # Log to rpc_log.jsonl
    log_entry = {
        'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'endpoint': RPC_URL,
        'method': method,
        'params': params,
        'status_code': status_code,
        'duration_s': round(duration, 4),
        'error': res.get('error')
    }
    with open(LOG_FILE, 'a') as f:
        f.write(json.dumps(log_entry) + '\n')

    time.sleep(0.6) # enforce <= 2 req/s
    return res

def main():
    # 1. Get latest block
    res_block = rpc_call('eth_blockNumber', [])
    block_hex = res_block['result']
    block_num = int(block_hex, 16)
    print(f"Target block: {block_num} ({block_hex})")

    calls_data = []

    # Target contracts
    comptroller = '0xfBb21d0380beE3312B33c4353c8936a0F13EF26C'
    mUSDC = '0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22'
    mAERO = '0x73902f619ceb9b31fd8efecf435cbdf89e369ba6'

    # Comptroller calls
    comptroller_methods = [
        ('admin()', 'address'),
        ('pauseGuardian()', 'address'),
        ('borrowCapGuardian()', 'address'),
        ('supplyCapGuardian()', 'address'),
        ('oracle()', 'address'),
        ('liquidationIncentiveMantissa()', 'uint256'),
        ('closeFactorMantissa()', 'uint256')
    ]

    for sig, rtype in comptroller_methods:
        sel = get_selector(sig)
        resp = rpc_call('eth_call', [{'to': comptroller, 'data': sel}, block_hex])
        raw = resp.get('result')
        decoded = None
        if raw and raw != '0x':
            if rtype == 'address':
                decoded = '0x' + raw[-40:]
            elif rtype == 'uint256':
                decoded = str(int(raw, 16))
        calls_data.append({
            'contract_name': 'Comptroller',
            'contract_address': comptroller,
            'method': sig,
            'selector': sel,
            'calldata': sel,
            'block_number': block_num,
            'block_number_hex': block_hex,
            'raw_return': raw,
            'decoded_value': decoded,
            'error': resp.get('error')
        })

    # Admin inspection
    admin_addr = None
    for c in calls_data:
        if c['method'] == 'admin()':
            admin_addr = c['decoded_value']
            break

    if admin_addr:
        code_resp = rpc_call('eth_getCode', [admin_addr, block_hex])
        code_raw = code_resp.get('result', '0x')
        code_len = (len(code_raw) - 2) // 2
        calls_data.append({
            'contract_name': 'Admin_Contract',
            'contract_address': admin_addr,
            'method': 'eth_getCode',
            'selector': None,
            'calldata': None,
            'block_number': block_num,
            'block_number_hex': block_hex,
            'raw_return': code_raw[:66] + f'... (len {len(code_raw)})',
            'decoded_value': {'byte_length': code_len, 'is_contract': code_len > 0},
            'error': code_resp.get('error')
        })

        if code_len > 0:
            for sig, rtype in [
                ('delay()', 'uint256'),
                ('proposalDelay()', 'uint256'),
                ('permissionlessUnpauseTime()', 'uint256'),
                ('wormholeBridge()', 'address'),
                ('owner()', 'address'),
                ('getOwners()', 'address[]'),
                ('getThreshold()', 'uint256')
            ]:
                sel = get_selector(sig)
                resp = rpc_call('eth_call', [{'to': admin_addr, 'data': sel}, block_hex])
                raw = resp.get('result')
                decoded = None
                if raw and raw != '0x':
                    if rtype == 'address':
                        decoded = '0x' + raw[-40:]
                    elif rtype == 'uint256':
                        decoded = str(int(raw, 16))
                calls_data.append({
                    'contract_name': 'Admin_Contract',
                    'contract_address': admin_addr,
                    'method': sig,
                    'selector': sel,
                    'calldata': sel,
                    'block_number': block_num,
                    'block_number_hex': block_hex,
                    'raw_return': raw,
                    'decoded_value': decoded,
                    'error': resp.get('error')
                })

            # Check owner of admin (which is the safe)
            safe_addr = '0x446342af4f3bcd374276891c6bb3411bf2f8779e'
            safe_code_resp = rpc_call('eth_getCode', [safe_addr, block_hex])
            calls_data.append({
                'contract_name': 'Admin_Owner_Safe',
                'contract_address': safe_addr,
                'method': 'eth_getCode',
                'selector': None,
                'calldata': None,
                'block_number': block_num,
                'block_number_hex': block_hex,
                'raw_return': safe_code_resp.get('result'),
                'decoded_value': {'byte_length': (len(safe_code_resp.get('result', '0x')) - 2) // 2},
                'error': safe_code_resp.get('error')
            })

            # safe getOwners()
            sel_owners = get_selector('getOwners()')
            resp_owners = rpc_call('eth_call', [{'to': safe_addr, 'data': sel_owners}, block_hex])
            raw_owners = resp_owners.get('result')
            owners_list = []
            if raw_owners and len(raw_owners) > 130:
                count = int(raw_owners[66:130], 16)
                for i in range(count):
                    start = 130 + i * 64
                    owners_list.append('0x' + raw_owners[start:start+64][-40:])
            calls_data.append({
                'contract_name': 'Admin_Owner_Safe',
                'contract_address': safe_addr,
                'method': 'getOwners()',
                'selector': sel_owners,
                'calldata': sel_owners,
                'block_number': block_num,
                'block_number_hex': block_hex,
                'raw_return': raw_owners,
                'decoded_value': owners_list,
                'error': resp_owners.get('error')
            })

            # safe getThreshold()
            sel_thresh = get_selector('getThreshold()')
            resp_thresh = rpc_call('eth_call', [{'to': safe_addr, 'data': sel_thresh}, block_hex])
            raw_thresh = resp_thresh.get('result')
            decoded_thresh = int(raw_thresh, 16) if raw_thresh else None
            calls_data.append({
                'contract_name': 'Admin_Owner_Safe',
                'contract_address': safe_addr,
                'method': 'getThreshold()',
                'selector': sel_thresh,
                'calldata': sel_thresh,
                'block_number': block_num,
                'block_number_hex': block_hex,
                'raw_return': raw_thresh,
                'decoded_value': decoded_thresh,
                'error': resp_thresh.get('error')
            })

    # mTokens & Comptroller market checks
    tokens = [('mUSDC', mUSDC), ('mAERO', mAERO)]
    mtoken_methods = [
        ('getCash()', 'uint256'),
        ('totalBorrows()', 'uint256'),
        ('totalReserves()', 'uint256'),
        ('reserveFactorMantissa()', 'uint256'),
        ('interestRateModel()', 'address')
    ]
    market_comptroller_methods = [
        ('markets(address)', 'markets_struct'),
        ('borrowCaps(address)', 'uint256'),
        ('supplyCaps(address)', 'uint256'),
        ('mintGuardianPaused(address)', 'bool'),
        ('borrowGuardianPaused(address)', 'bool')
    ]

    for tname, taddr in tokens:
        # mToken calls
        for sig, rtype in mtoken_methods:
            sel = get_selector(sig)
            resp = rpc_call('eth_call', [{'to': taddr, 'data': sel}, block_hex])
            raw = resp.get('result')
            decoded = None
            if raw and raw != '0x':
                if rtype == 'address':
                    decoded = '0x' + raw[-40:]
                elif rtype == 'uint256':
                    decoded = str(int(raw, 16))
            calls_data.append({
                'contract_name': tname,
                'contract_address': taddr,
                'method': sig,
                'selector': sel,
                'calldata': sel,
                'block_number': block_num,
                'block_number_hex': block_hex,
                'raw_return': raw,
                'decoded_value': decoded,
                'error': resp.get('error')
            })

        # Comptroller market calls
        for sig, rtype in market_comptroller_methods:
            sel = get_selector(sig)
            calldata = sel + encode_address(taddr)
            resp = rpc_call('eth_call', [{'to': comptroller, 'data': calldata}, block_hex])
            raw = resp.get('result')
            decoded = None
            if raw and raw != '0x':
                if rtype == 'uint256':
                    decoded = str(int(raw, 16))
                elif rtype == 'bool':
                    decoded = (int(raw, 16) == 1)
                elif rtype == 'markets_struct':
                    # markets(address) returns (bool isListed, uint collateralFactorMantissa)
                    is_listed = (int(raw[2:66], 16) == 1)
                    collateral_factor = str(int(raw[66:130], 16))
                    decoded = {
                        'isListed': is_listed,
                        'collateralFactorMantissa': collateral_factor,
                        'collateralFactorFloat': int(raw[66:130], 16) / 1e18
                    }
            calls_data.append({
                'contract_name': 'Comptroller',
                'contract_address': comptroller,
                'method': sig,
                'param_market': tname,
                'param_address': taddr,
                'selector': sel,
                'calldata': calldata,
                'block_number': block_num,
                'block_number_hex': block_hex,
                'raw_return': raw,
                'decoded_value': decoded,
                'error': resp.get('error')
            })

    output = {
        'snapshot_block': block_num,
        'snapshot_block_hex': block_hex,
        'endpoint_used': RPC_URL,
        'timestamp_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'total_calls': len(calls_data),
        'calls': calls_data
    }

    with open(OUTPUT_FILE, 'w') as f:
        json.dump(output, f, indent=2)

    print(f"Successfully finished {len(calls_data)} calls at block {block_num}. Output saved to {OUTPUT_FILE}.")

if __name__ == '__main__':
    main()
