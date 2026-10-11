import importlib.util
import hashlib
import json
from pathlib import Path
import pytest

P=Path(__file__).resolve().parents[1]/'tools/r044e_state_diagnostics.py'
spec=importlib.util.spec_from_file_location('r044e',P);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def test_global_bootstrap_failure_does_not_assign_tx_cause():
    counts={'jobs_failed':1,'jobs_ok':9}
    assert m.bootstrap_tx_attribution(counts,False)=='UNKNOWN'
    assert m.bootstrap_tx_attribution(counts,{'rpc_id':7})=='ATTRIBUTED'
    assert not m.bootstrap_join_evidence({'bootstrap_job_counts':counts})
    assert m.bootstrap_join_evidence({'bootstrap_job_counts':{**counts,'job_tx_pool_join':[{'job':1,'tx':'0x1'}]}})

def test_shared_pool_is_not_same_route_and_route_evidence_can_flip():
    evidence=[{'kind':'tri','shared_pools':['0xabc']}]
    assert not m.route_evidence(evidence)
    evidence.append({'same_path_proven':True})
    assert m.route_evidence(evidence)

def test_absent_causal_evidence_remains_unknown_but_proof_changes_category():
    assert m.causal_category('MISSING_LOCAL_MARKET_REFERENCE')=='UNKNOWN'
    assert m.causal_category('MISSING_LOCAL_MARKET_REFERENCE',{'source_fixable':True})=='SOURCE_FIXABLE_PROVEN'

def test_metric_tail_reconciliation_uses_metrics_and_detects_truncation():
    metrics={'tri':{'state_incomplete_count':13,'records_truncated':3}}
    assert m.reconcile_metric(10,metrics)=={'reported':13,'delta':3,'status':'METRIC_RECORDS_TRUNCATED'}
    assert m.reconcile_metric(13,metrics)['status']=='MATCH'

def test_frozen_validator_fails_closed_on_changed_sha_and_missing_file(tmp_path):
    p=tmp_path/'required.json';p.write_text('{}')
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    assert m.validate_frozen({'required.json':digest},tmp_path)['required.json']['match']
    p.write_text('{ }')
    with pytest.raises(ValueError,match='SHA_MISMATCH'):m.validate_frozen({'required.json':digest},tmp_path)
    p.rename(tmp_path/'moved-away.json')
    with pytest.raises(ValueError,match='MISSING'):m.validate_frozen({'required.json':digest},tmp_path)

def test_real_frozen_run_aggregate_reconciles_in_isolated_output(tmp_path):
    out=tmp_path/'isolated'
    m.run(out)
    summary=json.loads((out/'summary.json').read_text())
    assert summary['tri_incomplete_rows']==34298
    assert summary['metrics_reported_incomplete']==34308
    assert summary['tri_count_delta_vs_metric']==10
    assert summary['metric_difference_status']=='METRIC_RECORDS_TRUNCATED_10'
    assert summary['unique_d516_correlations']==516
    assert summary['bootstrap_jobs_ok']==10948 and summary['bootstrap_jobs_failed']==460
    cases=json.loads((out/'raw_cases.json').read_text())['cases']
    assert {'MISSING_POOL_STATE','LOCAL_STATE_NOT_INITIALIZED','MISSING_LOCAL_MARKET_REFERENCE'} <= {x['family'] for x in cases}
    manifest=json.loads((out/'manifest.json').read_text())
    assert len(manifest['frozen_input_sha256'])==11
    assert manifest['supplemental_evidence_sha256']
