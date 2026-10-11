import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_v4_initialize import TOPIC0, parse_initialize


def _word(value):
    if value < 0:
        value = (1 << 256) + value
    return f"{value:064x}"


def _log(pool_id="0x" + "11" * 32, *, tick=10, hooks="0x" + "00" * 20):
    return {"removed": False, "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
            "topics": [TOPIC0, pool_id, "0x" + _word(1), "0x" + _word(2)],
            "data": "0x" + _word(3000) + _word(tick) + _word(int(hooks, 16)) + _word(1 << 96) + _word(tick),
            "blockNumber": "0x10", "transactionIndex": "0x2", "blockHash": "0x" + "22" * 32,
            "transactionHash": "0x" + "33" * 32, "logIndex": "0x1"}


def test_initialize_binds_pool_currencies_fee_spacing_hook_and_identity():
    pool_id = "0x" + "11" * 32
    row = parse_initialize(_log(pool_id, tick=-60), {pool_id})
    assert row["pool_id"] == pool_id
    assert row["currency0"] == "0x" + "00" * 19 + "01"
    assert row["fee_raw"] == 3000 and row["tick_spacing"] == -60
    assert row["hooks"] == "0x" + "00" * 20 and row["block_number"] == 16
    assert row["initial_sqrt_price_x96"] == 1 << 96 and row["initial_tick"] == -60


def test_initialize_rejects_foreign_pool_removed_log_and_wrong_topic():
    pool_id = "0x" + "11" * 32
    foreign = "0x" + "44" * 32
    for log in (_log(foreign), {**_log(pool_id), "removed": True},
                {**_log(pool_id), "topics": ["0x" + "00" * 32, *_log(pool_id)["topics"][1:]]}):
        try:
            parse_initialize(log, {pool_id})
        except ValueError:
            pass
        else:
            raise AssertionError("invalid Initialize log accepted")


def test_initialize_rejects_noncanonical_address_padding_and_word_count():
    pool_id = "0x" + "11" * 32
    malformed = _log(pool_id)
    malformed["topics"][2] = "0x" + "01" + "00" * 31
    try:
        parse_initialize(malformed, {pool_id})
    except ValueError:
        pass
    else:
        raise AssertionError("noncanonical indexed address accepted")
    malformed = _log(pool_id)
    malformed["data"] = malformed["data"][:-2]
    try:
        parse_initialize(malformed, {pool_id})
    except ValueError:
        pass
    else:
        raise AssertionError("wrong ABI data length accepted")


def test_initialize_rejects_noncanonical_signed_int24_encoding():
    pool_id = "0x" + "11" * 32
    malformed = _log(pool_id)
    words = malformed["data"][2:]
    malformed["data"] = "0x" + words[:64] + _word(1 << 23) + words[128:]
    try:
        parse_initialize(malformed, {pool_id})
    except ValueError:
        pass
    else:
        raise AssertionError("noncanonical signed int24 accepted")
