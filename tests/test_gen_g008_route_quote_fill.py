import json
import threading
import time
from pathlib import Path

import pytest
from eth_abi import encode

from tools.onchain_research.gen_g008_route_quote_fill import (
    LunaQuoteFillHook,
    V3Route,
    discover_candidate_routes,
    encode_quote_exact_output,
    evaluate_dutch_curve,
    quote_order_outputs,
    resolve_api_order_amounts,
    verify_fill_receipt,
)
from tools.onchain_research.gen_g008_uniswapx_collect import (
    CANONICAL_REACTOR,
    FILL_EVENT_TOPIC0,
    ParsedOrder,
    parse_api_order_record,
)


TOKEN_IN = "0x" + "11" * 20
TOKEN_OUT = "0x" + "22" * 20
RECIPIENT_A = "0x" + "33" * 20
RECIPIENT_B = "0x" + "44" * 20
ORDER_HASH = "0x" + "aa" * 32
SWAPPER = "0x" + "55" * 20
FILLER = "0x" + "66" * 20
TX_HASH = "0x" + "bb" * 32


def make_order(outputs=None):
    outputs = outputs or [{"token": TOKEN_OUT, "startAmount": "100", "minAmount": "90",
                           "curve": {"relativeBlocks": [10], "relativeAmounts": [10]},
                           "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"}]
    return {"type": "Dutch_V3", "chainId": 4663, "orderStatus": "open", "orderHash": ORDER_HASH,
            "swapper": SWAPPER, "nonce": "7", "input": {"token": TOKEN_IN, "startAmount": "1000",
            "maxAmount": "1000", "curve": {"relativeBlocks": [10], "relativeAmounts": [0]},
            "adjustmentPerGweiBaseFee": "0"}, "outputs": outputs,
            "cosignerData": {"decayStartBlock": 100, "inputOverride": "0", "outputOverrides": ["0"] * len(outputs)}}


def test_dutch_output_rounds_in_swapper_favor_and_input_rounds_differently():
    # Source-faithful: output decay rounds magnitude up; input decay rounds down.
    common = dict(start_amount=100, min_amount=0, max_amount=1000, decay_start_block=0,
                  current_block=1, relative_blocks=[2], relative_amounts=[3])
    assert evaluate_dutch_curve(**common, is_input=False) == 98
    assert evaluate_dutch_curve(**common, is_input=True) == 99


def test_cosigner_overrides_and_multileg_obligations_resolve_per_token():
    order = make_order([
        {"token": TOKEN_OUT, "startAmount": "100", "minAmount": "90", "curve": {"relativeBlocks": [10], "relativeAmounts": [10]}, "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"},
        {"token": TOKEN_OUT, "startAmount": "120", "minAmount": "110", "curve": {"relativeBlocks": [10], "relativeAmounts": [10]}, "recipient": RECIPIENT_B, "adjustmentPerGweiBaseFee": "0"},
    ])
    order["cosignerData"]["outputOverrides"] = ["105", "125"]
    got = resolve_api_order_amounts(order, current_block=105)
    assert [int(x["required_amount_raw"]) for x in got["outputs"]] == [100, 120]
    order["cosignerData"]["outputOverrides"] = ["95", "125"]
    with pytest.raises(ValueError, match="below signed base output"):
        resolve_api_order_amounts(order, current_block=105)


def test_curve_rejects_non_monotonic_or_wrong_dimension():
    with pytest.raises(ValueError, match="strictly increasing"):
        evaluate_dutch_curve(start_amount=5, min_amount=0, max_amount=10, decay_start_block=0,
                             current_block=2, relative_blocks=[2, 2], relative_amounts=[1, 2], is_input=False)


