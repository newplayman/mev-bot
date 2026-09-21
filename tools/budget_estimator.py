#!/usr/bin/env python3
"""Offline provider-native budget arithmetic. No keys, network or account actions."""
from __future__ import annotations
import argparse,json
from decimal import Decimal, InvalidOperation

def nonnegative(x: str) -> Decimal:
    try: v=Decimal(x)
    except InvalidOperation as e: raise ValueError('not a decimal') from e
    if not v.is_finite() or v<0: raise ValueError('finite nonnegative required')
    return v

def estimate_provider(name: str, unit: str, counts: dict[str,int], costs: dict[str,str],
                      ws_bytes: int=0, ws_units_per_byte: str|None=None,
                      price_per_million: str|None=None) -> dict:
    if ws_bytes<0 or any(v<0 for v in counts.values()): raise ValueError('negative count')
    missing=[m for m,n in counts.items() if n and m not in costs]
    if ws_bytes and ws_units_per_byte is None:missing.append('subscription_byte_price')
    if missing:return {'provider':name,'unit':unit,'status':'PRICING_UNKNOWN','missing':missing,'units':None,'usd':None}
    total=sum((Decimal(n)*nonnegative(costs[m]) for m,n in counts.items() if n),Decimal(0))
    if ws_bytes:total+=Decimal(ws_bytes)*nonnegative(ws_units_per_byte)
    usd=None if price_per_million is None else str(total/Decimal(1000000)*nonnegative(price_per_million))
    return {'provider':name,'unit':unit,'status':'HYPOTHETICAL_NOT_OBSERVED','units':str(total),'usd':usd,'not_account_balance':True}

def examples() -> list[dict]:
    return [estimate_provider('Alchemy','ALCHEMY_CU',{'eth_call':200000,'eth_getLogs':40000},
                {'eth_call':'26','eth_getLogs':'60'},70000000,'0.04','0.525'),
            estimate_provider('Provider-B illustrative','PROVIDER_B_UNITS',{'read':100000},{'read':'20'})]

def self_test()->None:
    assert estimate_provider('A','CU',{}, {},1000,'0.04')['units']=='40.00'
    assert estimate_provider('A','CU',{'call':100000},{'call':'26'},price_per_million='0.525')['usd']=='1.3650'
    assert estimate_provider('A','CU',{}, {},1,None)['status']=='PRICING_UNKNOWN'
    assert estimate_provider('A','CU',{'unknown':1},{})['units'] is None
    assert nonnegative('0.04')==Decimal('0.04')
    assert examples()[0]['units']=='10400000.00'
    assert Decimal(examples()[0]['usd'])==Decimal('5.46')
    assert examples()[1]['usd'] is None
    print('PASS: 8 offline arithmetic assertions; NO shared total across providers.')

def main()->None:
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--self-test',action='store_true');p.add_argument('--example',action='store_true');a=p.parse_args()
    if a.self_test:self_test()
    if a.example or not a.self_test:print(json.dumps({'data_kind':'HYPOTHETICAL_COST_ARITHMETIC_NOT_OBSERVED','providers':examples(),'provider_units_are_not_added':True},indent=2))
if __name__=='__main__':main()
