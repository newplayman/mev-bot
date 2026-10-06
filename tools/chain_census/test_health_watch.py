import json

from tools.chain_census import health_watch as hw


class Node:
    """Chain whose head block is `lag` seconds old at each tick (lags consumed in order)."""

    def __init__(self, lags, now0=1_000_000.0):
        self.lags = list(lags)
        self.now = now0
        self.cur = None

    def clock(self):
        self.now += 10
        self.cur = self.lags.pop(0)
        return self.now

    def call(self, method, params):
        if method == "eth_syncing":
            return {"result": False}
        if method == "eth_blockNumber":
            return {"result": hex(500)}
        return {"result": {"timestamp": hex(int(self.now - self.cur))}}


def run(tmp_path, lags, consecutive=3, max_lag=5.0):
    n = Node(lags)
    sf = tmp_path / "stop"
    code = hw.run(n, 0, max_lag, consecutive, sf, tmp_path / "h.jsonl", max_ticks=len(lags),
                  sleep=lambda s: None, clock=n.clock)
    return code, sf, [json.loads(x) for x in (tmp_path / "h.jsonl").read_text().splitlines()]


def test_lag_exactly_at_threshold_is_healthy(tmp_path):
    code, sf, rows = run(tmp_path, [5, 5, 5, 5])      # lag == max_lag -> NOT a breach (strict >)
    assert code == 0 and not sf.exists()
    assert [r["lag_s"] for r in rows] == [5, 5, 5, 5]


def test_three_consecutive_breaches_stop(tmp_path):
    code, sf, rows = run(tmp_path, [6, 7, 8])
    assert code == 4 and sf.exists()
    assert [r["breach_streak"] for r in rows] == [1, 2, 3]


def test_two_breaches_do_not_stop(tmp_path):
    code, sf, _ = run(tmp_path, [6, 7])
    assert code == 0 and not sf.exists()


def test_streak_resets_on_healthy_tick(tmp_path):
    code, sf, rows = run(tmp_path, [6, 6, 1, 6, 6])   # 2,reset,2 -> never 3 in a row
    assert code == 0 and not sf.exists()
    assert [r["breach_streak"] for r in rows] == [1, 2, 0, 1, 2]


def test_unreachable_node_counts_as_breach(tmp_path):
    class Dead:
        def call(self, m, p):
            raise RuntimeError("down")
    code = hw.run(Dead(), 0, 5.0, 2, tmp_path / "s", tmp_path / "h.jsonl", max_ticks=2, sleep=lambda s: None)
    assert code == 4


def test_loadavg_null_when_missing():
    assert hw.read_loadavg("/nonexistent/loadavg") is None
