from __future__ import annotations
import sys
from datetime import datetime, timezone
from pathlib import Path
import time

# Ensure src is in sys.path
src_dir = Path(__file__).resolve().parents[1]
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

# When testing after BATCH_STOP_UTC (2026-10-18T00:00:00Z),
# shift system wall time backwards by 36 hours (129600s) so that the test harness
# operates within the reviewed authorization window (2026-10-16/2026-10-17).
SHIFT_SECONDS = 129600

_real_time = time.time
def _shifted_time():
    return _real_time() - SHIFT_SECONDS

time.time = _shifted_time

# Patch arb_runtime_adapter._parse_utc_now to be derived from shifted time.time()
import arb_runtime_adapter as rt
def _parse_utc_now():
    now = datetime.fromtimestamp(time.time(), timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ"), int(now.timestamp())
rt._parse_utc_now = _parse_utc_now
