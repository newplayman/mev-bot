#!/usr/bin/env python3
"""Offline summary of supplied T10 Morpho snapshots and G006 oracle reads."""
import json
from pathlib import Path
from decimal import Decimal, getcontext
getcontext().prec=60
ROOT=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data')
manifest=json.loads((ROOT/'gen/modt/manifest.json').read_text())
scan=json.loads((ROOT/'gen/modt/blockscout_scan_results.json').read_text())['all_scanned']['1']
pos=json.loads((ROOT/'20261009/T10/pos_1.json').read_text())
snap=json.loads((ROOT/'gen/g006/snapshot_1038_decimal.json').read_text())
addrs=['0x9F983115741D0F7F2EAE07831415057AD3de34d2','0xD08d519D6e91575C4e7AE1e49bd54da369521c0e','0xecE51FE8f29a514441fB5D414faD449482eAA3c1']
out=[]
for a in addrs:
 o=next(x for x in manifest['oracles'] if x['address'].lower()==a.lower())
 ss=next(x for x in snap['summary'] if x['address'].lower()==a.lower())
 markets=[]; ids={m['market_id'].lower() for m in o['markets']}
 for m in o['markets']:
  full=next(y for y in scan if y['address'].lower()==a.lower() for y in y['markets'] if y['marketId'].lower()==m['market_id'].lower())
  matches=[x for x in pos['items'] if x.get('market',{}).get('marketId','').lower()==m['market_id'].lower()]
  mult=Decimal(ss['backup_raw'])/Decimal(ss['primary_raw'])
  for x in matches:x['backup_hf_estimate']=str(Decimal(str(x['healthFactor']))*mult)
  eligible=[x for x in matches if Decimal(str(x['healthFactor'] or 0))>1 and Decimal(x['backup_hf_estimate'])<1]
  markets.append({'market_id':m['market_id'],'collateral':m['collateral'],'loan':m['loan'],'lltv':full['lltv'],'listed':full['listed'],'borrow_usd_snapshot':full['state']['borrowAssetsUsd'],'supply_usd_snapshot':full['state']['supplyAssetsUsd'],'snapshot_utc':'2026-10-09T08:32:14Z','position_rows_in_T10_HF_le_1_05_query':len(matches),'rows':[{k:x[k] for k in ['healthFactor','backup_hf_estimate','state','user']} for x in matches],'newly_liquidatable_rows':len(eligible),'newly_liquidatable_borrow_usd':sum(float(x['state']['borrowAssetsUsd'] or 0) for x in eligible)})
 out.append({'oracle':a,'borrow_usd_total_snapshot':o['borrow_usd'],'backup_to_primary_multiplier':str(mult),'markets':markets})
result={'source':'T10 chain-1 market snapshot and HF<=1.05 Morpho GraphQL positions','market_snapshot_utc':'2026-10-09T08:32:14Z','position_fetch_utc':'2026-10-09T08:43:18Z','position_query_filter':'healthFactor_lte=1.05, borrowShares_gte=1; input file contains 2508 items; source script paginates first=100 and stops when total count reached or at 3000; pageInfo countTotal was not preserved in output.','oracle_snapshot_block':snap['block_number'],'oracle_snapshot_utc':snap['block_utc'],'results':out,'total_borrow_usd_snapshot':sum(x['borrow_usd_total_snapshot'] for x in out),'total_newly_liquidatable_count_in_snapshot_filter':sum(m['newly_liquidatable_rows'] for x in out for m in x['markets']),'total_newly_liquidatable_debt_usd_in_snapshot_filter':sum(m['newly_liquidatable_borrow_usd'] for x in out for m in x['markets']),'limitations':['Position file is not live; no current borrower enumeration performed.','Borrow shares below 1 are excluded by source query.','Original pageInfo was not retained; 2508 items is below the script 3000 cap, but exact countTotal cannot be independently asserted from the saved artifact.','Zero newly eligible debt applies only to saved T10 HF<=1.05 snapshot coverage; other borrowers/current state unknown.']}
p=Path(__import__('sys').argv[1]) if len(__import__('sys').argv)>1 else ROOT/'gen/g006/morpho_summary_1038.json';p.write_text(json.dumps(result,indent=2)+'\n');print(p);print('borrow USD',result['total_borrow_usd_snapshot'],'new debt/count',result['total_newly_liquidatable_debt_usd_in_snapshot_filter'],result['total_newly_liquidatable_count_in_snapshot_filter'])
for x in out:
 for m in x['markets']:
  if m['rows']:print(x['oracle'],m['market_id'],m['rows'])
