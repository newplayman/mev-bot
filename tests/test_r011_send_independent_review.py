"""Regression for the independent review's real HexBytes counterexample."""
from eth_account import Account

from scripts.liq_wsnet.r011_send_prepare import _rpc_data


def test_real_eth_account_raw_transaction_becomes_json_rpc_data():
    account = Account.create()
    signed = account.sign_transaction({
        "chainId": 4663,
        "nonce": 0,
        "to": account.address,
        "value": 0,
        "data": "0x",
        "gas": 21000,
        "maxFeePerGas": 1_000_000_000,
        "maxPriorityFeePerGas": 1_000_000_000,
        "type": 2,
    })
    raw = signed.raw_transaction
    assert isinstance(raw, bytes)
    assert not raw.hex().startswith("0x")
    wire_parameter = _rpc_data(raw)
    assert wire_parameter.startswith("0x")
    assert wire_parameter[2:] == raw.hex()
