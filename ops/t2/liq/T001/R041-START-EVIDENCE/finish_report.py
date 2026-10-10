"""Render canonical R041 evidence and its R038 comparison; no network or signing."""
import json, math, hashlib, collections, fcntl
from pathlib import Path
from decimal import Decimal

def distribution(values):
    values=sorted(values)
    def q(p):
        if not values:return None
        z=(len(values)-1)*p;lo=math.floor(z);hi=math.ceil(z)
        return values[lo]+(values[hi]-values[lo])*(z-lo)
    return {'n':len(values),'p50':q(.5),'p90':q(.9),'values':values}

def finish(p):
    def load(name):return json.loads((p/name).read_text())
    rec=load('reconciliation.json');cfg=load('r028-live-config.json');ex=load('live-exit.json');summary=load('r041-summary.json')
    ce=load('canonical-evidence.json');attr=load('posthoc-attribution.json');baseline=load('r038-baseline-metrics.json')
    journal=[json.loads(s) for s in (p/'journal-r041-live.jsonl').read_text().splitlines()]
    results=load('results-r041.json').get('results',[]) if (p/'results-r041.json').exists() else []
    def pos(receipt):return {'block':int(receipt['blockNumber'],16),'idx':int(receipt['transactionIndex'],16)}
    samples=[]
    for nonce,hashes in rec['sent_hashes_by_nonce'].items():
        assert len(hashes)==1
        own=ce['receipts'].get(hashes[0]);trigger=ce['trigger_receipts'].get(str(nonce))
        if not own:continue
        ownp=pos(own);tp=pos(trigger) if trigger else None
        ar=next((a for a in attr['results'] if str(a.get('nonce'))==str(nonce)),{})
        candidates=[]
        for pool in ar.get('competitors',[]):
            for competitor in pool.get('analysis',{}).get('competitors',[]):
                h=competitor.get('tx_hash');r=ce['receipts'].get(h)
                if r and competitor.get('status')=='SAME_POOL_ORDER_PROXY':
                    candidates.append({'tx_hash':h,'position':pos(r),'pool_identity':pool.get('actual_pool_identity')})
        first=min(candidates,key=lambda a:(a['position']['block'],a['position']['idx'])) if candidates else None
        if first and tp:first['delta_block']=first['position']['block']-tp['block']
        samples.append({'nonce':int(nonce),'own_hash':hashes[0],'own_position':ownp,'trigger_position':tp,
                        'own_delta_block':ownp['block']-tp['block'] if tp else None,
                        'first_competitor':first,'attribution_status':ar.get('status','UNKNOWN')})
    metrics={k:distribution([r['timing_ns'][k]/1e6 for r in results if type(r.get('timing_ns',{}).get(k)) is int])
             for k in ['recv_to_decode_ns','decode_to_match_ns','queue_delay_ns','recv_to_send_ns']}
    metrics['queue_to_send_start_ns']=distribution([(r['timing_ns']['match_to_send_start_ns']-r['timing_ns']['queue_delay_ns'])/1e6
        for r in results if type(r.get('timing_ns',{}).get('match_to_send_start_ns')) is int and type(r.get('timing_ns',{}).get('queue_delay_ns')) is int])
    chain_closed=bool(rec['receipt_coverage_complete'] and rec['balance_delta_matches_gas'] and rec['nonce_latest_equals_pending'] and rec['nonce_count_matches_sent'])
    known_unknown=rec['journal_unknown_count'];pending=len(rec['unresolved_nonce_keys'])
    label='[DONE]' if chain_closed and known_unknown==0 and pending==0 and ex['exit_code']==0 else '[BLOCKED]'
    spot=Decimal(rec['gas_fee_wei'])/Decimal(10**18)*Decimal(str(cfg['eth_usd']))
    totals={'samples':samples,'chain_accounting_closed':chain_closed,'journal_unknown_count':known_unknown,
            'own_delta_block':distribution([s['own_delta_block'] for s in samples if s['own_delta_block'] is not None]),
            'own_idx':distribution([s['own_position']['idx'] for s in samples]),
            'competitor_delta_block':distribution([s['first_competitor']['delta_block'] for s in samples if s['first_competitor'] and 'delta_block' in s['first_competitor']]),
            'competitor_idx':distribution([s['first_competitor']['position']['idx'] for s in samples if s['first_competitor']]),
            'timing_ms':metrics,'gas_usd_spot':str(spot),'baseline_r038':baseline,
            'comparison_limits':'ordinary router traffic; separate time windows, no bot causality or trading edge claim'}
    lock=Path('/home/ubuntu/ohio_research/liq-feed.lock').open('a+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);free=True;fcntl.flock(lock,fcntl.LOCK_UN)
    except BlockingIOError:free=False
    lock.close();totals['feed_lock_available_after']=free
    (p/'comparison-r038.json').write_text(json.dumps(totals,indent=2)+'\n')
    def pp(d):return 'N/A(n=0)' if not d['n'] else f"{d['p50']:.3f}/{d['p90']:.3f}(n={d['n']})"
    counts=dict(collections.Counter(r['status'] for r in journal));n=len(samples);unknown=summary['attribution_unknown_count']
    lines=[f"{label} R041 Rust sidecar运行结束：{n}/20 canonical；资金UNKNOWN={known_unknown}，exit={ex['exit_code']}，stop={ex['stop_reason']}。",
      f"时间{ex['started_utc']}–{ex['ended_utc']}，{ex['wall_seconds']}s；max20/run1800/outer1860；探针零值自转账。",
      '批准ae23cb93；runner SHA256 dd9c61f384ffc7ed578990bb2d5b147249219cca533a7b36c6e6916cb0824ca3。',
      'Rust binary SHA256 a0b2bd47c34542ece326b7d6fbe21a406c51135c88b2ffe1b22f6a987326a33a（Ohio核一致）。',
      f"配置SHA256 {hashlib.sha256((p/'r028-live-config.json').read_bytes()).hexdigest()}；preflight PASS；仅Rust持feed。",
      f"nonce latest/pending {int(rec['account_before']['nonce_latest'],16)}→{int(rec['account_after']['nonce_latest'],16)}/{int(rec['account_after']['nonce_pending'],16)}；链上对账闭合={chain_closed}；journal未消解={pending}。",
      f"余额下降=gas逐wei相等{rec['balance_delta_matches_gas']}，gas={rec['gas_fee_wei']}wei；spot=${spot:.8f}，upper=${rec['gas_usd_upper']}。",
      f"当日upper=${summary['daily_budget_total_usd']}，累计upper=${summary['cumulative_budget_total_usd']}（限1/3）；历史UNKNOWN只按已核canonical回执计预算，原journal保留。",
      f"我方Δ块 p50/p90 {pp(totals['own_delta_block'])}；idx {pp(totals['own_idx'])}；R038分别{pp(baseline['own_delta_block'])}/{pp(baseline['own_idx'])}。",
      f"首个同实际池其他地址竞争者Δ块 {pp(totals['competitor_delta_block'])}；idx {pp(totals['competitor_idx'])}；找到{totals['competitor_idx']['n']}/{n}。",
      f"归因UNKNOWN {unknown}/{n}（{100*unknown/n if n else 0:.2f}%，n=0则不可判）；V4按manager/poolId，20块观察窗，未见不证明无竞争。",
      f"分段ms p50/p90：arrival→decode {pp(metrics['recv_to_decode_ns'])}；R038 {pp(baseline['timing_ms']['recv_to_decode_ns'])}。",
      f"decode→match {pp(metrics['decode_to_match_ns'])}；match→queue消费 {pp(metrics['queue_delay_ns'])}；queue消费→send {pp(metrics['queue_to_send_start_ns'])}。",
      f"arrival→send {pp(metrics['recv_to_send_ns'])}；R038 {pp(baseline['timing_ms']['recv_to_send_ns'])}。",
      f"send→ACK(ms) EIRA {pp(summary['route_send_to_ack_ms'].get('eira_az3',distribution([])))}；BR {pp(summary['route_send_to_ack_ms'].get('blockrazor_us',distribution([])))}。",
      f"stale原因 {json.dumps(summary['stale_by_reason'])}；skip {json.dumps(summary['skip_counts'])}。",
      f"完整results={len(results)}，hotpath_fsync全0={summary['hotpath_all_zero']}；未产results的发送不推断计数。",
      f"nonce周期≥30s={summary['cadence_all_at_least_30s']}；最小{min(summary['nonce_cadence_seconds']) if summary['nonce_cadence_seconds'] else 'N/A'}s；路由明细见r041-summary。",
      f"journal计数 {json.dumps(counts)}；结束feed锁可取={free}；UNKNOWN即停，不重试、不改journal或释放nonce。",
      'R038与本轮是不同时间窗的普通路由代理触发，性能和块位置对比不能证明比bot快或策略盈利。',
      '证据 T001/R041-LIVE-EVIDENCE/：原journal/results、canonical receipts/Swap、comparison-r038、配置/预飞/预算出处及SHA清单。']
    assert len(lines)<=25
    (p/'report-body.txt').write_text('\n'.join(lines)+'\n')
