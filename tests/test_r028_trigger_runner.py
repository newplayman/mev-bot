import builtins
import json
import socket
import hashlib
import threading
import queue
import time
import http.client
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.liq_wsnet import r028_trigger_runner as runner
from scripts.liq_wsnet import r028_feed_provider as feed_provider


POOL = "0x" + "12" * 20
EVENT = {"seq": 1, "recv_monotonic_ns": 1_000_000_000,
         "tx_hash": "0x" + "34" * 32, "pool_address": POOL,
         "swap_topic": runner.SWAP_TOPIC, "match_method": "calldata_verified",
         "evidence_sha256": "56" * 32}
COMPETITOR = {**EVENT, "seq": 2, "tx_hash": "0x" + "ef" * 32}


def test_default_entry_is_explicitly_offline_and_performs_no_io(monkeypatch, capsys):
    def denied(*args, **kwargs):
        raise AssertionError("offline entry attempted I/O")
    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(builtins, "open", denied)
    assert runner.main([]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["mode"] == "offline_prototype" and output["sender_state"] == "UNARMED"


def test_reviewed_r046_sample_config_checks_offline_without_key_or_transport(monkeypatch, capsys):
    def denied(*args, **kwargs):
        raise AssertionError("offline sample check attempted key or network access")
    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(runner, "R011CProductionAdapter", denied)
    sample = Path(__file__).parents[1] / "scripts" / "liq_wsnet" / "r046_probe_sample.json"
    assert runner.main(["--offline-sample-config", str(sample)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["sender_state"] == "UNARMED" and result["sample_check"]["status"] == "PASS"


def test_normalized_trigger_requires_target_and_verified_evidence():
    assert runner.validate_trigger(EVENT, POOL).seq == 1
    with pytest.raises(runner.RunnerError, match="target-pool"):
        runner.validate_trigger({**EVENT, "pool_address": "0x" + "99" * 20}, POOL)
    with pytest.raises(runner.RunnerError, match="target-pool"):
        runner.validate_trigger({**EVENT, "evidence_sha256": "bad"}, POOL)


def test_receipt_log_cannot_enter_trigger_path_and_calldata_registry_is_checked():
    with pytest.raises(runner.RunnerError):
        runner.validate_trigger({**EVENT, "match_method": "receipt_log_verified"}, POOL)
    calldata = "0x12345678" + "ab" * 24
    digest = hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()
    config = {"0x" + "99" * 20: ["0x12345678"]}
    event = {**EVENT, "router_address": "0x" + "99" * 20,
             "selector": "0x12345678", "calldata": calldata, "evidence_sha256": digest}
    assert runner.validate_trigger(event, POOL, config).selector == "0x12345678"
    with pytest.raises(runner.RunnerError, match="trusted calldata"):
        runner.validate_trigger({**event, "selector": "0x87654321"}, POOL, config)
    with pytest.raises(runner.RunnerError, match="registry"):
        runner.validate_live_config({"eoa": runner.R028_EOA, "key_file": runner.R028_KEY_FILE,
                                     "routes": {}})


def test_in_process_feed_source_blocks_and_stamps_local_monotonic_time():
    class Feed:
        def recv_until(self, deadline):
            return {**EVENT, "recv_monotonic_ns": 1}
    got = runner.InProcessFeedSource(Feed()).next_event(runner.time.monotonic() + 1)
    assert got["recv_monotonic_ns"] > 1


def test_br_throttle_uses_eira_only_below_six_seconds():
    class FakeAdapter:
        def warm_status(self, name):
            return {"socket_alive": True, "connection_reused": True,
                    "warm_seconds": 1.2, "limiter_wait_seconds": 0.001}
    class Journal:
        prior_spent = 0
        route_samples = {}
    cfg = {"gas_limit": 21000, "gas_hard_limit": 21000}
    r = runner.R028TriggerRunner(cfg, POOL, FakeAdapter(), None, Journal(), clock=lambda: 10)
    r.last_br_send_mono = 5
    assert r._choose_routes() == ("eira_az3",)
    r.last_br_send_mono = 3
    assert r._choose_routes() == runner.R028_ROUTES

def test_authorized_route_arm_selects_only_rh_official():
    class Adapter(FakeAdapter):
        def __init__(self): super().__init__(); self.warmed=[]
        def warm_status(self,name):
            self.warmed.append(name)
            return super().warm_status(name)
    adapter=Adapter(); cfg={**full_config(),'starting_nonce':256,'route_arms':['rh_official']}
    obj=runner.R028TriggerRunner(cfg,POOL,adapter,None,FakeJournal(),max_triggers=1)
    obj._current_nonce=256
    assert obj._choose_routes()==('rh_official',)
    assert adapter.warmed==['rh_official']

def test_route_arm_mismatch_is_rejected_before_any_journal_or_send():
    class Adapter(FakeAdapter):
        def __init__(self): super().__init__(); self.sent=[]
        def send(self,*args,**kwargs): self.sent.append(args); return super().send(*args,**kwargs)
    adapter=Adapter(); journal=FakeJournal()
    cfg={**full_config(),'starting_nonce':256,'route_arms':['rh_official']}
    obj=runner.R028TriggerRunner(cfg,POOL,adapter,None,journal,max_triggers=1)
    obj._current_nonce=256
    with pytest.raises(runner.RunnerError,match='dispatch route set differs'):
        obj._send_routes(('eira_az3','blockrazor_us'),b'fake-raw','0x'+'ab'*32,256)
    assert adapter.sent==[] and journal.rows==[]


def test_initial_campaign_bounds_are_fail_closed():
    class FakeAdapter:
        pass
    class Journal:
        pass
    with pytest.raises(runner.RunnerError, match="1..20"):
        runner.R028TriggerRunner({}, POOL, FakeAdapter(), None, Journal(), max_triggers=21)


def test_local_freshness_gate_uses_strict_50ms_and_seqdiff_two_boundaries():
    assert runner.stale_reason(1_000_000, 10, 51_000_000, 0, 11) == (None, 50_000_000, 1)
    assert runner.stale_reason(1_000_000, 10, 51_000_001, 0, 10)[0] == "AGE_GT_50MS"
    assert runner.stale_reason(1_000_000, 10, 2_000_000, 0, 12)[0] == "SEQ_LAG_GE_2"
    assert runner.stale_reason(2_000_000, None, 3_000_000, 0, None)[0] == "SEQUENCE_UNKNOWN"
    assert runner.stale_reason(4_000_000, 10, 3_000_000, 0, 10)[0] == "NEGATIVE_AGE"
    assert runner.stale_reason(1_000_000, 10, 2_000_000, 1_000_000, 10)[0] == "ARRIVED_BEFORE_ARMED"


@pytest.mark.parametrize("failure,expected", [
    (runner.r011.GateError("http failure", error_type="HTTPError", http_status=403,
        response_body_head="error code: 1010", elapsed_ms=12.5, connection_reused=False,
        socket_age_s=18.0), "HTTPError"),
    (http.client.RemoteDisconnected("closed"), "RemoteDisconnected"),
])
def test_route_send_unknown_journals_sanitized_diagnostics_once(failure,expected):
    class FailingAdapter(FakeAdapter):
        def send(self,*_a,**_kw): raise failure
    journal=FakeJournal(); obj=runner.R028TriggerRunner(full_config(),POOL,FailingAdapter(),None,journal,max_triggers=1)
    _,errors=obj._send_routes(("rh_official",),b"PRIVATE_RAW_TX", "0x"+"ab"*32,256)
    row=next(x for x in journal.rows if x.get("status")=="UNKNOWN")
    assert errors=={"rh_official":"UNKNOWN"} and row["error_type"]==expected
    if expected=="HTTPError":
        assert row["http_status"]==403 and row["response_body_head"].startswith("error code: 1010")
        assert row["elapsed_ms"]==12.5 and row["connection_reused"] is False and row["socket_age_s"]==18.0
    assert "PRIVATE_RAW_TX" not in json.dumps(journal.rows)


def test_arm_records_one_golden_queue_drain_without_per_event_stale_rows():
    golden_path=Path(__file__).parents[1]/"ops/c2/liq/tests/fixtures-c024-golden-event.json"
    golden=json.loads(golden_path.read_text())
    now=[10.0]
    class ArmingSource:
        def arm_sequence(self): return golden["seq"],1
        def next_event(self,deadline): now[0]=11.0; return None
    journal=FakeJournal()
    config=full_config(); config["run_timeout_seconds"]=0.02
    obj=runner.R028TriggerRunner(config,POOL,FakeAdapter(),ArmingSource(),journal,max_triggers=1,
                                clock=lambda:now[0])
    obj.run()
    drains=[row for row in journal.rows if row.get("status")=="PRE_ARM_DRAIN"]
    assert len(drains)==1 and drains[0]["count"]==1 and drains[0]["armed_seq"]==golden["seq"]
    assert not [row for row in journal.rows if row.get("status")=="TRIGGER_STALE"]


def test_feed_reader_queue_overflow_is_counted_and_stops_reader(tmp_path):
    provider = feed_provider.NitroFeedProvider(POOL, {}, client=object(), lock_path=tmp_path / "feed.lock")
    provider.events = queue.Queue(maxsize=1)
    provider.events.put(dict(EVENT))
    provider._read_next_event = lambda deadline: dict(EVENT)
    thread = threading.Thread(target=provider._reader_loop)
    thread.start(); thread.join(1)
    assert not thread.is_alive()
    assert provider.dropped_events == 1
    assert "overflow" in str(provider.reader_error)


class FakeJournal:
    prior_spent = Decimal("0")
    cumulative_spent = Decimal("0.02")
    today_trigger_count = 0
    route_samples = {}
    ledger_ready = True
    def __init__(self): self.rows = []
    def append(self, **row): self.rows.append(row)


class FakeSource:
    def __init__(self, rows): self.rows = list(rows)
    def next_event(self, deadline):
        if not self.rows:
            return None
        row = dict(self.rows.pop(0))
        row["recv_monotonic_ns"] = time.monotonic_ns()
        row["match_monotonic_ns"] = time.monotonic_ns()
        return row


class FakeAdapter:
    def __init__(self, send_error=False): self.send_error, self.loaded = send_error, False
    def preflight(self): return {"status": "READ_ONLY_PREFLIGHT", "chainId": 4663, "key_opened": False}
    def load_signer(self): self.loaded = True; return object()
    def estimate_gas(self, deadline): return 60000
    def fee_status(self, deadline): return 1, 1
    def sign(self, signer, nonce): return b"fake-raw", "0x" + "ab" * 32
    def warm_status(self, name): return {"socket_alive": True, "connection_reused": True,
                                         "warm_seconds": 2, "limiter_wait_seconds": 0}
    def send(self, route, raw, expected, nonce):
        if self.send_error and route == "blockrazor_us": raise TimeoutError("fake send timeout")
        return {"send_start_ns": runner.time.monotonic_ns(), "send_end_ns": runner.time.monotonic_ns()}
    def receipt(self, tx_hash, deadline): return {"transactionHash": tx_hash, "blockHash": "0x"+"cd"*32,
        "blockNumber":"0x64", "status":"0x1", "gasUsed":"0x5208", "gasUsedForL1":"0x0",
        "transactionIndex":hex({EVENT["tx_hash"]:0, "0x"+"ab"*32:1, "0x"+"ef"*32:2}.get(tx_hash, 1)), "effectiveGasPrice":"0x3b9aca00", "from":runner.R028_EOA,
        "to":runner.R028_EOA}
    def block(self, number, deadline): return {"hash":"0x"+"cd"*32,"number":"0x64",
        "transactions":[{"hash":EVENT["tx_hash"]},{"hash":"0x"+"ab"*32},{"hash":"0x"+"ef"*32}]}
    def head(self, deadline): return 100
    def latest_nonce(self, deadline): return 6


def full_config():
    return {"gas_limit": 21000, "gas_hard_limit": 70000, "gas_margin": 1000,
        "eth_usd_upper_bound": Decimal("2500"), "max_fee_gwei": Decimal("1"),
        "reserve_factor": Decimal("1"), "timeout_seconds": 1, "run_timeout_seconds": 0.02,
        "fee_refresh_threshold_gwei": "0.005", "confirmations": 1,
        "eoa": runner.R028_EOA, "starting_nonce": 5}


def test_full_fake_run_settles_using_canonical_positions_and_estimated_gas(tmp_path):
    journal = FakeJournal()
    adapter = FakeAdapter()
    result = runner.R028TriggerRunner(full_config(), POOL, adapter, FakeSource([EVENT, COMPETITOR]),
                                      journal, max_triggers=1,
                                      results_path=tmp_path / "results.json").run()
    assert adapter.loaded and result[0]["own_canonical_position"] == {"block_number":100,"transaction_index":1}
    assert result[0]["trigger_position"] == {"block_number":100,"transaction_index":0}
    assert result[0]["competitor"]["canonical_position"] == {"block_number":100,"transaction_index":2}
    assert result[0]["sample_quality"] == "OBSERVED_PROXY"
    assert any(row.get("status") == "SETTLED" for row in journal.rows)
    assert any(row.get("gas_limit") == 61000 for row in journal.rows)
    saved = json.loads((tmp_path / "results.json").read_text())
    assert saved["results"][0]["timing_ns"]["recv_to_match_ns"] >= 0
    assert "hotpath_fsync_count" in saved["results"][0]


def test_full_fake_run_with_async_durable_journal_measures_zero_caller_fsync(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal
    base = AppendOnlyJournal(tmp_path / "async-run.jsonl", "async-run")
    base.prior_spent = Decimal("0")
    base.cumulative_spent = Decimal("0.02")
    base.today_trigger_count = 0
    base.ledger_ready = True
    journal = AsyncAppendOnlyJournal(base)
    result_path = tmp_path / "async-results.json"
    results = runner.R028TriggerRunner(full_config(), POOL, FakeAdapter(),
        FakeSource([EVENT, COMPETITOR]), journal, max_triggers=1,
        results_path=result_path).run()
    journal.close()
    assert len(results) == 1
    saved = json.loads(result_path.read_text())["results"][0]
    assert saved["hotpath_fsync_count"] == 0
    rows = [json.loads(line) for line in (tmp_path / "async-run.jsonl").read_text().splitlines()]
    assert [r["status"] for r in rows if r["status"] in {"INTENT", "PENDING", "TRIGGER", "SEND_START", "ACK"}]
    assert any(r["status"] == "SETTLED" for r in rows)


def test_arm_pre_arm_drain_is_durable_with_real_async_append_only_journal(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal

    class ArmSequenceSource:
        def arm_sequence(self):
            return EVENT["seq"], 1
        def next_event(self, deadline):
            time.sleep(max(0, deadline - time.monotonic()))
            return None

    path = tmp_path / "pre-arm-drain.jsonl"
    base = AppendOnlyJournal(path, "c033b-pre-arm-drain")
    base.prior_spent = Decimal("0")
    base.cumulative_spent = Decimal("0.02")
    base.today_trigger_count = 0
    base.ledger_ready = True
    journal = AsyncAppendOnlyJournal(base)
    config = full_config()
    config["run_timeout_seconds"] = 0.02
    try:
        result = runner.R028TriggerRunner(config, POOL, FakeAdapter(), ArmSequenceSource(),
                                          journal, max_triggers=1).run()
    finally:
        journal.close()
    assert result == []
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    drains = [row for row in rows if row.get("status") == "PRE_ARM_DRAIN"]
    assert len(drains) == 1 and drains[0]["count"] == 1
    assert any(row.get("status") == "ARMED" for row in rows)


def test_full_fake_send_timeout_recovers_fee_then_stops_before_next_nonce():
    journal = FakeJournal()
    runner_obj = runner.R028TriggerRunner(full_config(), POOL, FakeAdapter(True), FakeSource([EVENT]),
                                          journal, max_triggers=1)
    with pytest.raises(runner.RunnerError, match="UNKNOWN; stop"):
        runner_obj.run()
    assert any(row.get("status") == "SETTLED" for row in journal.rows)
    assert any(row.get("status") == "UNKNOWN" for row in journal.rows)


def test_no_trigger_times_out_after_presign_and_discards_without_broadcast_or_nonce_advance():
    journal, adapter = FakeJournal(), FakeAdapter()
    result = runner.R028TriggerRunner(full_config(), POOL, adapter, FakeSource([]),
                                      journal, max_triggers=1).run()
    assert result == []
    assert adapter.loaded is True
    assert any(row.get("status") == "SIGNED" and row.get("cached") for row in journal.rows)
    assert not any(row.get("status") in {"PENDING", "UNKNOWN", "SEND_START"} for row in journal.rows)
    discard = [row for row in journal.rows if row.get("status") == "NOT_SENT_DISCARDED"]
    assert discard and discard[-1]["nonce"] == 5 and discard[-1]["result"] == "0x" + "ab" * 32


def test_continuous_high_rate_arrivals_are_discarded_until_global_30s_cadence():
    class Clock:
        value = 0.0
        def __call__(self): return self.value
        def sleep(self, seconds): self.value += seconds
    clock=Clock()
    class HotSource:
        seq=0
        def next_event(self, deadline):
            clock.value += 0.1
            self.seq += 1
            now=time.monotonic_ns()
            return {**EVENT,'seq':self.seq,'recv_monotonic_ns':now,'match_monotonic_ns':now,
              'tx_hash':'0x'+f'{self.seq:064x}'}
    class AdvancingNonceAdapter(FakeAdapter):
        next_nonce=6
        def latest_nonce(self, deadline):
            value=self.next_nonce; self.next_nonce+=1; return value
    journal=FakeJournal(); config=full_config(); config.update(run_timeout_seconds=90)
    got=runner.R028TriggerRunner(config,POOL,AdvancingNonceAdapter(),HotSource(),journal,clock=clock,
      sleep=clock.sleep,max_triggers=2,observation_timeout_seconds=0).run()
    starts=[r['cadence_clock_seconds'] for r in journal.rows if r.get('status')=='SEND_START']
    skips=[r for r in journal.rows if r.get('status')=='SKIPPED_CADENCE']
    assert len(got)==2 and len(starts)==4 and starts[2]-starts[0]>=30
    assert len(skips)>=2 and all(r.get('reason') is None or r['reason']=='global_send_start_min_30s' for r in skips)


def test_cached_trigger_path_has_no_post_match_rpc_warmup_or_signing():
    calls = []
    class OrderedAdapter(FakeAdapter):
        def estimate_gas(self, deadline): calls.append("estimate"); return 60000
        def fee_status(self, deadline): calls.append("fee"); return 1, 1
        def warm_status(self, name): calls.append("warm"); return super().warm_status(name)
        def load_signer(self): calls.append("keyload"); return super().load_signer()
        def sign(self, signer, nonce): calls.append("sign"); return super().sign(signer, nonce)
        def send(self, route, raw, expected, nonce):
            calls.append("send_start")
            assert raw == b"fake-raw" and expected == "0x" + "ab" * 32
            assert calls.count("estimate") == calls.count("fee") == calls.count("keyload") == calls.count("sign") == 1
            assert calls[-1] == "send_start"
            return super().send(route, raw, expected, nonce)
    class OrderedSource(FakeSource):
        def next_event(self, deadline):
            calls.append("trigger_return")
            assert calls.index("estimate") < calls.index("trigger_return")
            assert calls.index("sign") < calls.index("trigger_return")
            return super().next_event(deadline)
    journal = FakeJournal()
    result = runner.R028TriggerRunner(full_config(), POOL, OrderedAdapter(), OrderedSource([EVENT]),
                                      journal, max_triggers=1).run()
    assert result and any(x.get("status") == "SETTLED" for x in journal.rows)
    assert calls.index("trigger_return") < calls.index("send_start")
    assert calls.count("warm") == len(runner.R028_ROUTES)


def test_presign_cache_refreshes_offhot_with_same_nonce_and_distinct_hashes():
    now = [0.0]
    class AdvancingSource:
        def next_event(self, deadline): now[0] = deadline; return None
    class ChangingSignature(FakeAdapter):
        count = 0
        def sign(self, signer, nonce):
            self.count += 1
            return (f"fake-{self.count}".encode(), "0x" + f"{self.count:02x}" * 32)
    adapter, journal = ChangingSignature(), FakeJournal()
    cfg = full_config(); cfg.update(run_timeout_seconds=125, presign_cache_seconds=60)
    result = runner.R028TriggerRunner(cfg, POOL, adapter, AdvancingSource(), journal,
                                      clock=lambda: now[0], max_triggers=1).run()
    signed = [r for r in journal.rows if r.get("status") == "SIGNED"]
    discarded = [r for r in journal.rows if r.get("status") == "NOT_SENT_DISCARDED"]
    assert result == [] and len(signed) == 3 and len(discarded) == 3
    assert {r["nonce"] for r in signed + discarded} == {5}
    assert len({r["result"] for r in signed}) == 3
    assert adapter.count == 3 and not any(r.get("status") in {"PENDING", "SEND_START", "UNKNOWN"}
                                          for r in journal.rows)


def test_missing_budget_ledger_fails_before_signer_load():
    class Missing(FakeJournal): ledger_ready = False
    adapter, journal = FakeAdapter(), Missing()
    with pytest.raises(runner.RunnerError, match="complete dated"):
        runner.R028TriggerRunner(full_config(), POOL, adapter, FakeSource([EVENT]), journal, max_triggers=1).run()
    assert adapter.loaded is False
    assert any(row.get("status") == "NOT_SENT_DISCARDED" for row in journal.rows)


def test_estimate_failure_discards_nonce_without_signing_or_unknown():
    class BadEstimate(FakeAdapter):
        def estimate_gas(self, deadline): raise TimeoutError("fake estimate timeout")
    journal, adapter = FakeJournal(), BadEstimate()
    with pytest.raises(TimeoutError):
        runner.R028TriggerRunner(full_config(), POOL, adapter, FakeSource([EVENT]),
                                 journal, max_triggers=1).run()
    statuses = [row.get("status") for row in journal.rows]
    assert "NOT_SENT_DISCARDED" in statuses and "UNKNOWN" not in statuses


def test_armed_journal_failure_stops_before_send_and_discards_unsent_nonce():
    class FailArmed(FakeJournal):
        def append(self, **row):
            if row.get("status") == "ARMED":
                raise OSError("fake fsync failure")
            super().append(**row)
    class SendCountingAdapter(FakeAdapter):
        sends = 0
        def send(self, *args):
            self.sends += 1
            return super().send(*args)
    journal, adapter = FailArmed(), SendCountingAdapter()
    with pytest.raises(OSError, match="fake fsync failure"):
        runner.R028TriggerRunner(full_config(), POOL, adapter, FakeSource([EVENT]),
                                 journal, max_triggers=1).run()
    assert adapter.sends == 0
    assert any(row.get("status") == "NOT_SENT_DISCARDED" for row in journal.rows)
    assert not any(row.get("status") == "UNKNOWN" for row in journal.rows)


def test_dated_budget_ledger_recomputes_real_settled_source_and_detects_sha_change(tmp_path):
    import json
    source = tmp_path / "prior.jsonl"
    source.write_text(json.dumps({"task_run_id":"r011c-20261009T184759Z", "nonce":202,
        "status":"SETTLED", "spend_usd":"0.02"}) + "\n")
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    ledger = tmp_path / "budget.json"
    ledger.write_text(json.dumps({"coverage_complete":True, "through_utc":"2026-10-10T00:00:00Z",
        "cumulative_settled_usd":"0.02", "today_settled_usd":"0",
        "source_journal":{"path":str(source), "sha256":sha}}))
    got = runner.validate_budget_ledger(ledger, tmp_path / "r028.jsonl", utc_today="2026-10-10")
    assert got["cumulative_spent"] == Decimal("0.02") and got["settled_rows"] == 1
    source.write_text(source.read_text() + "\n")
    with pytest.raises(runner.RunnerError, match="SHA mismatch"):
        runner.validate_budget_ledger(ledger, tmp_path / "r028.jsonl", utc_today="2026-10-10")


def test_unsettled_carry_in_is_not_released_by_budget_ledger(tmp_path):
    source = tmp_path / "prior.jsonl"
    source.write_text(json.dumps({"task_run_id":"r011c-20261009T184759Z", "nonce":202,
        "status":"UNKNOWN", "spend_usd":"0"}) + "\n")
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    ledger = tmp_path / "budget.json"
    ledger.write_text(json.dumps({"coverage_complete":True, "through_utc":"2026-10-10T00:00:00Z",
        "cumulative_settled_usd":"0", "today_settled_usd":"0",
        "source_journal":{"path":str(source), "sha256":sha}}))
    with pytest.raises(runner.RunnerError, match="unresolved"):
        runner.validate_budget_ledger(ledger, tmp_path / "r028.jsonl", utc_today="2026-10-10")


def _rlp_encode(value):
    if isinstance(value, list):
        body = b"".join(_rlp_encode(x) for x in value)
        prefix = bytes([0xC0 + len(body)]) if len(body) < 56 else bytes([0xF7 + len(len(body).to_bytes((len(body).bit_length()+7)//8, 'big'))]) + len(body).to_bytes((len(body).bit_length()+7)//8, 'big')
        return prefix + body
    raw = value if isinstance(value, bytes) else (b"" if value == 0 else int(value).to_bytes((int(value).bit_length()+7)//8, "big"))
    if len(raw) == 1 and raw[0] < 0x80: return raw
    return (bytes([0x80 + len(raw)]) if len(raw) < 56 else bytes([0xB7 + len(len(raw).to_bytes((len(raw).bit_length()+7)//8, 'big'))]) + len(raw).to_bytes((len(raw).bit_length()+7)//8, 'big')) + raw


def test_fake_nitro_frame_uses_production_provider_construction_and_settles():
    import base64
    ROUTER, SELECTOR = "0x" + "99" * 20, "0x12345678"
    calldata = bytes.fromhex(SELECTOR[2:] + "00" * 12 + POOL[2:] + "00" * 16)
    fields = [bytes.fromhex("aa36a7"), b"\x01", b"\x01", b"\x02", b"\x01\x86\xa0",
              bytes.fromhex(ROUTER[2:]), b"", calldata, [], b"\x01", b"\x01", b"\x01"]
    raw_tx = b"\x02" + _rlp_encode(fields)
    l2msg = b"\x04" + raw_tx
    batch = b"\x03" + len(l2msg).to_bytes(8, "big") + l2msg
    envelope = {"messages": [{"sequenceNumber": 77, "message": {"message": {
        "l2Msg": base64.b64encode(batch).decode()}}}]}
    frame = json.dumps(envelope).encode()
    class FakeClient:
        sock = None
        def __init__(self): self.calls = 0
        def read_frame(self):
            self.calls += 1
            return (1, frame) if self.calls == 1 else None
    class EndToEndAdapter(FakeAdapter):
        def __init__(self): super().__init__(); self.calls = []
        def send(self, route, raw, expected, nonce):
            self.calls.append(("send", route, time.monotonic_ns()))
            self.tx_hash = expected
            return {"send_start_ns": time.monotonic_ns(), "send_end_ns": time.monotonic_ns()}
        def receipt(self, tx_hash, deadline):
            self.calls.append(("receipt", tx_hash, time.monotonic_ns()))
            got = super().receipt(tx_hash, deadline)
            got["transactionIndex"] = hex(0 if tx_hash != getattr(self, "tx_hash", "") else 1)
            return got
        def block(self, number, deadline):
            own = getattr(self, "tx_hash", "0x"+"ab"*32)
            return {"hash":"0x"+"cd"*32,"number":"0x64",
                    "transactions":[{"hash":tx_hash_for_trigger}, {"hash":own}]}
    # Determine the feed transaction hash directly from the same offline decoder input.
    from tools.r029_offline_decoder import decode_single_frame
    tx_hash_for_trigger = decode_single_frame(frame).tx_hashes[0]
    adapter, journal = EndToEndAdapter(), FakeJournal()
    cfg = full_config(); cfg["trusted_router_selectors"] = {ROUTER: [SELECTOR]}
    runner_obj, provider = feed_provider.build_feed_runner(
        cfg, POOL, adapter, journal, client=FakeClient(), max_triggers=1,
        observation_timeout_seconds=0)
    result = runner_obj.run()
    assert result[0]["trigger_seq"] == 77
    assert result[0]["frame_ordinal"] == 1 and result[0]["tx_ordinal"] == 0
    assert result[0]["route_ack_count"] == 2
    assert any(x.get("status") == "SETTLED" for x in journal.rows)
    assert provider.frame_index == 1 and len(adapter.calls) >= 4
    assert provider.last_event["recv_monotonic_ns"] <= min(x[2] for x in adapter.calls if x[0] == "send")
    assert result[0]["timing_ns"]["recv_to_send_ns"] > 0


def test_r028_journal_reopens_after_explicit_not_sent_discard(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal
    path = tmp_path / "r028-journal.jsonl"
    first = AppendOnlyJournal(path, "r031-20261010T230000Z")
    first.append("NOT_SENT_DISCARDED", nonce=8)
    first.close()
    second = AppendOnlyJournal(path, "r031-20261010T230001Z")
    second.append("RUN_PREFLIGHT", nonce=8)
    second.close()


def test_r028_journal_not_sent_resolves_reserve_but_unknown_remains_locked(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, GateError
    path = tmp_path / "independent-r028.jsonl"
    first = AppendOnlyJournal(path, "r032-discard")
    first.append("PENDING", nonce=9, tx_hash="0x" + "ab" * 32, worst_reserve_usd="0.2")
    first.append("NOT_SENT_DISCARDED", nonce=9, errorclass="feed_connect")
    first.close()
    reopened = AppendOnlyJournal(path, "r032-next")
    reopened.append("RUN_PREFLIGHT", nonce=10)
    reopened.close()
    unknown = AppendOnlyJournal(path, "r032-unknown")
    unknown.append("PENDING", nonce=11, tx_hash="0x" + "cd" * 32)
    unknown.append("UNKNOWN", nonce=11, errorclass="send_timeout")
    unknown.close()
    with pytest.raises(GateError, match="unresolved"):
        AppendOnlyJournal(path, "r032-blocked")


def test_provider_caches_every_same_frame_match_before_reading_again(tmp_path, monkeypatch):
    import base64
    from scripts.liq_wsnet import r028_feed_provider as provider_mod
    ROUTER, SELECTOR = "0x" + "99" * 20, "0x12345678"
    def make_tx(nonce, target=POOL):
        calldata = bytes.fromhex(SELECTOR[2:] + "00" * 12 + target[2:] + "00" * 16)
        fields = [bytes.fromhex("aa36a7"), b"\x01", b"\x01", b"\x02", b"\x01\x86\xa0",
                  bytes.fromhex(ROUTER[2:]), b"", calldata, [], b"\x01", bytes([nonce]), b"\x01"]
        return b"\x02" + _rlp_encode(fields)
    txs = [make_tx(1), make_tx(2, "0x" + "78" * 20), make_tx(3)]
    messages = [b"\x04" + tx for tx in txs]
    batch = b"\x03" + b"".join(len(m).to_bytes(8, "big") + m for m in messages)
    frame = json.dumps({"messages": [{"sequenceNumber": 81, "message": {"message": {
        "l2Msg": base64.b64encode(batch).decode()}}}]}).encode()
    class Client:
        sock = None
        def __init__(self): self.reads = 0; self.closed = False
        def connect(self, timeout=15): return {":status": "101"}
        def read_frame(self):
            self.reads += 1
            return (1, frame) if self.reads == 1 else None
        def close(self): self.closed = True
    client = Client()
    monkeypatch.setattr(provider_mod.feed_recorder, "check_existing_feed_connections", lambda: (True, "CLEAN"))
    provider = provider_mod.NitroFeedProvider(POOL, {ROUTER: [SELECTOR]}, client=client,
                                               lock_path=tmp_path / "liq-feed.lock")
    provider.connect()
    from scripts.liq_wsnet import r028_phase2 as phase2
    phase_lock = tmp_path / "liq-feed.lock"
    monkeypatch.setattr(phase2, "LOCK_PATH", phase_lock)
    with pytest.raises(RuntimeError, match="shared feed lock"):
        phase2.acquire_phase2_feed_lock()
    first = provider.next_event(time.monotonic() + 1)
    second = provider.next_event(time.monotonic() + 1)
    assert first["seq"] == second["seq"] == 81
    assert first["tx_hash"] != second["tx_hash"]
    assert first["recv_monotonic_ns"] == second["recv_monotonic_ns"]
    assert client.reads >= 1
    provider.close()
    assert client.closed
    phase_fd = phase2.acquire_phase2_feed_lock()
    provider_mod.feed_recorder.release_feed_lock(phase_fd, phase_lock)


def test_provider_refresh_timeout_returns_no_event_without_reconnect(tmp_path, monkeypatch):
    from scripts.liq_wsnet import r028_feed_provider as provider_mod
    class TimeoutClient:
        sock = None
        def __init__(self): self.connects = 0
        def connect(self, timeout=15): self.connects += 1; return {":status": "101"}
        def read_frame(self): raise socket.timeout()
        def close(self): pass
    client = TimeoutClient()
    monkeypatch.setattr(provider_mod.feed_recorder, "check_existing_feed_connections", lambda: (True, "CLEAN"))
    provider = provider_mod.NitroFeedProvider(POOL, {}, client=client, lock_path=tmp_path / "timeout.lock")
    provider.connect()
    assert provider.next_event(time.monotonic() + 1) is None
    assert client.connects == 1 and provider.reconnect_count == 0
    provider.close()


def _fake_g018_pool_evidence(pool, router, selector, calldata):
    digest = hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()
    offset = calldata[2:].lower().find(pool[2:]) // 2
    samples = []
    for i in range(5):
        tx = "0x" + f"{i+1:02x}" * 32
        samples.append({"tx_hash":tx,"router":router,"selector":selector,"calldata":calldata,
            "calldata_sha256":digest,"pool_byte_offset":offset,
            "candidate_pair":{"pool_kind":"V3","pool_address":pool,"trigger_tx":tx,"bot_tx":"0x"+f"{i+6:02x}"*32,"bot_sender":"0x"+"55"*20},
            "swap_log":{"transaction_hash":tx,"pool_address":pool,"kind":"V3","removed":False,
                "topic0":runner.SWAP_TOPIC,"block_number":"0x100","block_hash":"0x"+"ab"*32,"log_index":hex(i)}})
    return {"schema":"r035-g018-calldata-pool-evidence-v1","status":"PASS","target_pool":pool,
        "pool_kind":"V3","swap_topic":runner.SWAP_TOPIC,"rank":1,
        "rank_provenance":{"rank_metric":"unique_pool_trigger_candidate_sender_tuples","dedup_key":["pool_kind","pool_address","trigger_tx","bot_tx","bot_sender"],"ranked_top5":[{"rank":1,"pool_address":pool,"candidate_pair_rows":10,"unique_pool_trigger_candidate_sender_tuples":10}]},
        "source_artifacts":{"candidate_pairs.jsonl":"a"*64,"validated_swap_logs.jsonl":"b"*64,
            "analysis_result.json":"c"*64,"feed_raw_gzip":"d"*64},
        "typed_counts":{"candidate_pair_rows":10,"unique_pair_tuples":10,"unique_candidate_tx_hashes":5,
            "recovered_unique_candidate_tx_hashes":5,"literal_match_unique_tx_hashes":5,
            "validated_same_pool_swap_join_count":5,"proxy_min_distinct_successful_swap_tx":5},
        "proxy_threshold":{"minimum_distinct_tx":5,"basis":"distinct signed tx hashes each independently matched to a validated V3 Swap log at exact target pool with canonical topic0; proxy threshold only, not causal priority evidence"},"trusted_router_selectors":{router:[selector]},"samples":samples}


def test_main_fake_path_connects_provider_runs_and_closes_all_components(tmp_path, monkeypatch, capsys):
    import base64
    from scripts.liq_wsnet import r028_feed_provider as provider_mod
    order = []
    frame_read = threading.Event()
    ROUTER, SELECTOR = "0x" + "99" * 20, "0x12345678"
    calldata = bytes.fromhex(SELECTOR[2:] + "00" * 12 + POOL[2:] + "00" * 16)
    fields = [bytes.fromhex("aa36a7"), b"\x01", b"\x01", b"\x02", b"\x01\x86\xa0",
              bytes.fromhex(ROUTER[2:]), b"", calldata, [], b"\x01", b"\x01", b"\x01"]
    raw_tx = b"\x02" + _rlp_encode(fields)
    l2msg = b"\x04" + raw_tx
    batch = b"\x03" + len(l2msg).to_bytes(8, "big") + l2msg
    frame = json.dumps({"messages": [{"sequenceNumber": 77, "message": {"message": {
        "l2Msg": base64.b64encode(batch).decode()}}}]}).encode()
    class Client:
        sock = None
        def __init__(self): self.connected = self.closed = False; self.calls = 0
        def connect(self, timeout=15): self.connected = True; return {":status": "101"}
        def read_frame(self):
            self.calls += 1
            if self.calls == 1:
                order.append("frame")
                frame_read.set()
            return (1, frame) if self.calls == 1 else None
        def close(self): self.closed = True
    class MainAdapter(FakeAdapter):
        def __init__(self): super().__init__(); self.sent = 0; self.closed = False
        def estimate_gas(self, deadline):
            order.append("estimate")
            assert frame_read.wait(1), "reader thread stalled during fake presign RPC"
            return super().estimate_gas(deadline)
        def fee_status(self, deadline): order.append("fee"); return super().fee_status(deadline)
        def warm_status(self, name): order.append("warm"); return super().warm_status(name)
        def load_signer(self): order.append("keyload"); return super().load_signer()
        def sign(self, signer, nonce): order.append("sign"); return super().sign(signer, nonce)
        def send(self, route, raw, expected, nonce):
            order.append("send_start")
            self.sent += 1
            return {"send_start_ns": time.monotonic_ns(), "send_end_ns": time.monotonic_ns()}
        def close(self): self.closed = True
    client, adapter = Client(), MainAdapter()
    cfg = full_config(); cfg.update({"trusted_router_selectors": {ROUTER: [SELECTOR]}, "target_pool": POOL,
                                     "target_pool_evidence_sha256": "a"*64})
    config_path, proof_path, ledger_path, evidence_path = [tmp_path / n for n in
        ("config.json", "proof.json", "budget.json", "pool-evidence.json")]
    cfg["target_pool_evidence_path"] = str(evidence_path)
    config_path.write_text(json.dumps(cfg, default=str))
    evidence_path.write_text(json.dumps(_fake_g018_pool_evidence(POOL, ROUTER, SELECTOR, "0x12345678"+"00"*12+POOL[2:]+"00"*16)))
    proof_path.write_text(json.dumps({"status": "PREFLIGHT_PASS", "key_opened": False,
                                      "runner_sha256": "a"*64, "config_sha256": "a"*64}))
    ledger_path.write_text("{}")
    monkeypatch.setattr(runner, "_config_sha", lambda path: "a"*64)
    monkeypatch.setattr(runner, "validate_live_config", lambda value: {**value,
        "eth_usd_upper_bound": Decimal(str(value["eth_usd_upper_bound"])),
        "max_fee_gwei": Decimal(str(value["max_fee_gwei"])),
        "reserve_factor": Decimal(str(value["reserve_factor"]))})
    monkeypatch.setattr(runner, "validate_budget_ledger", lambda *a, **k: {"cumulative_spent": Decimal(0), "today_spent": Decimal(0)})
    monkeypatch.setattr(runner, "summarize_r028_journal", lambda *a, **k: {"cumulative_spent": Decimal(0),
        "today_spent": Decimal(0), "today_trigger_count": 0})
    monkeypatch.setattr(provider_mod.feed_recorder, "check_existing_feed_connections", lambda: (True, "CLEAN"))
    journal_path = tmp_path / "r028-independent.jsonl"
    args = ["--live", "--ack-live-risk", "--accepted-runner-sha256", "a"*64,
            "--config", str(config_path), "--preflight-proof", str(proof_path),
            "--budget-ledger", str(ledger_path), "--target-pool-evidence", str(evidence_path),
            "--journal", str(journal_path), "--task-run-id", "r032-main-fake", "--max-triggers", "1"]
    assert runner.main(args, _fake_deps={"adapter": adapter, "client": client,
                                         "lock_path": tmp_path / "liq-feed.lock"}) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETED"
    assert client.connected and client.closed and adapter.loaded and adapter.sent == 0 and adapter.closed
    journal_rows = [json.loads(line) for line in journal_path.read_text().splitlines()]
    assert any(row.get("status") == "TRIGGER_STALE" for row in journal_rows)
    assert any(row.get("status") == "NOT_SENT_DISCARDED" for row in journal_rows)
    assert json.loads(Path(str(journal_path) + ".results.json").read_text()) == {"results": []}
    frame_at = order.index("frame")
    assert frame_at < order.index("estimate")
    assert order.count("warm") == len(runner.R028_ROUTES)
    assert "send_start" not in order
    rows = [json.loads(line) for line in journal_path.read_text().splitlines()]
    assert any(row["status"] == "TRIGGER_STALE" for row in rows)
    assert all("timestamp_utc" in row and "utc_date" in row for row in rows)


def test_main_fake_connect_failure_discards_nonce_and_releases_feed_lock(tmp_path, monkeypatch):
    from scripts.liq_wsnet import r028_feed_provider as provider_mod
    ROUTER, SELECTOR = "0x" + "99" * 20, "0x12345678"
    class FailedClient:
        def connect(self, timeout=15): raise ConnectionError("fake connect failure")
        def close(self): self.closed = True
    class NoSendAdapter(FakeAdapter):
        def __init__(self): super().__init__(); self.sent = 0; self.closed = False
        def send(self, *args): self.sent += 1; raise AssertionError("send after failed connect")
        def close(self): self.closed = True
    client, adapter = FailedClient(), NoSendAdapter()
    cfg = full_config(); cfg.update({"trusted_router_selectors": {ROUTER: [SELECTOR]}, "target_pool": POOL,
                                     "target_pool_evidence_sha256": "a"*64})
    config_path, proof_path, ledger_path, evidence_path = [tmp_path / n for n in
        ("config.json", "proof.json", "budget.json", "pool-evidence.json")]
    cfg["target_pool_evidence_path"] = str(evidence_path)
    config_path.write_text(json.dumps(cfg, default=str))
    evidence_path.write_text(json.dumps({"status": "PASS", "method": "unique_signed_tx_to_selector_calldata_contains_registry_pool",
        "feed_raw_sha256": "c"*64, "minimum_unique_tx_required": 5,
        "target_pool": POOL, "trusted_router_selectors": cfg["trusted_router_selectors"],
        "top_candidates": [{"pool_address": POOL, "router_address": ROUTER, "selector": SELECTOR,
            "unique_tx_count": 5, "pool_registry_basis": {"pair": "WETH/USDG", "swap_topic": runner.SWAP_TOPIC,
                                                               "sample_topic_count": 1}}],
        "candidates": [{"pool_address": POOL,
        "pair": "WETH/USDG", "swap_topic": runner.SWAP_TOPIC, "swap_count": 5,
        "sample_topic_count": 1, "source_sha256": "a"*64, "sample_sha256": "b"*64,
        "source_path": "offline"}]}))
    proof_path.write_text(json.dumps({"status": "PREFLIGHT_PASS", "key_opened": False,
                                      "runner_sha256": "a"*64, "config_sha256": "a"*64}))
    ledger_path.write_text("{}")
    monkeypatch.setattr(runner, "_config_sha", lambda path: "a"*64)
    monkeypatch.setattr(runner, "validate_live_config", lambda value: {**value,
        "eth_usd_upper_bound": Decimal(str(value["eth_usd_upper_bound"])),
        "max_fee_gwei": Decimal(str(value["max_fee_gwei"])),
        "reserve_factor": Decimal(str(value["reserve_factor"]))})
    monkeypatch.setattr(runner, "validate_budget_ledger", lambda *a, **k: {"cumulative_spent": Decimal(0), "today_spent": Decimal(0)})
    monkeypatch.setattr(runner, "summarize_r028_journal", lambda *a, **k: {"cumulative_spent": Decimal(0),
        "today_spent": Decimal(0), "today_trigger_count": 0})
    monkeypatch.setattr(provider_mod.feed_recorder, "check_existing_feed_connections", lambda: (True, "CLEAN"))
    journal_path, lock_path = tmp_path / "r028-independent.jsonl", tmp_path / "liq-feed.lock"
    args = ["--live", "--ack-live-risk", "--accepted-runner-sha256", "a"*64, "--config", str(config_path),
            "--preflight-proof", str(proof_path), "--budget-ledger", str(ledger_path),
            "--target-pool-evidence", str(evidence_path), "--journal", str(journal_path),
            "--task-run-id", "r032-connect-fail", "--max-triggers", "1"]
    with pytest.raises(ConnectionError, match="fake connect failure"):
        runner.main(args, _fake_deps={"adapter": adapter, "client": client, "lock_path": lock_path})
    rows = [json.loads(line) for line in journal_path.read_text().splitlines()]
    assert rows[-1]["status"] == "NOT_SENT_DISCARDED"
    assert adapter.loaded is False and adapter.sent == 0 and adapter.closed and client.closed
    lock_fd = provider_mod.feed_recorder.acquire_feed_lock(lock_path)
    provider_mod.feed_recorder.release_feed_lock(lock_fd, lock_path)


def test_signed_tx_parser_handles_legacy_type1_and_type2_and_rejects_bad_shape():
    to = bytes.fromhex("99" * 20)
    data = bytes.fromhex("12345678" + "ab" * 24)
    legacy = _rlp_encode([b"\x01", b"\x02", b"\x03", to, b"", data,
                          b"\x25", b"\x01", b"\x01"])
    type1 = b"\x01" + _rlp_encode([b"\x01", b"\x01", b"\x02", b"\x03", to,
                                   b"", data, [], b"\x01", b"\x01", b"\x01"])
    type2 = b"\x02" + _rlp_encode([b"\x01", b"\x01", b"\x02", b"\x03", b"\x04", to,
                                   b"", data, [], b"\x01", b"\x01", b"\x01"])
    for raw, expected_type in ((legacy, "0"), (type1, "1"), (type2, "2")):
        tx_to, tx_data, tx_type = feed_provider.signed_tx_fields(raw)
        assert (tx_to, tx_data, tx_type) == ("0x" + to.hex(), "0x" + data.hex(), expected_type)
    with pytest.raises(ValueError):
        feed_provider.signed_tx_fields(type2[:-2])


def test_future_match_is_local_timing_unknown_but_never_funds_unknown_or_send():
    class FutureSource(FakeSource):
        def next_event(self, deadline):
            row = super().next_event(deadline)
            row["match_monotonic_ns"] = time.monotonic_ns() + 10_000_000_000
            return row
    class CountSend(FakeAdapter):
        sends = 0
        def send(self, *args): self.sends += 1; return super().send(*args)
    journal, adapter = FakeJournal(), CountSend()
    with pytest.raises(runner.RunnerError, match="NOT_SENT_DISCARDED"):
        runner.R028TriggerRunner(full_config(), POOL, adapter, FutureSource([EVENT]), journal,
                                 max_triggers=1).run()
    assert adapter.sends == 0
    assert any(r.get("status") == "NOT_SENT_DISCARDED" and r.get("timing_status") == "UNKNOWN" for r in journal.rows)
    assert not any(r.get("status") == "UNKNOWN" for r in journal.rows)


def test_armed_fact_persists_worst_case_reserve():
    journal = FakeJournal()
    runner.R028TriggerRunner(full_config(), POOL, FakeAdapter(), FakeSource([]), journal,
                             max_triggers=1).run()
    armed = next(r for r in journal.rows if r.get("status") == "ARMED")
    assert Decimal(armed["worst_reserve_usd"]) > 0


def test_feed_close_keeps_exclusive_lock_if_reader_remains_alive(tmp_path, monkeypatch):
    releases = []
    class Client:
        def close(self): pass
    class AliveReader:
        def join(self, timeout): assert timeout == 2.0
        def is_alive(self): return True
    provider = feed_provider.NitroFeedProvider(POOL, {}, client=Client(), lock_path=tmp_path / "held.lock")
    provider.lock_fd = 123
    provider.reader = AliveReader()
    monkeypatch.setattr(feed_provider.feed_recorder, "release_feed_lock", lambda *a: releases.append(a))
    with pytest.raises(RuntimeError, match="lock retained"):
        provider.close()
    assert not releases and provider.lock_fd == 123


def test_armed_reserve_is_locked_in_carryin_and_summary_until_not_sent(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal
    path = tmp_path / "carry-live.jsonl"
    run_id = "r035-20261010T235900Z"
    journal = AppendOnlyJournal(path, run_id)
    journal.append("ARMED", nonce=31, spend_usd="0.125", worst_reserve_usd="0.125")
    summary = runner.summarize_r028_journal(path, utc_today="2026-10-10")
    assert summary["unresolved_nonce_count"] == 1
    def ledger_doc(label):
        raw = path.read_bytes(); source = tmp_path / f"{label}.jsonl"; source.write_bytes(raw)
        doc = {"coverage_complete":True,"through_utc":"2026-10-10T00:00:00Z",
               "cumulative_settled_usd":"0","today_settled_usd":"0",
               "source_journal":{"path":str(source),"sha256":hashlib.sha256(raw).hexdigest()}}
        ledger = tmp_path / f"{label}.json"; ledger.write_text(json.dumps(doc)); return ledger
    with pytest.raises(runner.RunnerError, match="unresolved spend/nonce"):
        runner.validate_budget_ledger(ledger_doc("armed"), tmp_path / "independent.jsonl", utc_today="2026-10-10")
    journal.append("UNKNOWN", nonce=31, spend_usd="0.125")
    with pytest.raises(runner.RunnerError, match="unresolved spend/nonce"):
        runner.validate_budget_ledger(ledger_doc("unknown"), tmp_path / "independent.jsonl", utc_today="2026-10-10")
    journal.append("NOT_SENT_DISCARDED", nonce=31, spend_usd="0", errorclass="never_broadcast")
    journal.close()
    assert runner.summarize_r028_journal(path, utc_today="2026-10-10")["unresolved_nonce_count"] == 0
    assert runner.validate_budget_ledger(ledger_doc("discarded"), tmp_path / "independent.jsonl", utc_today="2026-10-10")["cumulative_spent"] == 0


def test_real_g018_evidence_validates_and_tampers_fail_closed():
    import copy
    doc=json.loads(Path("ops/t2/liq/T001/R035-G018-TOP1-TRUSTED-EVIDENCE.json").read_text())
    pool,trusted=runner._validate_g018_pool_evidence(doc)
    assert pool==doc["target_pool"] and trusted==doc["trusted_router_selectors"]
    mutants=[]
    wrong=copy.deepcopy(doc); wrong["samples"][0]["swap_log"]["pool_address"]="0x"+"99"*20; mutants.append(wrong)
    wrong=copy.deepcopy(doc); wrong["samples"][0]["selector"]="0x12345678"; mutants.append(wrong)
    wrong=copy.deepcopy(doc); wrong["samples"][1]["tx_hash"]=wrong["samples"][0]["tx_hash"]; mutants.append(wrong)
    wrong=copy.deepcopy(doc); wrong["samples"]=wrong["samples"][:4]; wrong["typed_counts"]["literal_match_unique_tx_hashes"]=4; wrong["typed_counts"]["validated_same_pool_swap_join_count"]=4; mutants.append(wrong)
    for bad in mutants:
        with pytest.raises(runner.RunnerError): runner._validate_g018_pool_evidence(bad)