def test_missing_base_fee_evidence_returns_unknown_without_price_claim(tmp_path):
    order = make_order()
    order["input"]["adjustmentPerGweiBaseFee"] = "100"
    result = quote_order_outputs(order, FakeRpc(), tmp_path / "missing-watch.json", tmp_path / "missing-wl.json")
    assert result["quote_state"] == "UNKNOWN"
    assert result["gross_profit"] == result["net_profit"] == "UNKNOWN"
    assert result["legs"] == []


def test_route_encoder_reverses_exact_output_path():
    route = V3Route((TOKEN_IN, TOKEN_OUT), (500,), ("0x" + "77" * 32,), ("uniswap_v3",))
    data = encode_quote_exact_output(route, 123)[2:]
    assert data[:8] == "2f80bb1d"
    assert bytes.fromhex(data[8 + 128 + 64:]).startswith(bytes.fromhex(TOKEN_OUT[2:] + "0001f4" + TOKEN_IN[2:]))


def test_route_encoder_reverses_every_fee_for_two_hop_exact_output():
    mid = "0x" + "77" * 20
    route = V3Route((TOKEN_IN, mid, TOKEN_OUT), (100, 3000), ("p1", "p2"), ("v3", "v3"))
    data = bytes.fromhex(encode_quote_exact_output(route, 5)[2:])
    path_offset = 4 + 64 + 32
    path = data[path_offset:path_offset + 66]
    assert path == bytes.fromhex(TOKEN_OUT[2:] + "000bb8" + mid[2:] + "000064" + TOKEN_IN[2:])


def test_candidate_routes_restrict_factory_and_v4(tmp_path):
    allow = __import__("tomllib").loads(Path("tools/protocol_constants_allowlist.toml").read_text())
    factory = allow["contracts"]["univ3_factory"]["address"]
    watch = tmp_path / "watch.json"
    watch.write_text(json.dumps({"pools": {
        "0x" + "77" * 32: {"is_v3": True, "is_v4": False, "factory": factory, "fee": 500, "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": TOKEN_OUT, "venue": "uniswap_v3"},
        "0x" + "88" * 32: {"is_v3": False, "is_v4": True, "factory": factory, "fee": 500, "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": TOKEN_OUT, "venue": "uniswap_v4"},
        "0x" + "99" * 32: {"is_v3": True, "is_v4": False, "factory": "0x" + "aa" * 20, "fee": 500, "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": TOKEN_OUT, "venue": "other_v3"},
    }}))
    whitelist = tmp_path / "whitelist.json"
    whitelist.write_text(json.dumps(["0x" + "77" * 32]))
    routes = discover_candidate_routes(TOKEN_IN, TOKEN_OUT, watch, whitelist)
    assert len(routes) == 1
    assert routes[0].fees == (500,)


class FakeRpc:
    chain_id = 4663

    def __init__(self):
        self.calls = []

    def request(self, method, params=None):
        self.calls.append((method, params))
        if method == "eth_chainId":
            return {"result": "0x1237"}
        if method == "eth_blockNumber":
            return {"result": "0x69"}
        if method == "eth_call":
            assert params[1] == "0x69"
            return {"result": "0x" + encode(["uint256", "uint160[]", "uint32[]", "uint256"], [777, [], [], 123456]).hex()}
        raise AssertionError(method)


