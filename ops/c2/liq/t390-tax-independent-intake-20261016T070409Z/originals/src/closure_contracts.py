"""Small decision functions shared by the collector and evidence tests."""

from __future__ import annotations

from typing import Any


def loan_net_status(borrowed: Any, repaid: Any) -> dict[str, Any]:
    if not isinstance(borrowed, int) or not isinstance(repaid, int) or borrowed <= 0:
        return {"status": "UNKNOWN", "net": None}
    net = repaid - borrowed
    return {"status": "BALANCED" if net == 0 else "UNKNOWN", "net": net}


def sample_transfer_rate(amount: Any, received: Any) -> dict[str, Any]:
    if not isinstance(amount, int) or not isinstance(received, int):
        return {"status": "UNKNOWN", "loss": None, "bps": None}
    if amount == 0:
        return {"status": "DEGENERATE", "loss": None, "bps": None}
    loss = amount - received
    if loss < 0:
        return {"status": "UNKNOWN", "loss": loss, "bps": None}
    return {"status": "DEFINED_SAMPLE_ONLY", "loss": loss, "bps_numerator": loss * 10000, "bps_denominator": amount}
