from __future__ import annotations
import copy,hashlib,json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import arb_runtime_adapter as runtime
import frozen_bridge_binding as binding
from frozen_bridge import build as frozen_build, decode_plan
CANDIDATE=Path(__file__).resolve().parents[2]
FIXTURES=CANDIDATE/"fixtures"/"bridge"
TEST_ARTIFACTS=CANDIDATE/"test-artifacts"
T506_EVIDENCE=TEST_ARTIFACTS
EXPECTED_T499_SHA="bd744c6672f31a0241d16547318507309403e96efb7a84dfd4b892b2dd0e3175"
EXPECTED_T459_SHA="3957c0b70b0078221487382b31ecb8ac08903b94131c19732a4bbd98be668645"
EXPECTED_BOUND={89990566:("a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5",1572),89991226:("f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269",932)}
def write_exclusive(path,data):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,"wb") as stream: stream.write(data); stream.flush(); os.fsync(stream.fileno())
def load_items():
 outputs=json.loads((FIXTURES/"bridge_verified_output.json").read_bytes())
 journals=[json.loads(x) for x in (FIXTURES/"nodestate-would-send-journal.jsonl").read_bytes().splitlines() if x]
 events=[json.loads(x) for x in (FIXTURES/"nodestate-events-would-send-selected.jsonl").read_bytes().splitlines() if x]
 by_id={x["event_id"]:x for x in journals}; by_block={x["event"]["block"]:x for x in events}
 return [{"bridge_output":o,"journal_record":by_id[o["event_id"]],"event_record":by_block[o["block"]]} for o in outputs]
def mutate_word(calldata,offset,value):
 raw=bytearray.fromhex(calldata[2:]); raw[offset:offset+32]=value.to_bytes(32,"big"); return "0x"+bytes(raw).hex()
def synthetic_native_state():
 return SimpleNamespace(source_sha256="1"*64,source_last_event_sha256="2"*64,source_events=1,
  daily_spent_wei={"2026-10-16":0},cumulative_spent_wei=0,next_nonce=1,used_nonces=(),pending=(),
  unknown=False,stopped=False,rollback_by_day={},consecutive_reverts=0,attempts={"arb":0,"probe":0},
  last_proof_day="2026-10-16",proof_covered_through_nonce=1)
def synthetic_attempts(): return {"sha256":"3"*64,"counts":{"arb":0,"probe":0},"nonces":()}
def initial_extension_events(native,attempts):
 summary=runtime._state_summary(native,attempts["sha256"])
 return [runtime._chain_event({"event":"import","created_utc":"2026-10-16T00:00:00Z",
  "source_native_schema":runtime.ac.NATIVE_WEI.LEDGER_SCHEMA,"source_ledger_sha256":native.source_sha256,
  "source_native_ledger_sha256":native.source_sha256,"source_last_event_sha256":native.source_last_event_sha256,
  "source_summary_sha256":runtime.sha256(runtime.canonical_json(summary)),"attempt_history_sha256":attempts["sha256"],
  "attempt_counts":attempts["counts"],"submit_started_counts":{"arb":0,"probe":0},
  "daily_spent_wei":native.daily_spent_wei,
  "cumulative_spent_wei":native.cumulative_spent_wei,"next_nonce":native.next_nonce,
  "used_nonces":list(native.used_nonces),"schema_approval_sha256":"4"*64},None,0)]
