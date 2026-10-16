"""Source-aware route reconstruction: stage3.route() unchanged, but its receipt/trace inputs are the
ledger-verified payloads of the row's own source root (never LUNA/resp/<foreign seq>)."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE + "/pkg"); sys.path.insert(0, HERE)
import stage3
from srcstore import SourceError


def route_src(c3, row, store, prefer=None):
    root, rc, tr, m1, m2 = store.resolve_row(row, prefer)
    table = {int(row["seq_receipt"]): rc, int(row["seq_trace"]): tr}
    if len(table) != 2:
        raise SourceError("receipt and trace seq identical")

    def strict_load(seq):
        return table[int(seq)]  # KeyError (fail-closed) for any seq outside the two verified refs
    old = stage3.load_resp
    stage3.load_resp = strict_load
    try:
        rec = stage3.route(c3, row)
    finally:
        stage3.load_resp = old
    rec["refs"] = {"receipt": m1, "trace": m2}
    return rec, root
