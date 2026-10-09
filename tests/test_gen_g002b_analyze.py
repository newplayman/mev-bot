from tools.onchain_research.gen_g002b_analyze import owned_pieces, contains_block


def test_overlapping_resume_ranges_are_owned_once():
    records = [
        {'from_block': 10, 'to_block': 19, 'leaf_success': True},
        {'from_block': 15, 'to_block': 24, 'leaf_success': True},
        {'from_block': 25, 'to_block': 29, 'leaf_success': True},
    ]
    pieces = owned_pieces(records)
    assert pieces[0][1] == [(10, 19)]
    assert pieces[1][1] == [(20, 24)]
    assert pieces[2][1] == [(25, 29)]
    assert sum(hi - lo + 1 for _, spans in pieces for lo, hi in spans) == 20


def test_nonleaf_or_failed_ranges_are_not_analyzed():
    records = [
        {'from_block': 1, 'to_block': 100, 'leaf_success': False, 'split': True},
        {'from_block': 1, 'to_block': 49, 'leaf_success': True},
        {'from_block': 50, 'to_block': 100, 'leaf_success': False},
    ]
    pieces = owned_pieces(records)
    assert pieces == [(records[1], [(1, 49)])]
    assert contains_block(pieces[0][1], 49)
    assert not contains_block(pieces[0][1], 50)
