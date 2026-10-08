#!/usr/bin/env python3
"""Independent offline tests for T006 guard-state attribution."""
import importlib.util
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("guard_attribution", HERE / "guard_attribution.py")
ga = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ga)


EXECUTOR = "0x" + "aa" * 20
V3_POOL = "0x" + "bb" * 20
V4_POOL = "0x" + "cc" * 32
OWN_HASH = "0x" + "dd" * 32
TX_A = "0x" + "01" * 32
TX_B = "0x" + "02" * 32
LO, HI = 100, 200


def word(value):
    if isinstance(value, str) and value.startswith("0x"):
        raw = bytes.fromhex(value[2:])
        return raw.rjust(32, b"\0")
    return int(value).to_bytes(32, "big")


def calldata(guards):
    """Build two-head-word calldata with StaticPoolGuard[] at byte offset 128."""
    body = word(64) + word(128) + word(0) + word(0) + word(len(guards))
    for kind, target, pool_id, lo, hi, which in guards:
        body += word(kind) + word(target) + word(pool_id) + word(lo) + word(hi) + word(which)
    return "0x" + ga.EXECUTE_GUARDED_SELECTOR + body.hex()


def v3log(block, index, price, tx=TX_A, log_index=0):
    data = word(1) + word(2) + word(price) + word(3) + word(4)
    return {"address":V3_POOL,"topics":[next(iter(ga.V3_SWAP_TOPICS))],"data":"0x"+data.hex(),
            "blockNumber":hex(block),"transactionHash":tx,"transactionIndex":hex(index),"logIndex":hex(log_index)}


def v4log(block, index, price, tx=TX_A, log_index=0):
    data = word(1) + word(2) + word(price) + word(3) + word(4) + word(5) + word(6)
    return {"address":ga.V4_POOL_MANAGER,"topics":[ga.V4_SWAP_TOPIC,V4_POOL,"0x"+"00"*32],"data":"0x"+data.hex(),
            "blockNumber":hex(block),"transactionHash":tx,"transactionIndex":hex(index),"logIndex":hex(log_index)}


def evidence(guard_kind=2, quote_block=10, landing=14, own_index=9, observed=90, logs=None, coverage=True):
    target = V3_POOL if guard_kind == 2 else ga.V4_POOL_MANAGER
    pool_id = "0x" + "00"*32 if guard_kind == 2 else V4_POOL
    dummy_target = "0x" + "ee" * 20
    guards = [(1,dummy_target,"0x"+"00"*32,1,10,0),(guard_kind,target,pool_id,LO,HI,0)]
    own = {"hash":OWN_HASH,"to":EXECUTOR,"input":calldata(guards),"transactionIndex":hex(own_index)}
    receipt = {"status":"0x1","transactionHash":OWN_HASH,"blockNumber":hex(landing),"transactionIndex":hex(own_index),
               "logs":[{"address":EXECUTOR,"topics":[ga.ARBSKIPPED_TOPIC],"data":"0x"+(1).to_bytes(32,"big").hex()+int(observed).to_bytes(32,"big").hex(),"blockNumber":hex(landing),"transactionIndex":hex(own_index)}]}
    pool_key = pool_id if guard_kind == 3 else target
    cov = {"no_rpc_error":True,"empty_blocks_are_successfully_queried":True,"successful_queries":1,
           "queried_blocks":list(range(quote_block,landing+1)) if coverage else [b for b in range(quote_block,landing+1) if b != quote_block],
           "pool_keys":[pool_key]}
    block_map = {"coverage":cov,"blocks":{b:{"transactions":[{"hash":OWN_HASH,"transactionIndex":hex(own_index)}]} for b in range(quote_block,landing+1)}}
    return own,receipt,{"logs":logs or [],"coverage":cov},block_map


class GuardAttributionTests(unittest.TestCase):
    def test_decodes_guards_array_bounds_and_pool_identity(self):
        own, _, _, _ = evidence()
        guards = ga.decode_static_pool_guards(own["input"])
        self.assertEqual(len(guards), 2)
        self.assertEqual((guards[1]["kind"],guards[1]["target"],guards[1]["lo"],guards[1]["hi"]),(2,V3_POOL,LO,HI))
        self.assertEqual(guards[1]["pool_key"],V3_POOL)

    def test_decode_skip_requires_executor_emitter_match(self):
        own, receipt, _, _ = evidence(observed=90)
        self.assertEqual(ga.decode_arb_skipped(own,receipt)["guard_index"],1)
        receipt["logs"][0]["address"] = "0x" + "ee"*20
        self.assertIsNone(ga.decode_arb_skipped(own,receipt))

    def test_intervening_block_price_match_is_classified_as_evidence(self):
        logs = [v3log(10,5,150),v3log(12,7,90,TX_B)]
        own, receipt, selected, blocks = evidence(logs=logs)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"LATER_BLOCK_POOL_MOVE")
        self.assertEqual(out["evidence_label"],"LATER_BLOCK_PRICE_MATCH")
        self.assertEqual(out["classified_evidence"]["source_tx"],TX_B)
        self.assertFalse(out["root_cause_established"])

    def test_missing_coverage_keeps_price_match_fact_but_classification_unknown(self):
        logs = [v3log(10,5,150),v3log(12,7,90,TX_B)]
        own, receipt, selected, blocks = evidence(logs=logs,coverage=False)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"UNKNOWN")
        self.assertEqual(out["evidence_label"],"LATER_BLOCK_PRICE_MATCH")
        self.assertIsNone(out["classified_evidence"])

    def test_qb_close_outside_requires_complete_coverage(self):
        logs = [v3log(10,5,90),v3log(12,7,90,TX_B)]
        own, receipt, selected, blocks = evidence(logs=logs)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"QUOTE_GUARD_ALREADY_INVALID_AT_QB_CLOSE")
        own, receipt, selected, blocks = evidence(logs=logs,coverage=False)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"UNKNOWN")

    def test_prior_same_block_price_match(self):
        logs = [v3log(10,5,150),v3log(14,7,90,TX_B)]
        own, receipt, selected, blocks = evidence(logs=logs)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"PRIOR_SAME_BLOCK_POOL_MOVE")

    def test_v4_swap_uses_pool_id_and_actual_data_word(self):
        own, receipt, _, _ = evidence(guard_kind=3,observed=90)
        logs = [v4log(10,5,150),v4log(12,7,90,TX_B)]
        _, _, selected, blocks = evidence(guard_kind=3,logs=logs)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"LATER_BLOCK_POOL_MOVE")
        self.assertEqual(out["price_states"][-1]["pool_type"],"V4")

    def test_v2_reserve_guard_stays_unknown(self):
        own, receipt, selected, blocks = evidence(guard_kind=1)
        out = ga.attribute_guard_skip(own,receipt,10,selected,blocks)
        self.assertEqual(out["classification"],"UNKNOWN")
        self.assertEqual(out["reason"],"V2_reserve_state_not_measured")


if __name__ == "__main__":
    unittest.main()
