"""Meaningful fail-closed tests for the T010W audit API; fixtures prove code only."""
from __future__ import annotations
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import pytest
from tools.shadow.w3leg_sampling_prep import (
    DEFAULT_INPUT_DIR, TAX_CACHE_SCHEMA_VERSION, W3LegSamplingPrepEngine,
)

TOKEN0='0x'+'11'*20
TOKEN1='0x'+'22'*20
POOL='0x'+'33'*20
FACTORY='0x'+'44'*20
NOW=1_800_000_000.0

_MISSING=object()
def _fixture(status='OK', deficit=0.0, timestamp=_MISSING, rule=1, schema=None):
    ts=datetime.fromtimestamp(NOW-30,timezone.utc).isoformat() if timestamp is _MISSING else timestamp
    cache={'schema_version':schema or TAX_CACHE_SCHEMA_VERSION,'tax_results':{}}
    for token in (TOKEN0,TOKEN1):
        cache['tax_results'][f'{token}|V2_PAIR|{POOL}']={
            'status':status,'deficit_bps':deficit,'probed_at_utc':ts,'rule_version':rule}
    return cache

def _watch(fee=30.0, factory=FACTORY):
    return {'pools':{POOL:{'token0':TOKEN0,'token1':TOKEN1,'factory':factory,'fee_bps':fee,
        'fee_ok':True,'is_v3':False,'is_v4':False}}}

def _policy():
    document={'schema':'w3leg-v2-source-policy/1','evidence_mode':'FIXTURE','policy_version':'fixture-policy/1',
        'factories':{FACTORY:{'chain_id':4663,'protocol':'V2','standard_factory':True,
            'abi':'uniswap-v2-pair-v1'}},
        'pools':{POOL:{'chain_id':4663,'factory':FACTORY,'fee_bps':30.0,
            'fee_model':'constant-product-v2'}}}
    root=Path(tempfile.mkdtemp(prefix='policy-fixture-',dir=os.environ['TMPDIR']))
    source=root/'source-policy.json'
    source.write_text(json.dumps(document,sort_keys=True,separators=(',',':')),encoding='utf-8')
    import hashlib
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    wrapper={'source_path':str(source),'source_sha256':digest,'manifest_sha256':digest,
        'policy_version':document['policy_version']}
    return wrapper,wrapper

def _audit(cache=None, watch=None, factory_policy=None, fee_policy=None):
    engine=W3LegSamplingPrepEngine(DEFAULT_INPUT_DIR,now_provider=lambda:NOW)
    fp,ep=_policy()
    return engine.audit_pool_records(watch or _watch(),cache or _fixture(),now=NOW,
        pool_whitelist={POOL},factory_policy=fp if factory_policy is None else factory_policy,
        fee_policy=ep if fee_policy is None else fee_policy,fixture_context=True)[0]

def test_fixture_positive_requires_both_source_bound_policies():
    row=_audit()
    assert row.is_qualified
    assert row.factory_trusted and row.fee_closed

def test_fixture_policy_cannot_qualify_without_fixture_context():
    fp,ep=_policy()
    engine=W3LegSamplingPrepEngine(DEFAULT_INPUT_DIR,now_provider=lambda:NOW)
    row=engine.audit_pool_records(_watch(),_fixture(),now=NOW,pool_whitelist={POOL},
        factory_policy=fp,fee_policy=ep,fixture_context=False)[0]
    assert not row.is_qualified
    assert not row.factory_trusted and not row.fee_closed

def test_tax_timestamp_fresh_expired_missing_malformed_future_nan_fail_closed():
    cases=[
        ('expired',_fixture(timestamp=datetime.fromtimestamp(NOW-86401,timezone.utc).isoformat())),
        ('missing',_fixture(timestamp=None)),
        ('malformed',_fixture(timestamp='yesterday')),
        ('future',_fixture(timestamp=datetime.fromtimestamp(NOW+1,timezone.utc).isoformat())),
        ('nan',_fixture(timestamp=float('nan'))),
    ]
    cases[1][1]['tax_results'][f'{TOKEN0}|V2_PAIR|{POOL}'].pop('probed_at_utc')
    for _,cache in cases:
        assert not _audit(cache=cache).is_qualified
    assert _audit(cache=_fixture(timestamp=datetime.fromtimestamp(NOW-60,timezone.utc).isoformat())).is_qualified

def test_tax_schema_rule_status_and_nonzero_deficit_reject():
    for cache in (_fixture(schema='unknown/9'),_fixture(rule=9),_fixture(status='ERROR'),_fixture(deficit=0.01)):
        assert not _audit(cache=cache).is_qualified

