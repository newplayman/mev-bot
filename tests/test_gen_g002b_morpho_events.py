from tools.onchain_research.gen_g002b_morpho_events import _coverage


def test_union_coverage_reports_interior_and_tail_gaps():
    got = _coverage([[10, 19], [30, 39], [15, 20]], 10, 44)
    assert got == {
        "covered_blocks": 21,
        "contiguous_prefix_blocks": 11,
        "full_window_complete": False,
        "gap_ranges": [[21, 29], [40, 44]],
    }


def test_full_window_coverage_merges_adjacent_ranges():
    assert _coverage([[1, 3], [4, 8]], 1, 8) == {
        "covered_blocks": 8,
        "contiguous_prefix_blocks": 8,
        "full_window_complete": True,
        "gap_ranges": [],
    }
