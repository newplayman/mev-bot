import json
from pathlib import Path

from Crypto.Hash import keccak

from tools.onchain_research import cycle_closure as m

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
INDEXES = [DATA / f"g024{x}/parent-review2/main-replay/fixtures.json" for x in ("au", "av")]


def _sync_topic():
    k = keccak.new(digest_bits=256)
    k.update(b"Sync(uint112,uint112)")
    return "0x" + k.hexdigest()


def _pair(logs):
    h, bh = "0x" + "22" * 32, "0x" + "33" * 32
    a, p = "0x" + "11" * 20, "0x" + "44" * 20
    tx = {"hash": h, "from": a, "to": p, "value": "0x0", "blockHash": bh, "blockNumber": "0x1"}
    rc = {"transactionHash": h, "from": a, "to": p, "status": "0x1", "blockHash": bh,
          "blockNumber": "0x1", "gasUsed": "0x1", "effectiveGasPrice": "0x1", "logs": logs}
    for i, log in enumerate(logs):
        log.update(transactionHash=h, blockHash=bh, logIndex=hex(i))
    return tx, rc


def test_signature_is_computed_and_matches_real_receipt_topics():
    assert m.SYNC == _sync_topic()
    found = []
    for index in INDEXES:
        for row in json.loads(index.read_text()):
            for ordinal, log in enumerate(row["receipt"]["logs"]):
                if log.get("topics", [None])[0] == m.SYNC:
                    found.append((index, row, ordinal, log))
    assert len(found) >= 2
    for _, row, ordinal, log in found[:2]:
        out = m.analyze(row["tx"], row["receipt"], chain=row.get("namespace", {}).get("chain", "unknown"))
        decoded = next(x for x in out["informational_events"] if x["index"] == ordinal)
        assert int(decoded["reserve0_raw"]) == int(log["data"][2:66], 16)
        assert int(decoded["reserve1_raw"]) == int(log["data"][66:130], 16)
        assert decoded["logIndex"] == log["logIndex"] and decoded["identity"] == "UNKNOWN"


def test_sync_never_counts_as_swap_or_flow():
    topic = m.SYNC
    data = "0x" + (123).to_bytes(32, "big").hex() + (456).to_bytes(32, "big").hex()
    tx, rc = _pair([{"address": "0x" + "55" * 20, "topics": [topic], "data": data}])
    result = m.analyze(tx, rc, chain="offline")
    assert result["informational_events"][0]["reserve0_raw"] == "123"
    assert result["informational_events"][0]["reserve1_raw"] == "456"
    assert result["swap_event_count"] == 0
    assert all(all(int(x["out"]) == int(x["in"]) == 0 for x in v["gross_raw"].values())
                   for v in result["actors"].values())
    assert result["observed_token_cycle"] is False
    assert result["full_closure"] is None


def test_malformed_sync_padding_overflow_and_unknown_topics_remain_unknown():
    topic = m.SYNC
    valid = (5).to_bytes(32, "big") + (6).to_bytes(32, "big")
    cases = [(valid[:1] + b"\1" + valid[2:], [topic]),
             ((1 << 112).to_bytes(32, "big") + valid[32:], [topic]),
             (valid, [topic, "0x" + "00" * 32])]
    for raw, topics in cases:
        tx, rc = _pair([{"address": "0x" + "55" * 20, "topics": topics, "data": "0x" + raw.hex()}])
        out = m.analyze(tx, rc)
        assert not out["informational_events"]
        assert out["observed_token_cycle"] is None
        assert "malformed_sync" in " ".join(out["unknown_reasons"])
    tx, rc = _pair([{"address": "0x" + "55" * 20, "topics": ["0x" + "99" * 32], "data": "0x"}])
    out = m.analyze(tx, rc)
    assert out["observed_token_cycle"] is None
    assert "unknown_or_unsupported_topic" in " ".join(out["unknown_reasons"])


def test_original_single_swap_and_failed_receipt_regressions_stay_closed():
    base = Path(__file__).parents[1] / "tools/onchain_research/fixtures/cycle_closure"
    x = json.loads((base / "ordinary_swap_berachain.json").read_text())
    out = m.analyze(x["tx"], x["receipt"], chain=x["chain"])
    assert out["swap_event_count"] == 1 and out["observed_token_cycle"] is None
    failed = json.loads((base / "failed_berachain_00329.json").read_text())
    out = m.analyze(failed["tx"], failed["receipt"], chain=failed["chain"])
    assert out["status"] == 0 and out["observed_token_cycle"] is False


def test_two_actor_joint_offset_does_not_create_single_actor_cycle():
    h, bh = "0x" + "22" * 32, "0x" + "33" * 32
    a, b, pool = ("0x" + "11" * 20, "0x" + "22" * 20, "0x" + "44" * 20)
    x, y = "0x" + "aa" * 20, "0x" + "bb" * 20
    def topic_addr(addr): return "0x" + "00" * 12 + addr[2:]
    swap_topic = next(iter(m.SWAP_SIGNATURES))
    def log(addr, topics, data, i):
        return {"address": addr, "topics": topics, "data": data, "transactionHash": h,
                "blockHash": bh, "logIndex": hex(i)}
    word = lambda n: "0x" + format(n, "064x")
    logs = [
        log(x, [m.TRANSFER, topic_addr(a), topic_addr(pool)], word(10), 0),
        log(pool, [swap_topic, topic_addr(a), topic_addr(b)], "0x" + "00" * 128, 1),
        log(y, [m.TRANSFER, topic_addr(pool), topic_addr(a)], word(10), 2),
        log(y, [m.TRANSFER, topic_addr(b), topic_addr(pool)], word(10), 3),
        log(pool, [swap_topic, topic_addr(a), topic_addr(b)], "0x" + "00" * 128, 4),
        log(x, [m.TRANSFER, topic_addr(pool), topic_addr(b)], word(10), 5),
    ]
    tx, rc = _pair(logs)
    tx["from"], tx["to"] = a, b
    rc["from"], rc["to"] = a, b
    out = m.analyze(tx, rc, chain="test")
    assert out["swap_event_count"] == 2
    assert out["observed_token_cycle"] is False
    assert not any(out["actor_cycle_assets"].values())


def test_real_positive_is_not_tested_without_selected_source_evidence():
    # The bounded replay tool, rather than a synthetic fixture, decides whether one exists.
    assert all(index.is_file() for index in INDEXES)


def test_parent_two_actual_cycles_remain_observed_with_economic_closure_unknown():
    from tools.onchain_research import gen_g024ba_real_fixture as ba
    _, pairs, _ = ba.scan()
    wanted = {"sample-03", "sample-07"}; found = set()
    for item in pairs:
        row = item["row"]
        if row["sample_id"] not in wanted:
            continue
        ba.verify_pair(item["index"], row)
        out = m.analyze(row["tx"], row["receipt"], chain=row["namespace"]["chain"])
        flows = ba.independent_flows(row["tx"], row["receipt"])
        assert out["observed_token_cycle"] is True and out["swap_event_count"] >= 2
        assert ba._m_matches_independent(out, flows) and ba._positive(out, flows)
        assert out["full_closure"] is None and out["net_profit"] == "UNKNOWN"
        found.add(row["sample_id"])
    assert found == wanted