def transaction_events(nonce,index,*,reverted,fee,net_profit,day="2026-10-16"):
 rid=f"synthetic-{index}"
 tx_hash="0x"+f"{index:064x}"
 return [{"event":"reserve","attempt_id":rid,"kind":"arb","nonce":nonce,"max_cost_wei":max(100, fee),
          "utc_day":day,"registered_unix_ns":index,"state":"reserved"},
         {"event":"signed","attempt_id":rid,"nonce":nonce,"expected_tx_hash":tx_hash,
          "signed_tx_sha256":"5"*64,"signed_tx_bytes":1},
         {"event":"submit_started","attempt_id":rid,"nonce":nonce,"expected_tx_hash":tx_hash,
          "started_unix_ns":index},
         {"event":"submitted","attempt_id":rid,"nonce":nonce,"signed_tx_sha256":"5"*64,
          "tx_hash":tx_hash,"accepted_unix_ns":index},
         {"event":"settled","attempt_id":rid,"nonce":nonce,"tx_hash":tx_hash,
          "actual_fee_wei":fee,"gas_used":fee,"effective_gas_price_wei":1,"net_profit_wei":net_profit,
          "status":0 if reverted else 1,"reverted":reverted,"confirmations":15,
          "receipt_binding":{"transaction_hash":tx_hash,"block_hash":"0x"+"7"*64,
           "block_number":index,"receipt_sha256":"8"*64,"status":0 if reverted else 1,
           "gas_used":fee,"effective_gas_price_wei":1,"actual_fee_wei":fee,"confirmations":15}}]
def write_initial_extension(path,*,reverts=0,first_fee=10,success_after=False,net_loss=False,unknown=False):
 native=synthetic_native_state(); attempts=synthetic_attempts(); rows=initial_extension_events(native,attempts); nonce=1
 for i in range(1,reverts+1):
  for event in transaction_events(nonce,i,reverted=True,fee=first_fee,net_profit=-first_fee): rows.append(runtime._chain_event(event,rows[-1]["event_sha256"],len(rows)))
  nonce+=1
 if success_after:
  for event in transaction_events(nonce,100,reverted=False,fee=30,net_profit=(0 if net_loss else 20)): rows.append(runtime._chain_event(event,rows[-1]["event_sha256"],len(rows)))
 elif net_loss:
  for event in transaction_events(nonce,101,reverted=False,fee=10,net_profit=0): rows.append(runtime._chain_event(event,rows[-1]["event_sha256"],len(rows)))
 if unknown:
  rid="unknown-once"
  extra=[{"event":"reserve","attempt_id":rid,"kind":"arb","nonce":nonce,"max_cost_wei":100,"utc_day":"2026-10-16","registered_unix_ns":999,"state":"reserved"},
         {"event":"signed","attempt_id":rid,"nonce":nonce,"expected_tx_hash":"0x"+"6"*64,
          "signed_tx_sha256":"6"*64,"signed_tx_bytes":1},
         {"event":"submit_started","attempt_id":rid,"nonce":nonce,"expected_tx_hash":"0x"+"6"*64,
          "started_unix_ns":999},
         {"event":"unknown","attempt_id":rid,"error_type":"SyntheticUnknown"}]
  for event in extra: rows.append(runtime._chain_event(event,rows[-1]["event_sha256"],len(rows)))
 write_exclusive(path,b"".join(runtime.canonical_json(row)+b"\n" for row in rows)); return native,attempts
