"""Fail-closed policy helpers for the C112 S1 final contract."""
from __future__ import annotations
import math, threading, time, urllib.parse
from typing import Any, Callable

class S1GateError(RuntimeError): pass

BORROW_TOKENS = {"usdc", "weth", "eurc", "cbbtc"}
ORACLES = {"chainlink", "morpho_official_adapter"}
EARLY_REVERT_GAS_CAP = 100_000

def validate_live_config(config:dict[str,Any],ack:bool,hostname:str)->None:
    if config.get("live") is not True: raise S1GateError("LIVE must be explicitly true")
    if not ack: raise S1GateError("explicit S1 live acknowledgment is required")
    if int(config.get("chain_id",0)) != 8453: raise S1GateError("S1 live chain must be Base 8453")
    if not config.get("live_host_id") or hostname != config["live_host_id"]: raise S1GateError("host identity gate rejected this machine")
    endpoints=config.get("rpc_endpoints") or []; allowed={str(x).lower() for x in config.get("live_endpoint_hosts",[])}
    if len(endpoints)!=1 or not allowed: raise S1GateError("S1 requires exactly one allowlisted RPC endpoint")
    p=urllib.parse.urlparse(endpoints[0])
    if config.get("anvil_rehearsal") is True:
        if p.scheme!="http" or p.hostname not in {"127.0.0.1","localhost","::1"} or p.username or p.password:
            raise S1GateError("Anvil rehearsal RPC must be unauthenticated HTTP on loopback")
        if p.hostname.lower() not in allowed:
            raise S1GateError("Anvil rehearsal RPC host is not allowlisted")
        return
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.hostname.lower() not in allowed:
        raise S1GateError("live RPC endpoint is not HTTPS or not allowlisted")

def _finite_positive(value:Any,label:str)->float:
    try: number=float(value)
    except (TypeError,ValueError): raise S1GateError(f"{label} is required")
    if not math.isfinite(number) or number<=0: raise S1GateError(f"{label} must be positive")
    return number

def validate_opportunity(opportunity:dict[str,Any],borrow_token_addresses:list[str]|None=None)->None:
    if opportunity.get("s1_eligible") is not True:
        raise S1GateError("opportunity generator did not mark this template S1 eligible")
    mp=opportunity.get("market_params") or {}
    loan=str(mp.get("loan_token_symbol",opportunity.get("loan_token_symbol",""))).lower()
    if loan not in BORROW_TOKENS: raise S1GateError("borrow token is outside USDC/WETH/EURC/cbBTC whitelist")
    addresses={str(x).lower() for x in (borrow_token_addresses or [])}
    if not addresses or str(mp.get("loan_token","" )).lower() not in addresses:
        raise S1GateError("borrow token address is not in configured S1 whitelist")
    collateral=opportunity.get("collateral_policy") or {}
    required_false=("fee_on_transfer","rebasing","pausable_or_blacklist","upgradeable_proxy","transfer_hooks")
    if collateral.get("verified_contract") is not True: raise S1GateError("collateral contract must be verified")
    for flag in required_false:
        if collateral.get(flag) is not False: raise S1GateError(f"collateral hard filter rejected: {flag}")
    oracle=str(collateral.get("oracle_type","" )).lower()
    if oracle not in ORACLES: raise S1GateError("collateral oracle must be Chainlink or Morpho official adapter")
    repay=_finite_positive(opportunity.get("repay_usd"),"repay_usd")
    tier=str(collateral.get("tier","secondary")).lower()
    cap=500.0 if tier=="mainstream" else 200.0
    if repay>cap: raise S1GateError(f"repay exceeds ${cap:.0f} collateral tier limit")
    depth=_finite_positive(opportunity.get("route_depth_usd"),"route_depth_usd")
    if depth+1e-9 < 2*repay: raise S1GateError("route quote depth must be at least 2x repay")
    _finite_positive(opportunity.get("est_profit_usd"),"expected profit")
    _finite_positive(opportunity.get("loan_token_usd"),"loan token USD price")