def test_quote_combines_same_token_obligations_and_reports_cost_gas(tmp_path):
    allow = __import__("tomllib").loads(Path("tools/protocol_constants_allowlist.toml").read_text())
    factory = allow["contracts"]["univ3_factory"]["address"]
    watch = tmp_path / "watch.json"
    watch.write_text(json.dumps({"pools": {"0x" + "77" * 32: {
        "is_v3": True, "is_v4": False, "factory": factory, "fee": 500,
        "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": TOKEN_OUT, "venue": "uniswap_v3"
    }}}))
    whitelist = tmp_path / "whitelist.json"
    whitelist.write_text(json.dumps(["0x" + "77" * 32]))
    order = make_order([
        {"token": TOKEN_OUT, "startAmount": "100", "minAmount": "90", "curve": {"relativeBlocks": [10], "relativeAmounts": [0]}, "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"},
        {"token": TOKEN_OUT, "startAmount": "200", "minAmount": "190", "curve": {"relativeBlocks": [10], "relativeAmounts": [0]}, "recipient": RECIPIENT_B, "adjustmentPerGweiBaseFee": "0"},
    ])
    order["cosignerData"]["outputOverrides"] = ["0", "0"]
    rpc = FakeRpc()
    result = quote_order_outputs(order, rpc, watch, whitelist)
    assert result["quote_state"] == "OBSERVED"
    assert len(result["legs"]) == 1
    leg = result["legs"][0]
    assert leg["required_output_raw"] == "300"
    assert leg["best_candidate_route"]["input_cost_raw"] == "777"
    assert leg["best_candidate_route"]["gas_estimate"] == "123456"
    assert result["cross_leg_cost_input_raw"] == "777"
    assert result["gross_input_raw"] == "223"
    assert result["gross_model_status"] == "ROUTE_MODEL_ONLY"
    assert result["net_profit"] == result["gross_profit"] == "UNKNOWN"
    assert all(method != "eth_chainId" for method, _ in rpc.calls)


def test_native_eth_output_is_quoted_via_allowlisted_weth_without_claiming_execution(tmp_path):
    allow = __import__("tomllib").loads(Path("tools/protocol_constants_allowlist.toml").read_text())
    factory = allow["contracts"]["univ3_factory"]["address"]
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    pool = "0x" + "77" * 20
    watch = tmp_path / "watch.json"
    watch.write_text(json.dumps({"pools": {pool: {
        "is_v3": True, "is_v4": False, "factory": factory, "fee": 500,
        "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": weth, "venue": "uniswap_v3"
    }}}))
    whitelist = tmp_path / "whitelist.json"
    whitelist.write_text(json.dumps([pool]))
    native = "0x" + "0" * 40
    order = make_order([
        {"token": native, "startAmount": "100", "minAmount": "90",
         "curve": {"relativeBlocks": [10], "relativeAmounts": [0]},
         "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"},
    ])
    order["cosignerData"]["outputOverrides"] = ["0"]
    result = quote_order_outputs(order, FakeRpc(), watch, whitelist)
    leg = result["legs"][0]
    assert leg["token_out"] == native
    assert leg["quote_token_out"] == weth
    assert leg["native_wrap_equivalence"] == "WRAPPED_NATIVE_1_TO_1"
    assert leg["candidate_route_count"] == 1
    assert leg["best_candidate_route"] is not None
    assert result["net_profit"] == "UNKNOWN"


def test_shared_pool_across_different_output_routes_makes_combined_cost_unknown(tmp_path):
    allow = __import__("tomllib").loads(Path("tools/protocol_constants_allowlist.toml").read_text())
    factory = allow["contracts"]["univ3_factory"]["address"]
    mid = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    token_b = "0x" + "aa" * 20
    token_c = "0x" + "bb" * 20
    pools = {
        "0x" + "01" * 20: {"is_v3": True, "is_v4": False, "factory": factory, "fee": 500, "fee_status": "VERIFIED", "token0": TOKEN_IN, "token1": mid, "venue": "uniswap_v3"},
        "0x" + "02" * 20: {"is_v3": True, "is_v4": False, "factory": factory, "fee": 500, "fee_status": "VERIFIED", "token0": mid, "token1": token_b, "venue": "uniswap_v3"},
        "0x" + "03" * 20: {"is_v3": True, "is_v4": False, "factory": factory, "fee": 500, "fee_status": "VERIFIED", "token0": mid, "token1": token_c, "venue": "uniswap_v3"},
    }
    watch = tmp_path / "watch.json"
    watch.write_text(json.dumps({"pools": pools}))
    whitelist = tmp_path / "whitelist.json"
    whitelist.write_text(json.dumps(list(pools)))
    order = make_order([
        {"token": token_b, "startAmount": "100", "minAmount": "90", "curve": {"relativeBlocks": [10], "relativeAmounts": [0]}, "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"},
        {"token": token_c, "startAmount": "200", "minAmount": "190", "curve": {"relativeBlocks": [10], "relativeAmounts": [0]}, "recipient": RECIPIENT_B, "adjustmentPerGweiBaseFee": "0"},
    ])
    order["cosignerData"]["outputOverrides"] = ["0", "0"]
    result = quote_order_outputs(order, FakeRpc(), watch, whitelist)
    assert len(result["legs"]) == 2
    assert result["cross_leg_shared_pool_detected"] is True
    assert result["cross_leg_cost_status"] == "UNKNOWN"
    assert result["cross_leg_cost_input_raw"] is None
    assert result["gross_input_raw"] == "UNKNOWN"