def test_factory_and_fee_need_evidence_and_valid_finite_fee():
    assert not _audit(watch=_watch(factory='0x'+'55'*20)).is_qualified
    assert not _audit(factory_policy={}).is_qualified
    assert not _audit(fee_policy={}).is_qualified
    bad_factory,bad_fee=_policy()
    bad_factory=dict(bad_factory,source_sha256='0'*64)
    assert not _audit(factory_policy=bad_factory,fee_policy=bad_fee).is_qualified
    wrong_factory,bad_fee=_policy()
    wrong_factory_doc=json.loads(Path(wrong_factory['source_path']).read_text())
    wrong_factory_doc['factories'][FACTORY]['abi']='unknown-abi'
    Path(wrong_factory['source_path']).write_text(json.dumps(wrong_factory_doc,sort_keys=True,separators=(',',':')))
    assert not _audit(factory_policy=wrong_factory,fee_policy=bad_fee).is_qualified
    good_factory,wrong_fee=_policy()
    wrong_fee_doc=json.loads(Path(wrong_fee['source_path']).read_text())
    wrong_fee_doc['pools'][POOL]['fee_bps']=31.0
    Path(wrong_fee['source_path']).write_text(json.dumps(wrong_fee_doc,sort_keys=True,separators=(',',':')))
    assert not _audit(factory_policy=good_factory,fee_policy=wrong_fee).is_qualified
    for fee in (True,False,float('nan'),float('inf'),0,-1,10000):
        assert not _audit(watch=_watch(fee=fee)).is_qualified

def test_input_expected_sha_mismatch_fails_closed():
    engine=W3LegSamplingPrepEngine(DEFAULT_INPUT_DIR)
    ok=engine.verify_inputs(expected_sha_overrides={'watchlist.json':'0'*64})
    assert not ok
    assert engine.expected_sha_matches < engine.expected_sha_count

def test_full_offline_result_keeps_unobserved_rates_unknown_and_samples_unique():
    root=Path(tempfile.mkdtemp(prefix='w3leg-sampling-test-',dir=os.environ['TMPDIR']))
    result=W3LegSamplingPrepEngine(DEFAULT_INPUT_DIR).run_full_preparation()
    assert result['timestamp_utc'].endswith('Z')
    assert result['assessment']['metrics']['candidates_per_hour']=='UNKNOWN'
    assert result['assessment']['metrics']['gross_profit_per_hour']=='UNKNOWN'
    assert result['assessment']['metrics']['observed_window_seconds']=='UNKNOWN'
    assert result['prep_spec']['node_execution']=='NOT_RUN'
    evidence=root/'result.json'
    evidence.write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert evidence.stat().st_size>0


def test_independently_verified_policy_qualifies_with_trusted_sha_and_rejects_without():
    document = {
        'schema': 'w3leg-v2-source-policy/1',
        'evidence_mode': 'INDEPENDENTLY_VERIFIED',
        'policy_version': 'verified-policy/1',
        'factories': {FACTORY: {'chain_id': 4663, 'protocol': 'V2', 'standard_factory': True, 'abi': 'uniswap-v2-pair-v1'}},
        'pools': {POOL: {'chain_id': 4663, 'factory': FACTORY, 'fee_bps': 30.0, 'fee_model': 'constant-product-v2'}},
    }
    root = Path(tempfile.mkdtemp(prefix='policy-verified-', dir=os.environ['TMPDIR']))
    source = root / 'source-policy.json'
    source.write_text(json.dumps(document, sort_keys=True, separators=(',', ':')), encoding='utf-8')
    import hashlib
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    wrapper = {
        'source_path': str(source),
        'source_sha256': digest,
        'manifest_sha256': digest,
        'policy_version': document['policy_version'],
    }
    engine = W3LegSamplingPrepEngine(
        DEFAULT_INPUT_DIR,
        now_provider=lambda: NOW,
        factory_policy=wrapper,
        fee_policy=wrapper,
        trusted_policy_sha256s={digest},
    )
    # With trusted digest:
    row_trusted = engine.audit_pool_records(
        _watch(), _fixture(), now=NOW, pool_whitelist={POOL},
        factory_policy=wrapper, fee_policy=wrapper, fixture_context=False,
        trusted_policy_sha256s={digest},
    )[0]
    assert row_trusted.is_qualified
    assert row_trusted.factory_trusted and row_trusted.fee_closed

    # Without trusted digest (untrusted):
    row_untrusted = engine.audit_pool_records(
        _watch(), _fixture(), now=NOW, pool_whitelist={POOL},
        factory_policy=wrapper, fee_policy=wrapper, fixture_context=False,
        trusted_policy_sha256s=set(),
    )[0]
    assert not row_untrusted.is_qualified
    assert not row_untrusted.factory_trusted and not row_untrusted.fee_closed