def calculate_s1_priority_fee(profit_usd:float,gas_limit:int,base_fee_wei:int,eth_usd:float,
                              expected_l1_fee_wei:int=0,priority_cap_wei:int=2**256-1)->tuple[int,float]:
    if profit_usd<=0 or gas_limit<=0 or base_fee_wei<0 or eth_usd<=0 or expected_l1_fee_wei<0:
        raise S1GateError("invalid S1 fee inputs")
    tip_budget=min(float(profit_usd)*0.10,1.50)
    priority=min(int(tip_budget/eth_usd*1e18/gas_limit),int(priority_cap_wei))
    priority_cost=gas_limit*priority/1e18*eth_usd
    total_cost=(gas_limit*(base_fee_wei+priority)+expected_l1_fee_wei)/1e18*eth_usd
    if priority_cost>tip_budget+1e-9: raise S1GateError("priority fee exceeds min(10% profit, $1.50)")
    return priority,total_cost

def check_daily_gas(spent_usd:float,reserved_usd:float,next_usd:float)->None:
    if spent_usd+reserved_usd+next_usd>4.0+1e-9: raise S1GateError("S1 daily gas cap $4 would be exceeded")
def check_daily_attempts(attempts:int)->None:
    if attempts>=20: raise S1GateError("S1 daily attempt cap 20 reached")
def check_net_loss(cumulative_net_usd:float)->None:
    if cumulative_net_usd<=-10.0: raise S1GateError("S1 cumulative net loss stop at -$10")
def check_balance(balance_wei:int,eth_usd:float)->None:
    if balance_wei/1e18*eth_usd<40.0: raise S1GateError("S1 wallet balance is below $40 floor")
def check_live_stop(path)->None:
    from pathlib import Path
    if Path(path).expanduser().exists(): raise S1GateError("LIVE_STOP_BASE exists")

def check_runtime_window(started_utc:float,now_utc:float|None=None)->None:
    if (time.time() if now_utc is None else now_utc)-started_utc >= 72*3600: raise S1GateError("S1 72-hour runtime limit reached")
def check_human_review(attempts:int,review_after_three:bool)->None:
    if attempts>=3 and not review_after_three: raise S1GateError("manual evaluation required after first 3 attempts")
    if attempts>=10: raise S1GateError("10-attempt evaluation checkpoint reached; manual review required")

def is_early_health_revert(receipt:dict[str,Any])->bool:
    if "status" not in receipt or "gasUsed" not in receipt:
        return False
    raw_status=receipt.get("status",0)
    status=int(raw_status,16) if isinstance(raw_status,str) else int(raw_status)
    raw_gas=receipt.get("gasUsed",0)
    gas=int(raw_gas,16) if isinstance(raw_gas,str) else int(raw_gas)
    return status == 0 and gas < EARLY_REVERT_GAS_CAP

class SerializedEndpointGate:
    """One in-flight request, immediate stop on 4xx, exponential backoff otherwise."""
    def __init__(self,clock:Callable[[],float]=time.monotonic,sleep:Callable[[float],None]=time.sleep):
        self.clock=clock;self.sleep=sleep;self.lock=threading.Lock();self.stopped=False;self.failures=0;self.next_at=0.;self.max_active=0;self.active=0
    def call(self,fn:Callable[[],Any])->Any:
        with self.lock:
            if self.stopped: raise S1GateError("S1 connection gate is stopped")
            delay=self.next_at-self.clock()
            if delay>0:self.sleep(delay)
            self.active+=1;self.max_active=max(self.max_active,self.active)
            try:
                result=fn();self.failures=0;self.next_at=0.;return result
            except Exception as exc:
                status=getattr(exc,"code",None) or getattr(exc,"status_code",None)
                if isinstance(status,int) and 400<=status<500:
                    self.stopped=True;raise S1GateError(f"S1 connection gate stopped on HTTP {status}") from exc
                self.failures+=1;self.next_at=self.clock()+min(30.,2.**(self.failures-1));raise
            finally:self.active-=1

def realized_profit_from_receipt(receipt:dict[str,Any],contract_address:str,loan_decimals:int,loan_usd:float)->float|None:
    from eth_utils import keccak
    topic="0x"+keccak(text="Liquidated(bytes32,address,uint256,uint256,uint256,uint256)").hex()
    for log in receipt.get("logs",[]):
        if str(log.get("address"," ")).lower()!=contract_address.lower():continue
        topics=log.get("topics") or []
        if not topics or str(topics[0]).lower()!=topic.lower():continue
        data=str(log.get("data","0x"));raw=data[2:] if data.startswith("0x") else data
        words=[int(raw[i:i+64],16) for i in range(0,len(raw),64) if len(raw[i:i+64])==64]
        if len(words)>=3:return words[2]/10**int(loan_decimals)*float(loan_usd)
    return None