def test_same_input_token_output_is_direct_raw_obligation_not_a_swap(tmp_path):
    order = make_order([{"token": TOKEN_IN, "startAmount": "100", "minAmount": "90",
                         "curve": {"relativeBlocks": [10], "relativeAmounts": [0]},
                         "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"}])
    order["cosignerData"]["outputOverrides"] = ["0"]
    rpc = FakeRpc()
    result = quote_order_outputs(order, rpc, tmp_path / "missing-watch.json", tmp_path / "missing-wl.json")
    assert result["quote_state"] == "DIRECT_INPUT_TOKEN_ONLY"
    assert result["legs"][0]["direct_same_input_token"] is True
    assert result["cross_leg_cost_input_raw"] == "100"
    assert result["gross_input_raw"] == "900"
    assert result["net_profit"] == "UNKNOWN"
    assert not any(method == "eth_call" for method, _ in rpc.calls)


def test_native_input_and_weth_output_share_raw_asset_units_and_flag_wrap_cost(tmp_path):
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    order = make_order([{"token": weth, "startAmount": "100", "minAmount": "90",
                         "curve": {"relativeBlocks": [10], "relativeAmounts": [0]},
                         "recipient": RECIPIENT_A, "adjustmentPerGweiBaseFee": "0"}])
    order["input"]["token"] = "0x" + "0" * 40
    order["cosignerData"]["outputOverrides"] = ["0"]
    rpc = FakeRpc()
    result = quote_order_outputs(order, rpc, tmp_path / "missing-watch.json", tmp_path / "missing-wl.json")
    assert result["legs"][0]["direct_same_input_token"] is True
    assert result["legs"][0]["native_wrap_equivalence"] == "WRAPPED_NATIVE_1_TO_1"
    assert result["wrap_execution_cost_status"] == "UNKNOWN"
    assert result["gross_input_raw"] == "900"
    assert result["net_profit"] == "UNKNOWN"


def test_open_api_status_inside_exclusive_window_is_not_public_quote(tmp_path):
    order = make_order()
    order["cosignerData"].update({"exclusiveFiller": FILLER, "decayStartBlock": 200})
    result = quote_order_outputs(order, FakeRpc(), tmp_path / "missing-watch.json", tmp_path / "missing-wl.json")
    assert result["quote_state"] == "EXCLUSIVE_WINDOW"
    assert result["public_open_eligible"] is False
    assert result["gross_input_raw"] == "UNKNOWN"


def test_zero_exclusive_filler_is_public_before_decay_start(tmp_path):
    order = make_order()
    order["cosignerData"].update({"exclusiveFiller": "0x" + "0" * 40, "decayStartBlock": 200})
    result = quote_order_outputs(order, FakeRpc(), tmp_path / "missing-watch.json", tmp_path / "missing-wl.json")
    assert result["public_open_eligible"] is True
    assert result["quote_state"] == "UNKNOWN"
    assert result["state_tag"] == "0x69"