class FrozenBridgeTighteningR4Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.items=load_items(); cls.t499=json.loads((FIXTURES/"five_samples_output_1792163373.json").read_bytes())
 def test_01_real_t499_t459_bound_bytes_transform_and_unsigned_proof(self):
  raw499=(FIXTURES/"five_samples_output_1792163373.json").read_bytes(); raw459=(FIXTURES/"bridge_verified_output.json").read_bytes()
  self.assertEqual(hashlib.sha256(raw499).hexdigest(),EXPECTED_T499_SHA); self.assertEqual(hashlib.sha256(raw459).hexdigest(),EXPECTED_T459_SHA)
  good=[x for x in self.t499 if x.get("status")=="BOUND_AND_VERIFIED_SUCCESS"]; self.assertEqual(len(good),2)
  self.assertEqual(len(binding.verify_posthoc_records(self.items)),2); by_block={x["bridge_output"]["block"]:x for x in self.items}; saved=[]
  for sample in good:
   block=sample["block"]; self.assertEqual((sample["final_calldata_sha256"],sample["final_calldata_bytes"]),EXPECTED_BOUND[block])
   item=by_block[block]; source=binding.bind_posthoc_record(item); self.assertEqual((source["sha256"],source["bytes"]),EXPECTED_BOUND[block])
   result=binding.bind_sender_record_tightened(item,observed_head=block,now_epoch=source["deadline"]-1,provided_original_calldata=source["calldata"])
   self.assertEqual(source["max_block"],block+8); self.assertEqual(result["transformed_max_block"],block+1)
   self.assertEqual(result["original_sha256"],source["sha256"]); self.assertEqual(result["transformed_bytes"],source["bytes"])
   self.assertNotEqual(result["transformed_sha256"],source["sha256"])
   before=decode_plan(result["original_calldata"]); after=decode_plan(result["transformed_calldata"])
   self.assertEqual(after,dict(before,max_block_number=block+1)); self.assertEqual(result["deadline_before"],result["deadline_after"])
   self.assertEqual(result["selector_before"],result["selector_after"])
   self.assertEqual(result["field_diff"],{"max_block_number":{"before":block+8,"after":block+1}})
   saved.append({"event_id":source["event_id"],"observed_head":block,"source_block":block,"original_bound_status":"BOUND",
    "transformed_status":"ORIGINAL_BOUND_TRANSFORMED_UNSIGNED","original_bytes":source["bytes"],"original_sha256":source["sha256"],
    "original_unsigned_calldata_hex":source["calldata"],"transformed_bytes":result["transformed_bytes"],
    "transformed_sha256":result["transformed_sha256"],"transformed_unsigned_calldata_hex":result["transformed_calldata"],
    "deadline_before":result["deadline_before"],"deadline_after":result["deadline_after"],"max_block_before":source["max_block"],
    "max_block_after":result["transformed_max_block"],"decoded_before":before,"decoded_after":after,
    "t499_row_sha256":sample["final_calldata_sha256"],"t459_output_sha256":hashlib.sha256(raw459).hexdigest(),
    "bridge_sha256":binding.FROZEN_BRIDGE_SHA256})
  proof_dir=Path(tempfile.mkdtemp(prefix="t518-bridge-proof-",dir=str(TEST_ARTIFACTS)))
  write_exclusive(proof_dir/"bridge-tightening-unsigned-proof.json",json.dumps({"schema":"t506-bridge-tightening-proof/v1",
   "fixture_only":True,"signed_transaction_bytes_written":False,"samples":saved},sort_keys=True,separators=(",",":" )).encode()+b"\n")
 def test_02_repeat_same_observed_block_is_identical(self):
  item=self.items[0]; p=binding.bind_posthoc_record(item); a=binding.bind_sender_record_tightened(item,observed_head=p["block"],now_epoch=p["deadline"]-1)
  b=binding.bind_sender_record_tightened(item,observed_head=p["block"],now_epoch=p["deadline"]-1)
  self.assertEqual(a["transformed_max_block"],b["transformed_max_block"]); self.assertEqual(a["transformed_sha256"],b["transformed_sha256"])
  self.assertEqual(a["transformed_calldata"],b["transformed_calldata"])
 def test_03_expired_source_rejected(self):
  p=binding.bind_posthoc_record(self.items[0])
  with self.assertRaises(binding.BridgeBindingError) as c: binding.bind_sender_record_tightened(self.items[0],observed_head=p["block"],now_epoch=p["deadline"])
  self.assertEqual(c.exception.code,"BRIDGE_DEADLINE_EXPIRED")
 def test_04_source_max_cannot_be_widened_or_unbounded(self):
  p=binding.bind_posthoc_record(self.items[0])
  with self.assertRaises(binding.BridgeBindingError) as c: binding.bind_sender_record_tightened(self.items[0],observed_head=p["max_block"],now_epoch=p["deadline"]-1)
  self.assertEqual(c.exception.code,"BRIDGE_MAX_BLOCK_CANNOT_BE_TIGHTENED_WITHIN_SOURCE_BOUND")
 def test_05_min_profit_decrease_rejected(self):
  p=binding.bind_posthoc_record(self.items[0]); bad=mutate_word(p["calldata"],132,1)
  with self.assertRaises(binding.BridgeBindingError) as c: binding.bind_sender_record_tightened(self.items[0],observed_head=p["block"],now_epoch=p["deadline"]-1,provided_transformed_calldata=bad)
  self.assertEqual(c.exception.code,"BRIDGE_TRANSFORMED_CALLDATA_MISMATCH")
 def test_06_token_change_rejected(self):
  p=binding.bind_posthoc_record(self.items[0]); bad=mutate_word(p["calldata"],68,0)
  with self.assertRaises(binding.BridgeBindingError) as c: binding.bind_sender_record_tightened(self.items[0],observed_head=p["block"],now_epoch=p["deadline"]-1,provided_transformed_calldata=bad)
  self.assertEqual(c.exception.code,"BRIDGE_TRANSFORMED_CALLDATA_MISMATCH")
 def test_07_leg_min_out_change_rejected(self):
  p=binding.bind_posthoc_record(self.items[0]); route=copy.deepcopy(self.items[0]["bridge_output"]["route"])
  route[0]["min_out_wei"]=str(int(route[0]["min_out_wei"])+1)
  bad=frozen_build({"event_id":p["event_id"],"block":p["block"],"route":route,"amount":str(p["amount_wei"]),
   "minProfit":str(p["min_profit_wei"]),"deadline":p["deadline"],"maxBlock":p["max_block"]})["final_calldata_hex"]
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(self.items[0],observed_head=p["block"],now_epoch=p["deadline"]-1,provided_transformed_calldata=bad)
  item=copy.deepcopy(self.items[0]); item["bridge_output"]["route"][0]["min_out_wei"]=route[0]["min_out_wei"]
  with self.assertRaises(binding.BridgeBindingError): binding.bind_posthoc_record(item)
 def test_08_deadline_and_max_block_amplification_rejected(self):
  p=binding.bind_posthoc_record(self.items[0]); bads=(mutate_word(p["calldata"],196,p["max_block"]+1),mutate_word(p["calldata"],164,p["deadline"]+1))
  for bad in bads:
   with self.assertRaises(binding.BridgeBindingError) as c: binding.bind_sender_record_tightened(self.items[0],observed_head=p["block"],now_epoch=p["deadline"]-1,provided_transformed_calldata=bad)
   self.assertEqual(c.exception.code,"BRIDGE_TRANSFORMED_CALLDATA_MISMATCH")
 def test_09_wrong_journal_hash_and_selected_length_rejected(self):
  bad_hash=copy.deepcopy(self.items[0]); bad_hash["journal_record"]["calldata_sha256"]="0"*64
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(bad_hash,observed_head=bad_hash["bridge_output"]["block"],now_epoch=bad_hash["bridge_output"]["deadline"]-1)
  bad_selected=copy.deepcopy(self.items[0]); bad_selected["event_record"]["event"]["would_send"]["calldata_bytes"]=1
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(bad_selected,observed_head=bad_selected["bridge_output"]["block"],now_epoch=bad_selected["bridge_output"]["deadline"]-1)
  bad_output=copy.deepcopy(self.items[0]); bad_output["bridge_output"]["bytes"]=1
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(bad_output,observed_head=bad_output["bridge_output"]["block"],now_epoch=bad_output["bridge_output"]["deadline"]-1)
 def test_10_unbound_claim_and_cd0_minprofit1_rejected(self):
  item=copy.deepcopy(self.items[0]); item["bridge_output"]["bound_status"]="UNKNOWN"
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(item,observed_head=item["bridge_output"]["block"],now_epoch=item["bridge_output"]["deadline"]-1)
  cd0=copy.deepcopy(self.items[0]); cd0["bridge_output"]["final_calldata_hex"]=cd0["bridge_output"]["cd0_hex"]
  with self.assertRaises(binding.BridgeBindingError): binding.bind_sender_record_tightened(cd0,observed_head=cd0["bridge_output"]["block"],now_epoch=cd0["bridge_output"]["deadline"]-1)
