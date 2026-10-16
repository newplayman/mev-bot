import hashlib,sys,unittest
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import native_ledger_rebuild as rb
from test_native_ledger_rebuild import historical_input

def digest(b):return hashlib.sha256(b).hexdigest()
def replace_result(record,result):
    import json
    req=record['request'];raw=json.dumps({'jsonrpc':'2.0','id':req['id'],'result':result},separators=(',',':'))
    record['response_raw']=raw;record['response_sha256']=digest(raw.encode())

class HistoricalClosedDayTests(unittest.TestCase):
    def setUp(self):self.program=digest((ROOT/'native_ledger_rebuild.py').read_bytes())
    def build_pair(self):
        first_input=historical_input(self.program)
        first=rb.rebuild(first_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        second_input=historical_input(self.program,'2026-10-15',[{'input':first_input,'proof':first}],fee=20,nonce=318,balance=990)
        second=rb.rebuild(second_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        return first_input,first,second_input,second
    def test_closed_days_replay_exact_fee_carry_with_fixed_height_queries(self):
        first_input,first,second_input,second=self.build_pair()
        self.assertEqual(first['proof_mode'],'historical_closed_day')
        self.assertEqual((first['day_end_parent_number'],first['first_next_day_block_number'],first['daily_gas_spent_wei'],first['window_fee_spent_wei'],first['envelope_spent_through_day_wei']),(109,110,10,10,10))
        self.assertEqual((second['day_end_parent_number'],second['daily_gas_spent_wei'],second['window_fee_spent_wei'],second['envelope_spent_through_day_wei'],second['previous_proof_sha256']),(119,20,20,30,first['proof_sha256']))
        self.assertTrue(all('latest' not in r['request']['params'] and 'pending' not in r['request']['params'] for r in first_input['records'].values()))
        self.assertEqual((second['envelope_spent_through_day_wei']-first['envelope_spent_through_day_wei'],second['daily_gas_spent_wei']),(20,20))
    def test_historical_latest_and_wrong_day_transaction_are_rejected(self):
        from test_native_ledger_rebuild import rec
        x=historical_input(self.program);x['records']['900']=rec(900,'eth_getBlockByNumber',['latest',False],{})
        with self.assertRaisesRegex(ValueError,'HISTORICAL_QUERY_NOT_HEIGHT_PINNED'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);item=x['known_transactions'][0];receipt=__import__('json').loads(item['receipt']['response_raw'])['result'];wrong={'number':receipt['blockNumber'],'timestamp':hex(int(datetime(2026,10,15,tzinfo=timezone.utc).timestamp())),'hash':'0x'+'5'*64,'parentHash':'0x'+'b'*64}
        replace_result(item['canonical_block'],wrong)
        replace_result(item['transaction'],dict(__import__('json').loads(item['transaction']['response_raw'])['result'],blockHash=wrong['hash']))
        replace_result(item['receipt'],dict(__import__('json').loads(item['receipt']['response_raw'])['result'],blockHash=wrong['hash']))
        with self.assertRaisesRegex(ValueError,'KNOWN_TX_TIMESTAMP_OUTSIDE_UTC_DAY'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_closed_end_wrong_day_or_parent_break_fails(self):
        x=historical_input(self.program);rec=x['records'][x['record_ids']['first_next_day_block']];replace_result(rec,{'number':'0x6e','timestamp':hex(int(datetime(2026,10,15,0,0,1,tzinfo=timezone.utc).timestamp())),'hash':'0x'+'1'*64,'parentHash':'0x'+'0'*64})
        with self.assertRaisesRegex(ValueError,'UTC_END_BOUNDARY_NOT_ADJACENT_CANONICAL'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);x['record_ids']['first_next_day_block']=x['record_ids']['first_day_block']
        with self.assertRaisesRegex(ValueError,'RPC_PARAMS_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);rec=x['records'][x['record_ids']['first_day_block']];v=__import__('json').loads(rec['response_raw'])['result'];v['parentHash']='0x'+'0'*64;replace_result(rec,v)
        with self.assertRaisesRegex(ValueError,'UTC_START_BOUNDARY_NOT_ADJACENT_CANONICAL'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_missing_nonce_duplicate_fee_and_unknown_balance_fail(self):
        x=historical_input(self.program);x['known_transactions']=[]
        with self.assertRaisesRegex(ValueError,'KNOWN_TX_NONCE_COVERAGE_UNKNOWN'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);x['known_transactions'].append(x['known_transactions'][0])
        with self.assertRaisesRegex(ValueError,'KNOWN_TX_NONCE_COVERAGE_UNKNOWN'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);replace_result(x['records'][x['record_ids']['balance_at_day_end']],'0x3dd')
        with self.assertRaisesRegex(ValueError,'NATIVE_BALANCE_DELTA_UNEXPLAINED'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_prior_day_must_replay_from_complete_closed_input_not_claimed_hash(self):
        first_input,first,second_input,second=self.build_pair()
        wrapper=second_input['prior_daily_proofs'][0];wrapper['proof']['window_fee_spent_wei']+=1
        body={k:v for k,v in wrapper['proof'].items() if k!='proof_sha256'};wrapper['proof']['proof_sha256']=digest(rb.canonical(body))
        with self.assertRaisesRegex(ValueError,'PRIOR_CLOSED_DAY_REPLAY_MISMATCH'):rb.rebuild(second_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        second_input['prior_daily_proofs']=[{'proof':first}]
        with self.assertRaisesRegex(ValueError,'PRIOR_CLOSED_DAY_INPUT_OR_PROOF_MISSING'):rb.rebuild(second_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program,'2026-10-22')
        with self.assertRaisesRegex(ValueError,'UTC_DAY_OUTSIDE_AUTH_WINDOW'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_archive_volume_does_not_consume_sender46_but_sender47_stops(self):
        x=historical_input(self.program)
        for i in range(100):
            from test_native_ledger_rebuild import rec
            x['records'][str(100+i)]=rec(100+i,'eth_syncing',[],False,False,'archive')
        p=rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        self.assertEqual((p['new_rpc_count'],p['daily_gas_spent_wei']),(0,10))
        x=historical_input(self.program)
        for i in range(47):x['records'][str(200+i)]=rec(200+i,'eth_syncing',[],False,True,'sender_new')
        x['new_rpc_count']=47;x['new_rpc_record_ids']=[str(200+i) for i in range(47)]
        with self.assertRaisesRegex(ValueError,'SENDER_REMAINING_RPC_CAP_EXCEEDED'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program)
        for i,stamp in ((0,'2026-10-14T00:00:00.000Z'),(1,'2026-10-14T00:00:00.100Z')):
            row=rec(400+i,'eth_syncing',[],False,True,'sender_new');row.update({'sender_rpc_seq':i+1,'attempted_at_utc':stamp});x['records'][str(400+i)]=row
        x['new_rpc_count']=2;x['new_rpc_record_ids']=['400','401']
        with self.assertRaisesRegex(ValueError,'SENDER_RPC_RATE_EXCEEDS_2_PER_SECOND'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_sender_cap_is_shared_across_nested_closed_day_proofs(self):
        from test_native_ledger_rebuild import rec
        first_input=historical_input(self.program)
        for i in range(30):first_input['records'][str(500+i)]=rec(500+i,'eth_syncing',[],False,True,'sender_new')
        first_input['new_rpc_count']=30;first_input['new_rpc_record_ids']=[str(500+i) for i in range(30)]
        first=rb.rebuild(first_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program,'2026-10-15',[{'input':first_input,'proof':first}],fee=20,nonce=318,balance=990)
        for i in range(17):x['records'][str(700+i)]=rec(700+i,'eth_syncing',[],False,True,'sender_new')
        x['new_rpc_count']=17;x['new_rpc_record_ids']=[str(700+i) for i in range(17)]
        with self.assertRaisesRegex(ValueError,'SENDER_GLOBAL_RPC_CAP_EXCEEDED'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_sender_fresh_cannot_be_reclassified_as_cached(self):
        from test_native_ledger_rebuild import rec
        x=historical_input(self.program);x['records']['300']=rec(300,'eth_syncing',[],False,False,'cached');x['new_rpc_record_ids']=['300']
        with self.assertRaisesRegex(ValueError,'NEW_RPC_RECORD_IDS_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x['records']['300']['new_attempt']=True;x['new_rpc_count']=1
        with self.assertRaisesRegex(ValueError,'RPC_SOURCE_CLASS_ATTEMPT_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=historical_input(self.program);x['records']['renamed']=x['records'].pop('1')
        with self.assertRaisesRegex(ValueError,'RPC_RECORD_ID_KEY_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_old_date_latest_head_cannot_be_used_as_historical_closeout(self):
        from test_native_ledger_rebuild import RebuildTests
        fixture=RebuildTests();fixture.setUp();x=fixture.build_input();x['utc_day']='2026-10-14';mid=int(datetime(2026,10,14,tzinfo=timezone.utc).timestamp())
        start= x['records'][x['record_ids']['day_start_parent']];first=x['records'][x['record_ids']['first_day_block']]
        replace_result(start,{'number':'0x63','timestamp':hex(mid-1),'hash':'0x'+'a'*64,'parentHash':'0x'+'9'*64})
        replace_result(first,{'number':'0x64','timestamp':hex(mid),'hash':'0x'+'b'*64,'parentHash':'0x'+'a'*64})
        with self.assertRaisesRegex(ValueError,'CURRENT_HEAD_OUTSIDE_UTC_DAY'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)

if __name__=='__main__':unittest.main()
