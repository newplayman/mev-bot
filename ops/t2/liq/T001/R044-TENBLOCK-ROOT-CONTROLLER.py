from pathlib import Path
import importlib.util,json
P=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow')
m=json.loads((P/'tenblock-deployment-active.json').read_text());run=m['run_id']
spec=importlib.util.spec_from_file_location('r044_control',P/(run+'-worker-controller-template.py'));c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
c.REMOTE_DIR=m['remote_dir'];c.RUN_ID=run;c.LOCAL_LOG_DIR=P;c.NOTIFY_BIN='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'
VERIFY="import json,pathlib\np=pathlib.Path(REMOTE+'/smoke/level_0');a=json.loads((p/'ACCEPTANCE.json').read_text());b=json.loads((p/'bridge.metrics.json').read_text());g=json.loads((p/'gate.metrics.json').read_text());met=json.loads((p/'metrics.json').read_text());res=json.loads((p/'RESOURCE_SUMMARY.json').read_text());watchdog=json.loads((p/'engine.watchdog.json').read_text())\nsb=b['window_start_block'];eb=b['window_end_block'];assert isinstance(sb,int) and isinstance(eb,int) and eb>=sb;assert b['window_end_mono_ns']>b['window_start_mono_ns']\ncomplete=set();failed=set();ledger=p/'bridge.range_ledger.jsonl';assert ledger.is_file()\nfor line in ledger.read_text().splitlines():\n if not line.strip():continue\n x=json.loads(line);fb=x['from_block'];tb=x['to_block'];assert isinstance(fb,int) and isinstance(tb,int) and 1<=tb-fb+1<=10\n if x.get('fetch_success') is True and x.get('delivery_completion') is True:\n  assert x.get('log_count',-1)>=0 and len(x.get('log_ids',[]))==x['log_count']\n  assert x['raw_returned_count']>=x['local_filtered_count']==x['log_count']\n  complete.update(range(max(sb,fb),min(eb,tb)+1))\n else:failed.update(range(max(sb,fb),min(eb,tb)+1))\nratio=len(complete)/(eb-sb+1);assert ratio>=.95 and complete\nmissing_internal=set(range(sb,max(complete)+1))-complete;assert not missing_internal and not (failed-complete)\nassert b.get('gap_status') in ('none','backfilled') and not b.get('uncompleted_ranges') and not b.get('stop_reason')\nassert 0<g['rolling_1s_peak']<=12 and 0<g['total_elements_emitted']<=12000 and g['max_total_elements']==12000\nassert g['observed_chain_id']==4663 and g['quota_errors']==0 and g['blocked_methods']==0 and not g['hard_stop_latched']\nassert watchdog['exit_code']==0 and (met.get('duration_s') or met.get('duration_seconds_actual') or 0)>=850\nassert res['continuous_overload_latched'] is False and not b.get('poll_errors') and not b.get('reorgs')\nassert isinstance(met.get('tri'),dict) and isinstance(met.get('order_accounting'),dict)\nassert a['verdict']=='PASS' and abs(a['coverage_ratio']-ratio)<1e-12\n(p/'ROOT_RECONCILIATION.json').write_text(json.dumps({'coverage_ratio':ratio,'chain_blocks':eb-sb+1,'delivered_union_blocks':len(complete),'internal_missing':len(missing_internal),'total_elements':g['total_elements_emitted'],'max_slice_blocks':10,'bootstrap_report_only':a.get('bootstrap_stats'),'event_integrity_report_only':a.get('engine_event_integrity')},indent=2)+'\\n')\nprint(str(p))\n"
c.build_verify_script=lambda remote: VERIFY.replace('REMOTE',repr(remote))
original_state=c.write_state
def tracked_state(phase,**kw):
 original_state(phase,**kw)
 path=P/'R044-NIGHT-AUTH-STATE.json';s=json.loads(path.read_text());prev=s.get('phase','')
 if phase=='BLOCKED' and prev.startswith('SMOKE'):
  runs=s.setdefault('smoke_failed_run_ids',[])
  if run not in runs:runs.append(run);s['smoke_failures_after_authority']=len(runs)
 s['phase']=phase;s['active_run']=run;s['last_runtime_state']=kw
 if phase=='BLOCKED' and s.get('smoke_failures_after_authority',0)>=2:s['stop_required_wait_next_tier1']=True
 path.write_text(json.dumps(s,indent=2)+'\n')
c.write_state=tracked_state
c.main()
