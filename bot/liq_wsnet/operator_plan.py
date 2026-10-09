"""Zero-network schedule plan for the 25-second LiqWsNet pre-sign window."""
from __future__ import annotations

import argparse
import json
import time
from typing import Sequence

from .intent import CHAIN_ID
from .operator import OperatorStop, plan_presign_window


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-time-ns", type=int, required=True,
                        help="externally supplied target timestamp in Unix nanoseconds")
    parser.add_argument("--clock-offset-ms", type=float, required=True,
                        help="read-only measured local clock offset; no clock changes")
    parser.add_argument("--max-clock-offset-ms", type=float, required=True,
                        help="reviewed bound from the externally pinned approval")
    args = parser.parse_args(argv)
    try:
        plan = plan_presign_window(args.target_time_ns, time.time_ns(),
                                   args.clock_offset_ms, args.max_clock_offset_ms)
    except (OperatorStop, ValueError) as exc:
        print(json.dumps({"status": "NOT_ACCEPTED", "reason": str(exc),
                          "chain_id": CHAIN_ID, "broadcast": False,
                          "network_access": False, "live_readiness": "NOT_READY"}, sort_keys=True))
        return 2
    plan.update({"chain_id": CHAIN_ID, "broadcast": False,
                 "network_access": False, "live_readiness": "NOT_READY",
                 "approval_checked": False, "operator_started": False})
    print(json.dumps(plan, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
