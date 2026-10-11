import json

from scripts.liq_wsnet.r046_refresh_preflight import local_head_gate


class Reply:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps(self.value).encode()


def opener_for(chain="0x1237", syncing=False, timestamp=1000, block="0x8", seen=None):
    replies = iter((Reply({"result": chain}), Reply({"result": syncing}),
                    Reply({"result":{"number":block,"timestamp":hex(timestamp)}})))
    def open_request(request, timeout):
        if seen is not None: seen.append(request.full_url)
        return next(replies)
    return open_request


def test_local_head_gate_sync_freshness_boundaries_and_unknowns():
    seen=[]
    passed = local_head_gate(opener_for(timestamp=990,seen=seen), now_epoch=1000, lease_held=True)
    assert passed["status"] == "PASS" and passed["age_seconds"] == 10
    assert passed["chain_id"] == 4663 and passed["syncing"] is False
    assert len(seen)==3 and all(url=="http://127.0.0.1:8547" for url in seen)
    assert local_head_gate(opener_for(timestamp=990), now_epoch=1000.001, lease_held=True)["status"] == "PAUSE"
    assert local_head_gate(opener_for(timestamp=989), now_epoch=1000, lease_held=True)["status"] == "PAUSE"
    assert local_head_gate(opener_for(syncing=True), now_epoch=1000, lease_held=True)["status"] == "PAUSE"
    assert local_head_gate(opener_for(timestamp=1001), now_epoch=1000, lease_held=True)["status"] == "UNKNOWN"
    assert local_head_gate(opener_for(chain="0x1"), now_epoch=1000, lease_held=True)["status"] == "UNKNOWN"

    missing = iter((Reply({"result":"0x1237"}), Reply({"result":False}), Reply({"result":None})))
    assert local_head_gate(lambda *_args, **_kwargs: next(missing), now_epoch=1000, lease_held=True)["status"] == "UNKNOWN"
    failed = local_head_gate(lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError()), now_epoch=1000, lease_held=True)
    assert failed["status"] == "UNKNOWN"


def test_paused_head_gate_checkpoints_then_retries_at_sixty_seconds():
    from scripts.liq_wsnet.r046_refresh_preflight import wait_for_local_head_gate
    states = iter(({"status":"PAUSE","reason":"node_syncing"},{"status":"PASS","age_seconds":2}))
    now = [0.0]
    sleeps = []
    checkpoints = []
    def sleep(seconds): sleeps.append(seconds); now[0] += seconds
    result = wait_for_local_head_gate(120, gate=lambda:next(states), clock=lambda:now[0],
                                      sleep=sleep, checkpoint=lambda gate,n:checkpoints.append((gate["status"],n)))
    assert result["status"] == "PASS" and sleeps == [60.0]
    assert checkpoints == [("PAUSE",1),("PASS",2)]


def test_paused_gate_releases_lease_and_does_not_run_rpc_action_until_resume():
    from contextlib import contextmanager
    from scripts.liq_wsnet.r046_refresh_preflight import run_gated_action
    states = iter(("PASS", "PAUSE", "PASS", "PASS"))
    calls = []
    sleeps = []
    @contextmanager
    def lease():
        calls.append("lease_enter")
        try: yield
        finally: calls.append("lease_exit")
    def gate(**_kwargs): return {"status":next(states)}
    result, final_gate = run_gated_action(lambda:calls.append("rpc") or 7, 120, gate=gate,
        lease=lease, clock=lambda:0, sleep=sleeps.append)
    assert result == 7 and final_gate["status"] == "PASS"
    assert calls == ["lease_enter","lease_exit","lease_enter","rpc","lease_exit"]
    assert sleeps == [60.0]
