"""Phase-scoped signing freshness policy for frozen CREATE and early-smoke senders."""
from __future__ import annotations
import re, time
from typing import Any

CHAIN_ID = 4663
STRICT_AGE_NS = 300_000_000
STRICT_MAX_HEAD_GAP = 1

class HeadGateError(Exception):
    pass

def phase_mode(phase: str) -> str:
    modes = {'create': 'latest_pre_sign', 'early_smoke': 'latest_pre_sign', 'arb': 'strict_prepared_snapshot'}
    if phase not in modes:
        raise HeadGateError('PHASE_UNKNOWN')
    return modes[phase]

def _hex_int(value: Any, field: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', value):
        raise HeadGateError('FRESH_'+field+'_UNKNOWN')
    return int(value, 16)

def _header(value: Any) -> tuple[int, str, int]:
    if not isinstance(value, dict):
        raise HeadGateError('FRESH_HEADER_UNKNOWN')
    number = _hex_int(value.get('number'), 'HEADER_NUMBER')
    base_fee = _hex_int(value.get('baseFeePerGas'), 'BASE_FEE')
    block_hash = value.get('hash')
    if not isinstance(block_hash, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', block_hash):
        raise HeadGateError('FRESH_HEADER_HASH_UNKNOWN')
    return number, block_hash.lower(), base_fee

def read_latest_snapshot(rpc: Any, *, eoa: str, prepared_block_number: int | None = None,
                         prepared_block_hash: str | None = None) -> dict:
    """Take one latest/pending/account sample; normal head progress is accepted only
    after the starting block hash is looked up by height and remains canonical.
    """
    started = time.time_ns()
    first_raw = rpc.call('eth_getBlockByNumber', ['latest', False])
    first_number, first_hash, first_fee = _header(first_raw)
    prepared_canonical = None
    if prepared_block_number is not None:
        if prepared_block_hash is None or not re.fullmatch(r'0x[0-9a-fA-F]{64}', prepared_block_hash):
            raise HeadGateError('PREPARED_CANONICAL_HASH_UNKNOWN')
        if prepared_block_number == first_number:
            prepared_canonical = first_hash == prepared_block_hash.lower()
        else:
            prepared_raw = rpc.call('eth_getBlockByNumber', [hex(prepared_block_number), False])
            if not isinstance(prepared_raw, dict): raise HeadGateError('PREPARED_CANONICAL_HEADER_UNKNOWN')
            prepared_n = _hex_int(prepared_raw.get('number'), 'PREPARED_NUMBER')
            prepared_hash = prepared_raw.get('hash')
            if not isinstance(prepared_hash, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', prepared_hash):
                raise HeadGateError('PREPARED_CANONICAL_HASH_UNKNOWN')
            prepared_hash = prepared_hash.lower()
            prepared_canonical = prepared_n == prepared_block_number and prepared_hash == prepared_block_hash.lower()
        if not prepared_canonical:
            raise HeadGateError('PREPARED_BLOCK_NOT_CANONICAL')
    nonce_latest = _hex_int(rpc.call('eth_getTransactionCount', [eoa, 'latest']), 'NONCE_LATEST')
    nonce_pending = _hex_int(rpc.call('eth_getTransactionCount', [eoa, 'pending']), 'NONCE_PENDING')
    balance = _hex_int(rpc.call('eth_getBalance', [eoa, 'latest']), 'BALANCE')
    final_raw = rpc.call('eth_getBlockByNumber', ['latest', False])
    final_number, final_hash, final_fee = _header(final_raw)
    if final_number < first_number:
        raise HeadGateError('FRESH_HEAD_REGRESSION')
    canonical_hash = first_hash
    canonical_lookup = False
    if final_number != first_number or final_hash != first_hash:
        canonical_raw = rpc.call('eth_getBlockByNumber', [hex(first_number), False])
        if not isinstance(canonical_raw, dict): raise HeadGateError('FRESH_CANONICAL_HEADER_UNKNOWN')
        canonical_n = _hex_int(canonical_raw.get('number'), 'CANONICAL_NUMBER')
        canonical_hash = canonical_raw.get('hash')
        if canonical_n != first_number or not isinstance(canonical_hash, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', canonical_hash):
            raise HeadGateError('FRESH_CANONICAL_HEADER_UNKNOWN')
        canonical_hash = canonical_hash.lower()
        canonical_lookup = True
        if canonical_hash != first_hash:
            raise HeadGateError('FRESH_STARTING_BLOCK_NOT_CANONICAL')
    ended = time.time_ns()
    return {
        'first_block_number': first_number, 'first_block_hash': first_hash,
        'first_base_fee_wei': first_fee, 'block_number': final_number,
        'block_hash': final_hash, 'base_fee_wei': final_fee,
        'head_gap': final_number-first_number, 'canonical_lookup': canonical_lookup,
        'canonical_start_hash': canonical_hash,
        'prepared_block_canonical': prepared_canonical,
        'nonce_latest': nonce_latest, 'nonce_pending': nonce_pending,
        'balance_wei': balance, 'sampled_start_ns': started,
        'sampled_end_ns': ended, 'logical_rpc_count': getattr(rpc, 'calls', getattr(rpc, 'n', None)),
    }

def evaluate_pre_sign(*, phase: str, snapshot: dict, prepared_nonce: int,
                      prepared_block_number: int, prepared_sample_end_ns: int,
                      original_reserve_wei: int, native_floor_wei: int,
                      original_max_fee_per_gas_wei: int, now_ns: int | None = None,
                      gas_limit: int | None = None, cost_caps_wei: dict | None = None) -> dict:
    mode = phase_mode(phase)
    now_ns = time.time_ns() if now_ns is None else now_ns
    reasons = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        reasons.append('LATEST_SNAPSHOT_NOT_OBJECT')
    base_fee = snapshot.get('base_fee_wei') if isinstance(snapshot, dict) else None
    latest_nonce = snapshot.get('nonce_latest') if isinstance(snapshot, dict) else None
    pending_nonce = snapshot.get('nonce_pending') if isinstance(snapshot, dict) else None
    balance = snapshot.get('balance_wei') if isinstance(snapshot, dict) else None
    base_fee_valid = type(base_fee) is int and base_fee > 0
    max_fee_valid = type(original_max_fee_per_gas_wei) is int and original_max_fee_per_gas_wei > 0
    if 'chain_id' in snapshot and snapshot.get('chain_id') != CHAIN_ID: reasons.append('CHAIN_ID_MISMATCH')
    if 'syncing' in snapshot and snapshot.get('syncing') is not False: reasons.append('SYNC_STATE_UNKNOWN_OR_ACTIVE')
    if type(original_reserve_wei) is not int or original_reserve_wei <= 0: reasons.append('ORIGINAL_RESERVE_NOT_POSITIVE_INTEGER')
    if type(native_floor_wei) is not int or native_floor_wei <= 0: reasons.append('NATIVE_FLOOR_NOT_POSITIVE_INTEGER')
    if not max_fee_valid: reasons.append('ORIGINAL_MAX_FEE_NOT_POSITIVE_INTEGER')
    if not base_fee_valid: reasons.append('LATEST_BASE_FEE_NOT_POSITIVE_INTEGER')
    if type(latest_nonce) is not int or latest_nonce < 0 or type(prepared_nonce) is not int or prepared_nonce < 0: reasons.append('LATEST_NONCE_NOT_NONNEGATIVE_INTEGER')
    elif latest_nonce != prepared_nonce: reasons.append('LATEST_NONCE_CHANGED')
    if type(pending_nonce) is not int or pending_nonce < 0: reasons.append('PENDING_NONCE_NOT_NONNEGATIVE_INTEGER')
    elif type(latest_nonce) is int and pending_nonce != latest_nonce: reasons.append('PENDING_NONCE_AMBIGUOUS')
    if type(balance) is not int or balance < 0: reasons.append('LATEST_BALANCE_NOT_NONNEGATIVE_INTEGER')
    elif type(original_reserve_wei) is int and original_reserve_wei > 0 and type(native_floor_wei) is int and native_floor_wei > 0 and balance < original_reserve_wei + native_floor_wei: reasons.append('BALANCE_BELOW_ORIGINAL_RESERVE_PLUS_FLOOR')
    if base_fee_valid and max_fee_valid:
        if base_fee > original_max_fee_per_gas_wei: reasons.append('LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE')
    effective_max_fee = min(original_max_fee_per_gas_wei, 3 * base_fee) if base_fee_valid and max_fee_valid else None
    effective_cost = None
    if gas_limit is not None:
        if type(gas_limit) is not int or gas_limit <= 0:
            reasons.append('GAS_LIMIT_NOT_POSITIVE_INTEGER')
        elif effective_max_fee is not None:
            effective_cost = gas_limit * effective_max_fee
            if effective_max_fee < base_fee: reasons.append('EFFECTIVE_MAX_FEE_BELOW_LATEST_BASE_FEE')
            caps = cost_caps_wei if isinstance(cost_caps_wei, dict) else {}
            for label, cap in caps.items():
                if type(cap) is not int or cap <= 0: reasons.append('COST_CAP_INVALID:'+str(label))
                elif effective_cost > cap: reasons.append('REPRICED_COST_EXCEEDS_'+str(label).upper())
    latest_block = snapshot.get('block_number') if isinstance(snapshot, dict) else None
    if type(latest_block) is not int or latest_block < 0 or type(prepared_block_number) is not int or prepared_block_number < 0:
        reasons.append('BLOCK_NUMBER_NOT_NONNEGATIVE_INTEGER')
        gap = -1
    else:
        gap = latest_block - prepared_block_number
        if gap < 0: reasons.append('HEAD_REGRESSION')
    if snapshot.get('canonical_start_hash') != snapshot.get('first_block_hash'): reasons.append('CANONICAL_HASH_MISMATCH')
    if snapshot.get('prepared_block_canonical') is False: reasons.append('PREPARED_BLOCK_NOT_CANONICAL')
    if type(now_ns) is not int or now_ns < 0 or type(prepared_sample_end_ns) is not int or prepared_sample_end_ns < 0:
        prep_age_ns = -1
        reasons.append('PREPARED_SAMPLE_CLOCK_UNKNOWN')
    else:
        prep_age_ns = now_ns - prepared_sample_end_ns
        if prep_age_ns < 0: reasons.append('PREPARED_SAMPLE_CLOCK_INVALID')
    if mode == 'strict_prepared_snapshot':
        if prep_age_ns > STRICT_AGE_NS: reasons.append('ARB_PREPARED_SNAPSHOT_OVER_300MS')
        if gap > STRICT_MAX_HEAD_GAP: reasons.append('ARB_HEAD_GAP_OVER_ONE')
    # CREATE and early smoke intentionally make no prepared-head age/gap comparison.
    return {
        'phase': phase, 'mode': mode, 'pass': not reasons, 'reasons': reasons,
        'prepared_age_ns': prep_age_ns, 'head_gap_from_prepared': gap,
        'nonce_latest': snapshot.get('nonce_latest'), 'nonce_pending': snapshot.get('nonce_pending'),
        'balance_wei': balance, 'required_balance_wei': (original_reserve_wei+native_floor_wei) if type(original_reserve_wei) is int and original_reserve_wei > 0 and type(native_floor_wei) is int and native_floor_wei > 0 else None,
        'base_fee_wei': base_fee,
        'original_max_fee_per_gas_wei': original_max_fee_per_gas_wei,
        'effective_max_fee_per_gas_wei': effective_max_fee,
        'effective_cost_wei': effective_cost,
        'fee_cap_wei_per_gas': 3*base_fee if base_fee_valid else None,
        'sampled_span_ns': snapshot.get('sampled_end_ns',0)-snapshot.get('sampled_start_ns',0),
        'head_advanced_blocks': gap,
    }
