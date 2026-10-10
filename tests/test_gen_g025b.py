import unittest
from tools.onchain_research.gen_g025b import event_topic, checked_result, parse_abi_events


class G025bTests(unittest.TestCase):
    def test_aave_runtime_keccak(self):
        sig = "LiquidationCall(address,address,address,uint256,uint256,address,bool)"
        expected = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
        self.assertEqual(event_topic(sig), expected)
        self.assertNotEqual(event_topic(sig[:-5] + "fal"), expected)

    def test_signature_mutation_is_rejected_by_expected_topic_guard(self):
        expected = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
        with self.assertRaises(AssertionError):
            assert event_topic("LiquidationCall(address,address,address,uint256,uint256,address,uint8)") == expected

    def test_rpc_errors_never_become_empty(self):
        for body in ({"error":{"code":-1}}, {}, None):
            with self.assertRaises(ValueError): checked_result(body)
        self.assertEqual(checked_result({"result": []}), [])

    def test_indexed_not_in_signature(self):
        events = parse_abi_events(b"event E(address indexed who, uint256 amount);")
        self.assertEqual(events["E"], "E(address,uint256)")


if __name__ == "__main__": unittest.main()
