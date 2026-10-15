import copy

PAUSED = "PAUSED"
RUNNING = "RUNNING"
TERMINATED = "TERMINATED"
RECHECK_SECONDS = 60.0
MAX_CONTINUOUS_BAD_SECONDS = 900.0


def initial_state():
    return {
        "status": RUNNING,
        "normal_streak": 0,
        "abnormal_since_monotonic": None,
        "last_group_monotonic": None,
        "last_group_utc": None,
        "state_since_monotonic": None,
        "state_since_utc": None,
        "reason": None,
    }


def transition(previous, outcome, mono, utc, now_epoch, deadline_epoch,
               reason=None, raw_sha256=None):
    """Pure state transition; caller controls actual RPC and waiting."""
    state = copy.deepcopy(previous or initial_state())
    before = state["status"]
    elapsed_bad = None
    if now_epoch >= deadline_epoch:
        state.update(status=TERMINATED, reason="absolute_deadline", normal_streak=0)
    elif outcome == "UNKNOWN":
        state.update(status=TERMINATED, reason=reason or "unknown_health", normal_streak=0)
    elif outcome not in ("GOOD", "BAD"):
        raise ValueError("outcome must be GOOD, BAD, or UNKNOWN")
    elif before == RUNNING:
        if outcome == "BAD":
            state.update(status=PAUSED, abnormal_since_monotonic=mono,
                         normal_streak=0, reason=reason or "health_unhealthy")
        else:
            state.update(reason=None, normal_streak=0)
    elif before == PAUSED:
        if outcome == "BAD":
            start = state.get("abnormal_since_monotonic")
            if start is None:
                start = mono
                state["abnormal_since_monotonic"] = start
            elapsed_bad = max(0.0, mono - start)
            state["normal_streak"] = 0
            state["reason"] = reason or "health_unhealthy"
            if elapsed_bad > MAX_CONTINUOUS_BAD_SECONDS:
                state.update(status=TERMINATED, reason="continuous_unhealthy_over_900s")
        else:
            # A good observation breaks the continuous-bad timer but leaves business paused.
            state["abnormal_since_monotonic"] = None
            last = state.get("last_group_monotonic")
            if last is None or mono - last >= RECHECK_SECONDS:
                state["normal_streak"] = int(state.get("normal_streak", 0)) + 1
            if state["normal_streak"] >= 2:
                state.update(status=RUNNING, normal_streak=0, reason=None)
            else:
                state["reason"] = "awaiting_second_normal_health_group"
    else:
        state["reason"] = state.get("reason") or "already_terminated"
    if before != state["status"] or state.get("state_since_monotonic") is None:
        state["state_since_monotonic"] = mono
        state["state_since_utc"] = utc
    state["last_group_monotonic"] = mono
    state["last_group_utc"] = utc
    event = {
        "status_before": before,
        "status_after": state["status"],
        "outcome": outcome,
        "reason": state.get("reason"),
        "normal_streak": state.get("normal_streak", 0),
        "abnormal_since_monotonic": state.get("abnormal_since_monotonic"),
        "continuous_bad_seconds": elapsed_bad,
        "group_monotonic": mono,
        "group_utc": utc,
        "state_since_monotonic": state.get("state_since_monotonic"),
        "state_since_utc": state.get("state_since_utc"),
        "deadline_precedence": state.get("reason") == "absolute_deadline",
        "raw_sha256": raw_sha256 or [],
    }
    return state, event


def next_recheck_delay(state, now_mono):
    if state.get("status") != PAUSED:
        return 0.0
    last = state.get("last_group_monotonic")
    if last is None:
        return 0.0
    return max(0.0, RECHECK_SECONDS - (now_mono - last))
