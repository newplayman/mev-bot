import datetime as dt

from tools.onchain_research.gen_g002b_day_boundaries import first_block_at_or_after, utc_midnights


def test_boundary_search_uses_actual_timestamp_function():
    timestamp = lambda block: 1_000 + block * 7
    assert first_block_at_or_after(1_050, 0, 20, timestamp) == 8
    assert timestamp(7) < 1_050 <= timestamp(8)


def test_utc_midnights_cover_calendar_slices_of_partial_seven_day_window():
    start = int(dt.datetime(2026, 10, 2, 11, 5, 38, tzinfo=dt.timezone.utc).timestamp())
    end = int(dt.datetime(2026, 10, 9, 11, 5, 38, tzinfo=dt.timezone.utc).timestamp())
    got = utc_midnights(start, end)
    assert [x.isoformat() for x in got] == [
        "2026-10-03T00:00:00+00:00", "2026-10-04T00:00:00+00:00",
        "2026-10-05T00:00:00+00:00", "2026-10-06T00:00:00+00:00",
        "2026-10-07T00:00:00+00:00", "2026-10-08T00:00:00+00:00",
        "2026-10-09T00:00:00+00:00",
    ]
