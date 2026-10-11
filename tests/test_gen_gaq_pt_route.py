import base64
import importlib.util
import json
import pathlib
import unittest

P=pathlib.Path(__file__).parents[1]/'tools/onchain_research/gen_gaq_pt_route.py'
spec=importlib.util.spec_from_file_location('gaq',P); gaq=importlib.util.module_from_spec(spec); spec.loader.exec_module(gaq)

class TestGAQ(unittest.TestCase):
    def test_morpho_actual_first_case_accrual_witness(self):
        rows,_=gaq.verify_input(); rec,delta,s=next(x for x in rows if int(x[2]['block_number'])==25829908)
        base_assets,base_shares,last_update=int(s['market'][2]),int(s['market'][3]),int(s['market'][4])
        elapsed=int(s['timestamp'])-last_update
        interest,accrued=gaq.accrue_borrow_assets(base_assets,int(s['irm_rate_wad']),elapsed)
        debt=gaq.shares_to_assets(int(s['position'][1]),accrued,base_shares,True)
        self.assertEqual((interest,debt),(2043226,791807422527))
        self.assertEqual(debt,int(s['borrow_assets_raw']))
        with self.assertRaisesRegex(ValueError,'witness mismatch'):
            gaq.liquidation_ceiling(int(s['collateral_raw']),debt+1,int(s['oracle_price']),int(s['params'][4]),int(s['position'][1]),base_shares,accrued,int(s['position'][1]))

    def test_actual_usdc_case_full_repay_matches_accepted_debt(self):
        rows,_=gaq.verify_input(); rec,_,s=next(x for x in rows if x[0]['event']['loan_symbol']=='USDC')
        assets,shares,last=map(int,(s['market'][2],s['market'][3],s['market'][4]))
        _,accrued=gaq.accrue_borrow_assets(assets,int(s['irm_rate_wad']),int(s['timestamp'])-last)
        result=gaq.liquidation_ceiling(int(s['collateral_raw']),int(s['borrow_assets_raw']),int(s['oracle_price']),int(s['params'][4]),int(s['position'][1]),shares,accrued,int(s['position'][1]))
        self.assertEqual(result['repay_assets_ceiling_raw'],s['borrow_assets_raw'])

    def test_actual_usdt_case_full_repay_matches_accepted_debt(self):
        rows,_=gaq.verify_input(); rec,_,s=next(x for x in rows if x[0]['event']['loan_symbol']=='USDT')
        assets,shares,last=map(int,(s['market'][2],s['market'][3],s['market'][4]))
        _,accrued=gaq.accrue_borrow_assets(assets,int(s['irm_rate_wad']),int(s['timestamp'])-last)
        result=gaq.liquidation_ceiling(int(s['collateral_raw']),int(s['borrow_assets_raw']),int(s['oracle_price']),int(s['params'][4]),int(s['position'][1]),shares,accrued,int(s['position'][1]))
        self.assertEqual(result['repay_assets_ceiling_raw'],s['borrow_assets_raw'])

    def test_independent_25_50_100_percent_recomputations_all_24(self):
        rows,_=gaq.verify_input()
        for rec,delta,s in rows:
            base_assets,base_shares,last_update=map(int,(s['market'][2],s['market'][3],s['market'][4]))
            rate=int(s['irm_rate_wad']); elapsed=int(s['timestamp'])-last_update
            x=rate*elapsed; factor=x+(x*x)//(2*10**18)+(((x*x)//(2*10**18))*x)//(3*10**18)
            accrued=base_assets+(base_assets*factor)//10**18; shares=int(s['position'][1])
            self.assertEqual((shares*(accrued+1)+base_shares+10**6-1)//(base_shares+10**6),int(s['borrow_assets_raw']))
            proposal=gaq.liquidation_ceiling(int(s['collateral_raw']),int(s['borrow_assets_raw']),int(s['oracle_price']),int(s['params'][4]),shares,base_shares,accrued,shares)
            self.assertTrue(proposal['feasible'])
            for pct in (25,50,100):
                rs=shares*pct//100
                assets_down=rs*(accrued+1)//(base_shares+10**6)
                cursor=3*10**18//10; lltv=int(s['params'][4]); lif=min(115*10**18//100,10**36//(10**18-(cursor*(10**18-lltv)//10**18)))
                seized=(assets_down*lif//10**18)*10**36//int(s['oracle_price'])
                got=gaq.liquidation_ceiling(int(s['collateral_raw']),int(s['borrow_assets_raw']),int(s['oracle_price']),lltv,rs,base_shares,accrued,shares)
                self.assertEqual(got['proposed_seized_raw'],str(seized))
                self.assertEqual(got['repay_assets_ceiling_raw'],str((rs*(accrued+1)+base_shares+10**6-1)//(base_shares+10**6)))
                self.assertEqual(got['feasible'],seized<=int(s['collateral_raw']))
        by_symbol={rec['event']['loan_symbol'] for rec,_,_ in rows}
        self.assertEqual(by_symbol,{'USDC','USDT'})

    def test_short_collateral_is_infeasible_and_never_clamped(self):
        x=gaq.liquidation_ceiling(1,202,10**36,0,2_000_000,0,100,2_000_000)
        self.assertFalse(x['feasible']); self.assertEqual(x['collateral_seized_ceiling_raw'],'UNKNOWN_INFEASIBLE')
        self.assertGreater(int(x['proposed_seized_raw']),1)
        cap=gaq.max_feasible_shares(1,10**36,0,2_000_000,0,100)
        self.assertLess(cap,2_000_000)
        self.assertTrue(gaq.liquidation_ceiling(1,0,10**36,0,cap,0,100)['feasible'])
        scenarios=gaq.repayment_scenarios(1,10**36,0,2_000_000,100,0,202)
        self.assertFalse(scenarios[-1]['feasible'])
        self.assertIn('maximum_feasible_shares_ceiling_raw',scenarios[-1])
        with self.assertRaisesRegex(ValueError,'witness mismatch'):
            gaq.repayment_scenarios(1,10**36,0,2_000_000,100,0,203)

    def test_stage_orphan_reservations_block_cu_and_http_dispatch(self):
        orphan_cu=[{'run':'gaq-pt-route-first','request_id':f'orphan-{i}','cu_reserved':26} for i in range(1922)]
        orphan_cu.append({'run':'gaq-pt-route-repair','request_id':'timeout-no-ledger','cu_reserved':18})
        self.assertEqual(gaq.stage_reservations(orphan_cu)[0],49990)
        with self.assertRaisesRegex(RuntimeError,'STAGE_CU_BUDGET_EXHAUSTED'): gaq.guard_stage_dispatch(orphan_cu,26)
        orphan_http=[{'run':'gaq-pt-route-first','request_id':f'http-{i}','cu_reserved':0} for i in range(999)]
        with self.assertRaisesRegex(RuntimeError,'STAGE_HTTP_BUDGET_EXHAUSTED'): gaq.guard_stage_dispatch(orphan_http,0,2)
        orphan_http.append({'run':'gaq-pt-route-repair','request_id':'failed-timeout','cu_reserved':0})
        with self.assertRaisesRegex(RuntimeError,'STAGE_HTTP_BUDGET_EXHAUSTED'): gaq.guard_stage_dispatch(orphan_http,0)
        self.assertEqual(gaq.stage_reservations(orphan_http)[1],1000)

    def test_resume_counts_prefix_across_runs_without_reset(self):
        rows=[{'run':'gaq-pt-route-run-a','request_id':'a-1','cu_reserved':26},{'run':'gaq-pt-route-run-b','request_id':'b-orphan','cu_reserved':1000},{'run':'other-stage','request_id':'c','cu_reserved':800000}]
        self.assertEqual(gaq.stage_reservations(rows),(1026,2))
        with self.assertRaisesRegex(RuntimeError,'STAGE_CU_BUDGET_EXHAUSTED'): gaq.guard_stage_dispatch(rows,49000)

    def test_quote_wrong_token_block_expiry_and_unknown(self):
        kw=dict(expected_input='0x01',expected_output='0x02',actual_input='0x01',actual_output='0x02',expected_block=1,actual_block=1,expiry=100,timestamp=1,quote={'status':'success','amount_in_raw':'1','amount_out_raw':'2'})
        self.assertEqual(gaq.validate_quote_input(**kw)['status'],'PROVEN_VIEW_QUOTE')
        kw['actual_output']='0x03'
        with self.assertRaisesRegex(ValueError,'token mismatch'): gaq.validate_quote_input(**kw)
        kw.update(actual_output='0x02',actual_block=2)
        with self.assertRaisesRegex(ValueError,'block mismatch'): gaq.validate_quote_input(**kw)
        kw.update(actual_block=1,expiry=1,timestamp=1)
        with self.assertRaisesRegex(ValueError,'expired'): gaq.validate_quote_input(**kw)
        self.assertEqual(gaq.validate_quote_input(expected_input='a',expected_output='b',actual_input='a',actual_output='b',expected_block=1,actual_block=1,expiry=10,timestamp=1,quote=None)['status'],'UNKNOWN')

    def test_rpc_429_secret_redaction_and_body_refusal(self):
        with self.assertRaisesRegex(RuntimeError,'RATE_LIMIT_STOP'): gaq.guard_rpc_response(429,b'busy')
        self.assertNotIn('secret',gaq.redact_url('https://x/v2/secret','secret'))
        self.assertEqual(gaq.guard_secret_body(b'{"key":"secret"}','secret'),(b'',True))

    def test_raw_metadata_bindings_and_offline_repair_audit(self):
        self.assertEqual(gaq.validate_market_probes(json.loads((gaq.REPAIR_OUT/'route_matrix.json').read_text()),gaq.REPAIR_OUT/'rpc_ledger.jsonl'),4)
        audit=gaq.audit_saved(gaq.REPAIR_OUT)
        self.assertEqual((audit['rows'],audit['route_metadata_probes'],audit['actual_quotes']),(24,4,0))

    def test_frozen_input_contract_keeps_all_24(self):
        rows,binding=gaq.verify_input()
        self.assertEqual(len(rows),24); self.assertEqual(binding['verified_ledger_requests'],1140)
        self.assertTrue(all(int(s['hf_wad'])<gaq.WAD and int(s['borrow_assets_raw'])>0 for _,_,s in rows))

if __name__=='__main__': unittest.main()
