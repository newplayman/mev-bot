from pathlib import Path
import subprocess,json,datetime,os,signal,time,shutil,hashlib
r=Path(__file__).resolve().parent;root=r.parents[3]
plan=json.loads((r/'CAMPAIGN_PLAN_T086.json').read_text());data=Path(plan['data_dir']);start=datetime.datetime.now(datetime.timezone.utc);deadline=start+datetime.timedelta(hours=24)
notify='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
def send(message):
 subprocess.run([notify,message],env={**os.environ,'T2_ART':str(root)},timeout=15,check=False)
reason=None
with (data/'campaign.log').open('w') as log:
 p=subprocess.Popen(['python3','-u',str(root/'tools/onchain_research/nc_launch.py'),'--plan',str(r/'CAMPAIGN_PLAN_T086.json'),'--data-dir',str(data),'--max-hours','24','--max-requests','300000','--max-bytes',str(8*1024**3)],cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 (r/'CAMPAIGN_STARTED_T086.json').write_text(json.dumps({'utc':start.isoformat(),'deadline_utc':deadline.isoformat(),'collector_pid':p.pid,'collector_pgid':p.pid,'runner_watcher_pid':os.getpid(),'data_dir':str(data),'plan':str(r/'CAMPAIGN_PLAN_T086.json'),'source_sha256':hashlib.sha256((root/'tools/onchain_research/evm_arb_census.py').read_bytes()).hexdigest()},indent=2)+'\n')
 while p.poll() is None:
  used=sum(f.stat().st_size for f in data.rglob('*') if f.is_file())
  if datetime.datetime.now(datetime.timezone.utc)>=deadline:reason='24h deadline'
  elif used>=8*1024**3:reason='8GiB data cap'
  elif shutil.disk_usage(data).free<2*1024**3:reason='minimum free disk2GiB'
  if reason:
   try:os.killpg(p.pid,signal.SIGTERM)
   except ProcessLookupError:pass
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:
    try:os.killpg(p.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    p.wait()
   break
  time.sleep(30)
 rc=p.wait()
 with (data/'summary.log').open('w') as sl:
  agg=subprocess.run(['python3',str(root/'tools/onchain_research/nc_campaign.py'),'--data-dir',str(data),'--out',str(data/'CAMPAIGN_RESULT.json')],cwd=root,stdout=sl,stderr=subprocess.STDOUT,timeout=300)
 if (data/'CAMPAIGN_RESULT.json').exists():
  total=json.loads((data/'CAMPAIGN_RESULT.json').read_text())
  for chain,name in [(100,'GNOSIS'),(8453,'BASE'),(5042,'ARC')]:
   rows=[x for x in total.get('chain_day_rollups',[]) if x.get('chain_id')==chain]
   completed=[x for x in total.get('completed_windows',[]) if x.get('chain_id')==chain]
   pending=[x for x in total.get('pending_windows',[]) if x.get('chain_id')==chain]
   doc=['# N-C '+name+' 修复版census','- 状态：'+str(total.get('status'))+'；完成窗口'+str(len(completed))+'，未完成'+str(len(pending)),'- 整体退出rc='+str(rc)+'；停止原因='+str(reason)+'；全部raw保留。','- 只计识别的11种Swap签名；其他DEX/原生币腿/未知费用仍有覆盖缺口。','- 公开免费历史价格为窗口中点参考，非实际成交价；价格缺失不填零。','- Base均匀六层与Arc六小时仅抽样推估，不冒充完整日覆盖。']
   for x in rows[:6]:
    m=x['trimmed_after_failed_fee'];doc.append('- '+str(x['day_utc'])+' observed_h='+str(x['observed_hours'])+' trim_net_USD='+str(m.get('trimmed_net_usd'))+' top1='+str(m.get('top1_signer_share'))+' failure='+str(x['failure_coverage'])+' gate='+str(x['gate']['status']))
   rawtable=[]
   for win in completed:
    rr=Path(next((z['result'] for z in json.loads((data/'manifest.json').read_text()).get('completed',[]) if z.get('id')==win.get('id') and z.get('result')),data/'missing'))
    cf=rr.parent/'cyclic_txs.json'
    if cf.exists():rawtable.extend(json.loads(cf.read_text()))
   unique={x['tx']:x for x in rawtable};top=sorted(unique.values(),key=lambda x:x.get('gross_usd') or 0,reverse=True)[:20]
   tf=data/('TOP20_'+name+'.json');tf.write_text(json.dumps(top,indent=2)+'\n')
   doc+=['- top20候选原始证据表：'+str(tf)+'；实际'+str(len(top))+'笔，自动证据表待二级人工抽核，不能冒充手验。','- 日净/可达净利与终裁以二级后续抽核为准；未知不视为零。','- data '+str(data)]
   (root/('docs/onchain-research/nevm/NC_CENSUS_'+name+'_CN.md')).write_text('\n'.join(doc)+'\n')
 ended={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'stop_reason':reason,'data_dir':str(data),'summary_rc':agg.returncode};(r/'CAMPAIGN_ENDED_T086.json').write_text(json.dumps(ended,indent=2)+'\n')
 send('[DONE]/[BLOCKED] N-C bounded campaign ended rc='+str(rc)+'; summary '+str(data/'CAMPAIGN_RESULT.json')+'; three-chain reports/top20 require T2 acceptance')
