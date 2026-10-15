from decimal import Decimal
import json
unit_cu=20;usd_per_cu=Decimal('0.0000003');old={'eth_blockNumber':21600,'eth_getLogs':21600,'eth_call':43249};caps={'eth_blockNumber':21600,'eth_getLogs':21610,'eth_call':51790}
def profile(methods):
 cu=sum(methods.values())*unit_cu;usd=Decimal(cu)*usd_per_cu
 return {'methods_per_day':methods,'cu_day':cu,'usd_day':str(usd),'usd_30_days':str(usd*30),'daily_cu_headroom':1900000-cu,'full_days_budget10':str(Decimal(10)/usd),'days_budget10_to_floor2':str(Decimal(8)/usd)}
ws_baseline=dict(old,eth_blockNumber=0);ws_caps=dict(caps,eth_blockNumber=0)
print(json.dumps({'model_only':True,'tariff_basis':'Existing frozen local accounting:20CU per attempt,0.0000003USD/CU; not a new supplier price verification','baseline_paid_head':profile(old),'fallback_full_existing_caps':profile(caps),'ws_if_approved_available_baseline':profile(ws_baseline),'ws_if_approved_available_full_existing_caps':profile(ws_caps),'additional_eth_call_room_day':caps['eth_call']-old['eth_call'],'additional_getLogs_room_day':caps['eth_getLogs']-old['eth_getLogs'],'public_observer_budget_h':{'controller_heads_max':120,'liquidation_receipt_attempts_max':80,'sum':200},'receipt_paid_method_allowed':False,'monthly_usd_cap':10,'balance_floor_usd':2,'s0_sender_additional_public_rps_budget':'UNKNOWN; shared1rps/2400h remains hard; no invisible fallback'},indent=2))