class RollbackLedgerR4Tests(unittest.TestCase):
 def load_state(self,path,native,attempts,cap): return runtime.ArbExtensionLedger(path).load(config=SimpleNamespace(),native_state=native,attempts=attempts,rollback_cap_wei=cap)[1]
 def new_history(self,**kwargs):
  folder=Path(tempfile.mkdtemp(prefix="r4-ledger-",dir=str(TEST_ARTIFACTS))); path=folder/"extension.jsonl"
  native,attempts=write_initial_extension(path,**kwargs); return folder,path,native,attempts
 def append_events(self,path,events):
  ledger=runtime.ArbExtensionLedger(path)
  class TestLock: held=True
  for event in events: ledger.append(event,lock=TestLock())
 def test_11_nine_reverts_restart_tenth_stops(self):
  _,path,native,attempts=self.new_history(reverts=9,first_fee=10); state=self.load_state(path,native,attempts,1000)
  self.assertEqual(state["consecutive_reverts"],9); self.assertFalse(state["stopped"])
  self.append_events(path,transaction_events(10,10,reverted=True,fee=10,net_profit=-10))
  state=self.load_state(path,native,attempts,1000); self.assertEqual(state["consecutive_reverts"],10); self.assertTrue(state["stopped"])
 def test_12_utc_daily_rollback_fee_below_then_at_cap(self):
  cap=runtime.ROLLBACK_CAP_WEI
  _,path,native,attempts=self.new_history(reverts=1,first_fee=cap-1); state=self.load_state(path,native,attempts,cap)
  self.assertEqual(state["rollback_by_day"]["2026-10-16"],cap-1); self.assertFalse(state["stopped"])
  self.append_events(path,transaction_events(2,2,reverted=True,fee=1,net_profit=-1))
  state=self.load_state(path,native,attempts,cap); self.assertEqual(state["rollback_by_day"]["2026-10-16"],cap); self.assertTrue(state["stopped"])
 def test_13_success_resets_count_without_clearing_day_fee(self):
  _,path,native,attempts=self.new_history(reverts=1,first_fee=20,success_after=True); state=self.load_state(path,native,attempts,1000)
  self.assertEqual(state["consecutive_reverts"],0); self.assertEqual(state["rollback_by_day"]["2026-10-16"],20); self.assertFalse(state["stopped"])
 def test_14_status1_nonpositive_net_stops_after_one(self):
  _,path,native,attempts=self.new_history(net_loss=True); state=self.load_state(path,native,attempts,1000)
  self.assertTrue(state["stopped"]); self.assertEqual(state["consecutive_reverts"],0)
 def test_15_unknown_stops_once(self):
  _,path,native,attempts=self.new_history(unknown=True); state=self.load_state(path,native,attempts,1000)
  self.assertTrue(state["stopped"]); self.assertTrue(state["unknown"])
 def test_16_missing_or_reached_approved_wei_cap_fails_closed(self):
  self.assertEqual(runtime.approved_rollback_cap_wei(None),runtime.ROLLBACK_CAP_WEI)
  with self.assertRaises(runtime.GateFailure): runtime.budget_ceiling(kind="arb",day_cap_wei=runtime.DAY_CAP_WEI,
   day_spent_wei=0,cumulative_spent_wei=0,balance_wei=runtime.FLOOR_WEI+runtime.ARB_SINGLE_CAP_WEI,
   worst_case_cost_wei=1,rollback_today_wei=runtime.ROLLBACK_CAP_WEI,rollback_cap_wei=runtime.ROLLBACK_CAP_WEI)
