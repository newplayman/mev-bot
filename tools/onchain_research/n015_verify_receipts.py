#!/usr/bin/env python3
"""Offline, receipt-derived N015 ledger. No RPC/network access."""
import argparse, hashlib, json
from collections import defaultdict
from pathlib import Path

DATA = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYPERCORE/20261010T204320Z-high')
OUT = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYPERCORE/20261010T204320Z-high-luna')
TRANSFER = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
SWAP = '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
USDC = '0xb88339cb7199b77e23db6e890353e22632ba630f'

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def addr(topic): return '0x' + topic[-40:].lower()
def parse(i, receipt_override=None):
    txp, rp = DATA/f'raw_candidate_{i:02d}_tx.json', DATA/f'raw_candidate_{i:02d}_receipt.json'
    txraw, rcraw = json.loads(txp.read_text()), json.loads(rp.read_text())
    tx, rc = txraw['result'], (receipt_override if receipt_override is not None else rcraw['result'])
    signer, contract = tx.get('from','').lower(), tx.get('to','').lower()
    balances = defaultdict(int); contract_bal = defaultdict(int); signer_flow = defaultdict(int)
    swaps = 0; transfer_rows=[]
    for log in rc.get('logs',[]):
        ts=[x.lower() for x in log.get('topics',[])]
        if ts and ts[0] == SWAP: swaps += 1
        if len(ts)>=3 and ts[0] == TRANSFER:
            token=log['address'].lower(); frm,to=addr(ts[1]),addr(ts[2]); value=int(log.get('data','0x0'),16)
            if frm == contract: contract_bal[token]-=value
            if to == contract: contract_bal[token]+=value
            if frm == signer: signer_flow[token]-=value
            if to == signer: signer_flow[token]+=value
            transfer_rows.append({'token':token,'from':frm,'to':to,'raw_amount':value})
    gas=int(rc.get('gasUsed','0x0'),16); price=int(rc.get('effectiveGasPrice','0x0'),16)
    # Receipt log token units are raw units. Do not infer USD price or decimals from old prose.
    a_out=sum(r['raw_amount'] for r in transfer_rows if r['token']==USDC and r['from']==signer)
    a_in=sum(r['raw_amount'] for r in transfer_rows if r['token']==USDC and r['to']==signer)
    delta=signer_flow[USDC]
    intermediates={t:v for t,v in contract_bal.items() if t != USDC}
    dust_ok=all(abs(v)<=10 for v in intermediates.values())
    strict=bool(rc.get('status')=='0x1' and a_out>0 and a_in>0 and delta>0 and swaps>=2 and dust_ok)
    return {'index':i,'tx_hash':tx.get('hash') or tx.get('transactionHash'),'signer':signer,'contract':contract,
      'status':rc.get('status'),'swap_event_count':swaps,'usdc_signer_out_raw':a_out,
      'usdc_signer_in_raw':a_in,'usdc_signer_net_raw':delta,
      'usdc_contract_net_raw':contract_bal[USDC],'intermediate_contract_net_raw':intermediates,
      'dust_tolerance_raw_units':10,'dust_pass':dust_ok,'strict_signer_cycle':strict,
      'gas_used':gas,'effective_gas_price_wei':price,'fee_wei':gas*price,
      'usd_net':'UNKNOWN (window-aligned token pricing unavailable; cached snapshot is outside tx window)',
      'tx_sha256':sha(txp),'receipt_sha256':sha(rp),'tx_path':str(txp),'receipt_path':str(rp),
      'transfer_event_count':len(transfer_rows),'ownership_scope':'signer Transfer events only; contract inventory/borrow beneficial ownership UNKNOWN'}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--self-test',action='store_true'); args=ap.parse_args()
    rows=[parse(i) for i in (1,2,3)]
    assert all(r['status'] and r['gas_used']>0 for r in rows)
    strict=[r for r in rows if r['strict_signer_cycle']]
    if args.self_test:
        # In-memory synthetic counterfactual: add a signer A outflow to candidate 1.
        # The real receipt has signer inflow only, so this must flip false -> true.
        rc=json.loads((DATA/'raw_candidate_01_receipt.json').read_text())['result']
        tx=json.loads((DATA/'raw_candidate_01_tx.json').read_text())['result']
        signer=tx['from'].lower(); contract=tx['to'].lower()
        fake={'address':USDC,'topics':[TRANSFER,'0x'+'0'*24+signer[2:],'0x'+'0'*24+contract[2:]],'data':'0x1'}
        mutated=parse(1,dict(rc,logs=rc['logs']+[fake]))['strict_signer_cycle']
        assert not rows[0]['strict_signer_cycle'] and mutated, (rows[0]['strict_signer_cycle'],mutated)
        print(f'COUNTERFACTUAL_MUTATION candidate1_strict_before={rows[0]["strict_signer_cycle"]} after={mutated} => PASS (criterion flips; synthetic only)')
    report={'source':'frozen cache only; no network','data_dir':str(DATA),'candidate_count':len(rows),
      'strict_signer_cycle_proven_count':len(strict),'strict_set_interpretation':'only candidates with signer USDC out and in, positive signer net, >=2 swap events, receipt success, and intermediate contract dust <=10 raw units',
      'empty_set_degenerate':len(strict)==0,'candidates':rows}
    OUT.mkdir(parents=True,exist_ok=True); (OUT/'receipt_ledger.json').write_text(json.dumps(report,indent=2)+'\n')
    print('N015 FROZEN RECEIPT LEDGER')
    for r in rows: print(f"tx{r['index']} signer_out={r['usdc_signer_out_raw']} signer_in={r['usdc_signer_in_raw']} net={r['usdc_signer_net_raw']} swaps={r['swap_event_count']} gas_fee_wei={r['fee_wei']} strict={r['strict_signer_cycle']}")
    print(f"strict_proven={len(strict)}/{len(rows)}; empty_set_degenerate={len(strict)==0}; USD_net=UNKNOWN; ledger={OUT/'receipt_ledger.json'}")
if __name__=='__main__': main()
