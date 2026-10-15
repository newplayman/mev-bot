"""Read-only local prepaid accounting report; never queries provider or dispatches RPC."""
from pathlib import Path
from decimal import Decimal
from datetime import datetime, timezone
import argparse, hashlib, importlib.util, json, sys
sys.dont_write_bytecode=True
PIN='8451481e26eb13eaf3c02eba9959477364ac5ef95b664668a816c2732f77ce4b'
def thresholds(total, next_cost):
 if not all(isinstance(x,Decimal) and x.is_finite() and x>=0 for x in (total,next_cost)):raise ValueError('invalid_amount')
 stop=total>=Decimal('8') or total+next_cost>=Decimal('8')
 return {'recharge_alert':total>=Decimal('7'),'stop_paid':stop,'cumulative_since_prepaid_usd':str(total),'next_attempt_cost_usd':str(next_cost),'prepaid_basis_usd':'10','alert_at_usd':'7','stop_at_usd':'8','estimated_unspent_local_usd':str(Decimal('10')-total),'implementation_should_continue':True}
def load_core(path):
 assert hashlib.sha256(path.read_bytes()).hexdigest()==PIN,'accounting_module_pin_mismatch'
 spec=importlib.util.spec_from_file_location('drpc_frozen_accounting',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--ledger',required=True,type=Path);parser.add_argument('--ledger-sha256',required=True);parser.add_argument('--accounting-module',required=True,type=Path);args=parser.parse_args()
 try:
  raw=args.ledger.read_bytes();assert hashlib.sha256(raw).hexdigest()==args.ledger_sha256,'ledger_snapshot_changed';core=load_core(args.accounting_module);now=datetime.now(timezone.utc)
  with args.ledger.open('rb') as f:daycu,dayusd,monthusd,total,seq,alerts,methods=core._read_ledger(f,now,0,hashlib.sha256(b'').hexdigest())
  rows=[json.loads(line) for line in raw.splitlines() if line.strip()];paid=[x for x in rows if x.get('provider')=='drpc_paid'];assert paid and all(x['utc']>='2026-10-14T00:00:00Z' for x in paid),'prepaid_epoch_unknown';cost=Decimal(core.PRICES['drpc_paid'][1])*core.PRICES['drpc_paid'][0]/Decimal(1000000);value=thresholds(total,cost);value.update(status='KNOWN_LOCAL_LEDGER',utc=now.isoformat(),first_paid_utc=paid[0]['utc'],last_seq=seq,ledger_sha256=args.ledger_sha256,day_cu=daycu,day_usd=str(dayusd),month_usd=str(monthusd),provider_balance='NOT_QUERIED',provider_requests=0,paid_rpc_requests=0,ledger_writes=0)
  print(json.dumps(value));return 0
 except Exception as exc:
  print(json.dumps({'status':'UNKNOWN_DISABLED','error_type':type(exc).__name__,'stop_paid':True,'implementation_should_continue':True,'provider_requests':0,'ledger_writes':0}));return 2
if __name__=='__main__':raise SystemExit(main())