def test_fill_receipt_verification_binds_tx_block_filler_and_timestamp_source():
    order = ParsedOrder(order_hash=ORDER_HASH, chain_id=4663, order_type="Dutch_V3", order_status="filled",
                        swapper=SWAPPER, nonce=7, created_at=None, deadline=None, reactor=CANONICAL_REACTOR,
                        input_token=TOKEN_IN, input_amount=100, output_legs=[], cosigner_exclusive_filler=None,
                        cosigner_decay_start_block=100, cosigner_input_override=None, cosigner_output_overrides=[],
                        encoded_order="", signature="", first_seen_epoch=1, last_seen_epoch=1)
    address_topic = lambda a: "0x" + "0" * 24 + a[2:]
    log = {"address": CANONICAL_REACTOR, "topics": [FILL_EVENT_TOPIC0, ORDER_HASH, address_topic(FILLER), address_topic(SWAPPER)],
           "data": "0x" + f"{7:064x}", "transactionHash": TX_HASH, "blockNumber": "0x64"}
    receipt = {"status": "0x1", "transactionHash": TX_HASH, "blockNumber": "0x64", "logs": [log]}
    api = {"txHash": TX_HASH, "fillBlock": 100, "fillTimestamp": 1234}
    result = verify_fill_receipt(order, receipt, api)
    assert result["is_proven"] is True
    assert result["proven_filler"] == FILLER
    assert result["fill_timestamp_source"] == "API_REPORTED"
    assert result["api_reported_fill_timestamp"] == 1234
    assert result["proven_timestamp"] is None
    api["fillBlock"] = 101
    assert verify_fill_receipt(order, receipt, api)["reason"] == "api_receipt_block_mismatch"


def test_collector_hook_uses_linked_raw_and_reconciles_filled_order(tmp_path):
    api = make_order()
    api.update({"orderStatus": "filled", "txHash": TX_HASH, "fillBlock": 100, "fillTimestamp": 1234})
    api["orderHash"] = ORDER_HASH
    api["swapper"] = SWAPPER
    api["nonce"] = "7"
    api["cosignerData"].update({"exclusiveFiller": FILLER, "decayStartBlock": 101})
    raw_path = tmp_path / "raw" / "response.json"
    raw_path.parent.mkdir()
    raw_path.write_text(json.dumps({"orders": [api]}))
    topic = lambda a: "0x" + "0" * 24 + a[2:]
    log = {"address": CANONICAL_REACTOR, "topics": [FILL_EVENT_TOPIC0, ORDER_HASH, topic(FILLER), topic(SWAPPER)],
           "data": "0x" + f"{7:064x}", "transactionHash": TX_HASH, "blockNumber": "0x64"}
    receipt = {"status": "0x1", "transactionHash": TX_HASH, "blockNumber": "0x64", "logs": [log]}

    class ReceiptRpc:
        def request(self, method, params=None):
            assert method == "eth_getTransactionReceipt"
            assert params == [TX_HASH]
            return {"result": receipt}

    order = parse_api_order_record(api, 10.0)
    hook = LunaQuoteFillHook(ReceiptRpc(), tmp_path)
    event = {"raw_response_path": str(raw_path), "raw_sha256": "fixture-sha", "observation_iso": "now"}
    hook.on_order_observed(order, event)
    assert hook.close(timeout_s=2.0)
    saved = json.loads((tmp_path / "fills.jsonl").read_text().splitlines()[0])
    assert saved["fill_status"] == "PROVEN_ONCHAIN"
    assert saved["proven_filler"] == FILLER
    assert saved["exclusive_fill"] is True
    assert saved["api_reported_fill_timestamp"] == 1234


