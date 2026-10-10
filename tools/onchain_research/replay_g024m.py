"""Offline replay of frozen G024 receipt windows plus separately labelled failures."""
import csv
import hashlib
import json
import pathlib
from cycle_closure import analyze

DATA = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen')
OUT = DATA / 'g024m/repair-high-result'
SOURCES = {
    'arbitrum': DATA/'g024/arbitrum/raw/receipts.json',
    'unichain': DATA/'g024/unichain/raw/receipts.json',
    'ink': DATA/'g024/ink/raw/receipts.json',
    'berachain': DATA/'g024b/berachain/raw/receipts.json',
}


def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()


def read_json(p): return json.loads(p.read_text())


def tx_index():
    """Index transaction objects already frozen in local eth_getBlockByNumber files."""
    found = {}
    block_files = list(DATA.glob('g024b/*/raw/calls/call_*_eth_getBlockByNumber.json'))
    # G024C has frozen full-block responses under request IDs rather than method names.
    block_files.extend((DATA/'g024c/raw_responses').glob('req_*.json'))
    for p in block_files:
        try: block = read_json(p).get('result') or {}
        except (OSError, ValueError): continue
        for tx in block.get('transactions', []) if isinstance(block, dict) else []:
            if isinstance(tx, dict) and tx.get('hash'): found[tx['hash'].lower()] = (tx, p)
    return found


def write_chain(chain, rows, source, output):
    output.mkdir(parents=True, exist_ok=True)
    (output/'cases.json').write_text(json.dumps(rows, indent=2)+'\n')
    fields=['tx_hash','block_number','status','observed_token_cycle','full_closure','closed_loop','swap_event_count','unknown_reasons','evidence_errors','tx_from','tx_to']
    with (output/'cases.csv').open('w', newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for row in rows: w.writerow({k:json.dumps(row[k]) if isinstance(row[k],(list,dict)) else row[k] for k in fields})
    decidable=[x for x in rows if not x['evidence_errors'] and not any(r.startswith(('log_','tx_','receipt_logs')) for r in x['unknown_reasons'])]
    ncycle=sum(x['observed_token_cycle'] for x in decidable)
    summary={'chain':chain,'receipt_count':len(rows),'observed_cycle_decidable_count':len(decidable),
             'observed_cycle_positive_count':ncycle,'observed_cycle_rate':ncycle/len(decidable) if decidable else None,
             'full_closure_positive_count':sum(x['closed_loop'] is True for x in rows),
             'unknown_count':sum(bool(x['unknown_reasons']) or bool(x['evidence_errors']) for x in rows),
             'failed_count':sum(x['status']==0 for x in rows),'valid_swap_ge2_count':sum(x['swap_event_count']>=2 for x in rows),
             'net_profit':'UNKNOWN','full_window_fees':'UNKNOWN','infra_cost':'UNKNOWN','classification':'evidence_incomplete'}
    (output/'chain_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    return {'chain':chain,'source':str(source),'source_sha256':sha(source),'cases_json_sha256':sha(output/'cases.json'),
            'cases_csv_sha256':sha(output/'cases.csv'),'summary_sha256':sha(output/'chain_summary.json'),'receipt_count':len(rows)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    index=tx_index(); manifest=[]
    for chain, path in SOURCES.items():
        receipts=read_json(path); rows=[]
        for h,r in receipts.items():
            tx, txsource = index.get(h.lower(), ({'hash':h}, None))
            # Ensure receipt identity keys are not silently borrowed into a tx object.
            row=analyze(tx,r,chain=chain)
            row['tx_source_raw']=str(txsource) if txsource else None
            row['tx_source_sha256']=sha(txsource) if txsource else None
            rows.append(row)
        manifest.append(write_chain(chain,rows,path,OUT/chain))
        print(json.dumps({'chain':chain,'receipt_count':len(rows),'matched_existing_fullblock_tx_count':sum(x['tx_from'] is not None and x['tx_to'] is not None and x['value_raw'] is not None for x in rows),'observed_cycle_decidable_count':json.loads((OUT/chain/'chain_summary.json').read_text())['observed_cycle_decidable_count']}))
    (OUT/'official_window_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    # Supplemental already-frozen Berachain failed cases, kept outside the 875 sample denominator.
    berr=DATA/'g024b/berachain/raw/calls'; blockp=berr/'call_00325_eth_getBlockByNumber.json'; block=read_json(blockp)['result']
    txs={x['hash'].lower():x for x in block['transactions']}; supplements=[]
    for callid in (329,331):
        rp=berr/f'call_{callid:05d}_eth_getTransactionReceipt.json'; receipt=read_json(rp)['result']; tx=txs[receipt['transactionHash'].lower()]
        row=analyze(tx,receipt,chain='berachain'); row['sample_class']='supplemental_frozen_failure'
        supplements.append({'row':row,'receipt_source':str(rp),'receipt_sha256':sha(rp),'block_source':str(blockp),'block_sha256':sha(blockp)})
    suppdir=OUT/'supplemental_failures'; suppdir.mkdir(exist_ok=True)
    (suppdir/'cases.json').write_text(json.dumps(supplements,indent=2)+'\n')
    with (suppdir/'cases.csv').open('w',newline='') as f:
        fields=['tx_hash','block_number','status','gas','closed_loop','unknown_reasons','evidence_errors']; w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for x in supplements:
            r=x['row'];w.writerow({k:json.dumps(r[k]) if isinstance(r[k],(list,dict)) else r[k] for k in fields})
    repo=pathlib.Path(__file__).resolve().parents[2]
    fixture_manifest=repo/'tools/onchain_research/fixtures/cycle_closure/real_raw_manifest.json'
    artifacts=[repo/'tools/onchain_research/cycle_closure.py',repo/'tools/onchain_research/replay_g024m.py',repo/'tests/test_cycle_closure.py',repo/'docs/onchain-research/gen/G024M_CYCLE_CLOSURE_CN.md',fixture_manifest]
    (OUT/'input_output_manifest.json').write_text(json.dumps({'official_window':manifest,
        'supplemental_failure_sources':[{'tx_hash':x['row']['tx_hash'],'receipt_source':x['receipt_source'],'receipt_sha256':x['receipt_sha256'],'block_source':x['block_source'],'block_sha256':x['block_sha256']} for x in supplements],
        'supplemental_output_sha256':{'cases_json':sha(suppdir/'cases.json'),'cases_csv':sha(suppdir/'cases.csv')},
        'real_fixture_manifest':str(fixture_manifest),'real_fixture_manifest_sha256':sha(fixture_manifest),
        'artifact_sha256':{str(p.relative_to(repo)):sha(p) for p in artifacts}},indent=2)+'\n')


if __name__=='__main__': main()