def test_collector_hook_rejects_raw_path_escape(tmp_path):
    raw_path = tmp_path.parent / "outside.json"
    raw_path.write_text('{"orders": []}')
    order = ParsedOrder(order_hash=ORDER_HASH, chain_id=4663, order_type="Dutch_V3", order_status="open",
                        swapper=SWAPPER, nonce=7, created_at=None, deadline=None, reactor=CANONICAL_REACTOR,
                        input_token=TOKEN_IN, input_amount=100, output_legs=[], cosigner_exclusive_filler=None,
                        cosigner_decay_start_block=None, cosigner_input_override=None, cosigner_output_overrides=[],
                        encoded_order="", signature="", first_seen_epoch=1, last_seen_epoch=1)
    hook = LunaQuoteFillHook(None, tmp_path)
    hook.on_order_observed(order, {"raw_response_path": str(raw_path)})
    assert hook.close(timeout_s=2.0)
    saved = json.loads((tmp_path / "hook_errors.jsonl").read_text().splitlines()[0])
    assert saved["outcome"] == "HOOK_ERROR"
    assert saved["error_type"] == "ValueError"


def test_hook_callback_is_nonblocking_and_deduplicates_terminal_fill(tmp_path):
    api = make_order()
    api.update({"orderStatus": "filled", "txHash": TX_HASH, "fillBlock": 100, "fillTimestamp": 1234})
    api["orderHash"] = ORDER_HASH
    api["swapper"] = SWAPPER
    api["nonce"] = "7"
    api["cosignerData"].update({"exclusiveFiller": FILLER, "decayStartBlock": 101})
    raw_path = tmp_path / "raw" / "response.json"
    raw_path.parent.mkdir()
    raw_path.write_text(json.dumps({"orders": [api]}))
    topic = lambda a: "0x" + "0" * 24 + a[2:]
    log = {"address": CANONICAL_REACTOR, "topics": [FILL_EVENT_TOPIC0, ORDER_HASH, topic(FILLER), topic(SWAPPER)],
           "data": "0x" + f"{7:064x}", "transactionHash": TX_HASH, "blockNumber": "0x64"}
    receipt = {"status": "0x1", "transactionHash": TX_HASH, "blockNumber": "0x64", "logs": [log]}
    entered_rpc = threading.Event()
    release_rpc = threading.Event()

    class SlowReceiptRpc:
        calls = 0
        def request(self, method, params=None):
            if method == "eth_getTransactionReceipt":
                self.calls += 1
                entered_rpc.set()
                release_rpc.wait(timeout=2.0)
                return {"result": receipt}
            if method == "eth_getBlockByNumber":
                return {"result": {"number": "0x64", "timestamp": "0x4d2"}}
            raise AssertionError(method)

    rpc = SlowReceiptRpc()
    order = parse_api_order_record(api, 10.0)
    hook = LunaQuoteFillHook(rpc, tmp_path)
    event = {"raw_response_path": str(raw_path), "raw_sha256": "fixture-sha", "observation_iso": "now",
             "observation_epoch": time.time()}
    start = time.monotonic()
    hook.on_order_observed(order, event)
    callback_duration = time.monotonic() - start
    assert callback_duration < 0.1
    assert entered_rpc.wait(timeout=1.0)
    # A terminal API status is queued once, then future polls stop issuing receipt RPCs.
    hook.on_order_updated(order, event)
    release_rpc.set()
    assert hook.close(timeout_s=2.0)
    assert rpc.calls == 1
    saved = json.loads((tmp_path / "fills.jsonl").read_text().splitlines()[0])
    assert saved["fill_status"] == "PROVEN_ONCHAIN"
    assert saved["block_timestamp_source"] == "RPC_BLOCK_HEADER"
    assert saved["proven_timestamp_source"] == "RPC_BLOCK_HEADER"
    assert saved["api_block_timestamp_delta_s"] == 0
    queue_statuses = [json.loads(x)["status"] for x in (tmp_path / "quote_fill_queue.jsonl").read_text().splitlines()]
    assert queue_statuses.count("PENDING") == 1
    assert queue_statuses.count("DONE") == 1
