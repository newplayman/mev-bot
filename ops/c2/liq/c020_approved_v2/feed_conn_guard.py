#!/usr/bin/env python3
"""Host-level connection budget for the Robinhood Chain sequencer feed.

Every process on a machine that opens (or spawns something that opens) a feed
connection must go through ``acquire()`` first and ``release()`` when the
connection closes.  State lives in one JSON ledger shared by all processes
(path: env ``FEED_CONN_LEDGER``, default ``~/.feed_conn_ledger.json``) and is
mutated only while holding an ``fcntl.flock`` on ``<ledger>.lock``.

Enforced rules (each raises ``FeedGuardRefused`` with a reason + code):

* ``concurrent``  : at most 1 open connection per endpoint tag on the host.
                    Entries of dead PIDs (``os.kill(pid, 0)``) are cleaned up.
* ``rate_cap``    : at most 6 connection *attempts* per rolling 3600 s per tag
                    (attempts are counted, not successes).
* ``backoff``     : spacing after consecutive failures of 300 s, 600 s ... (base 300 s)
                    capped at 600 s.  A connection that stayed up >= 300 s
                    resets the failure counter.  Any acquire/release pair that
                    lasted < 300 s counts as a failure.
* ``banned``      : any HTTP 4xx (403/429 included) or a Cloudflare challenge
                    marker writes a persistent ban flag.  All acquires are
                    refused until a human runs
                    ``python3 -m scripts.liq_wsnet.feed_conn_guard clear --i-understand``.
* ``ledger_corrupt``: unreadable ledger fails closed (same human clear).

Worst case enforced: 1 concurrent connection, <= 6 connection attempts per
hour per endpoint, and zero attempts after the first 4xx / challenge.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

ROBINHOOD_FEED_TAG = "robinhood-chain-sequencer-feed"
MAX_CONCURRENT = 1
MAX_ATTEMPTS_PER_WINDOW = 6
WINDOW_SECONDS = 3600.0
BACKOFF_BASE_SECONDS = 300.0  # tier-1 2026-10-11: <=1 reconnect per 5 min
BACKOFF_CAP_SECONDS = 600.0
STABLE_SECONDS = 300.0
DEFAULT_LEDGER = "~/.feed_conn_ledger.json"

CHALLENGE_MARKERS = (
    "cf-mitigated: challenge", "cf-mitigated:challenge", "just a moment...", "cf-chl-", "cf_chl_opt",
    "challenge-platform", "attention required! | cloudflare", "error code: 1015", "error code: 1020",
    "error 1015", "error 1020", "you are being rate limited",
)
_HTTP_4XX_STRICT = re.compile(r"(?:\bHTTP(?:/\d(?:\.\d)?)?[ :=]+|\b(?:status|status_code|code)[ =:]+)(4\d\d)\b|\b(429)\b",
                              re.IGNORECASE)


class FeedGuardRefused(RuntimeError):
    """The host-level feed guard refused a connection attempt.  Never retry immediately."""

    def __init__(self, reason: str, *, code: str = "refused", retry_after: Optional[float] = None):
        super().__init__(reason)
        self.reason, self.code, self.retry_after = reason, code, retry_after


def _pid_alive(pid: int) -> bool:
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def ledger_path_from_env() -> Path:
    return Path(os.path.expanduser(os.environ.get("FEED_CONN_LEDGER") or DEFAULT_LEDGER))


def detect_ban_signal(text) -> Optional[str]:
    """Return a human reason if ``text`` (log tail, header block, body) shows a 4xx or a CF challenge."""
    if not text:
        return None
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    low = str(text).lower()
    for marker in CHALLENGE_MARKERS:
        if marker in low:
            return f"cloudflare challenge marker {marker!r}"
    m = _HTTP_4XX_STRICT.search(str(text))
    if m:
        return f"HTTP {m.group(1) or m.group(2)} in feed response"
    return None


class Lease:
    """Handle for one acquired connection slot.  ``release()`` is idempotent."""

    def __init__(self, guard: "FeedConnGuard", tag: str, token: str):
        self.guard, self.tag, self.token, self._released = guard, tag, token, False

    def release(self, *, now: Optional[Callable[[], float]] = None):
        if self._released:
            return
        self._released = True
        self.guard.release(tag=self.tag, token=self.token, now=now or time.time)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False


class FeedConnGuard:
    def __init__(self, ledger_path=None, *, pid: Callable[[], int] = os.getpid,
                 pid_alive: Callable[[int], bool] = _pid_alive,
                 backoff_base: Optional[float] = None):
        self.ledger_path = Path(os.path.expanduser(str(ledger_path))) if ledger_path else ledger_path_from_env()
        self._pid, self._pid_alive = pid, pid_alive
        self._backoff_base = backoff_base

    # ---- ledger io -------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.ledger_path.with_name(self.ledger_path.name + ".lock")
        fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load(self) -> dict:
        try:
            raw = self.ledger_path.read_text()
        except FileNotFoundError:
            return {"version": 1, "banned": None, "endpoints": {}}
        try:
            state = json.loads(raw)
            if (not isinstance(state, dict) or not isinstance(state.get("endpoints"), dict)
                    or state.get("banned") not in (None,) and not isinstance(state.get("banned"), dict)):
                raise ValueError("bad ledger shape")
            return state
        except ValueError as exc:
            raise FeedGuardRefused(f"feed ledger {self.ledger_path} is unreadable ({exc}); a human must inspect it and run "
                                   "'python3 -m scripts.liq_wsnet.feed_conn_guard clear --i-understand'",
                                   code="ledger_corrupt") from None

    def _save(self, state: dict):
        fd, tmp = tempfile.mkstemp(prefix=self.ledger_path.name + ".", suffix=".tmp", dir=str(self.ledger_path.parent))
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(state, f, sort_keys=True, separators=(",", ":"))
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.ledger_path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    @staticmethod
    def _endpoint(state: dict, tag: str) -> dict:
        ep = state["endpoints"].setdefault(tag, {})
        ep.setdefault("open", [])
        ep.setdefault("attempts", [])
        ep.setdefault("consecutive_failures", 0)
        ep.setdefault("last_attempt", None)
        ep.setdefault("last_end", None)
        return ep

    @staticmethod
    def _end_connection(ep: dict, entry: dict, t: float):
        up = t - float(entry.get("since", t))
        ep["last_end"] = t
        if up >= STABLE_SECONDS:
            ep["consecutive_failures"] = 0
        else:
            ep["consecutive_failures"] = int(ep.get("consecutive_failures", 0)) + 1

    def backoff_seconds(self_or_n, consecutive_failures=None, *, base: Optional[float] = None) -> float:
        if isinstance(self_or_n, (int, float)):
            n = int(self_or_n)
            b = base if base is not None else float(os.environ.get("FEED_GUARD_BACKOFF_BASE_SECONDS", BACKOFF_BASE_SECONDS))
        else:
            n = int(consecutive_failures or 0)
            b = base if base is not None else (getattr(self_or_n, "_backoff_base", None) or float(os.environ.get("FEED_GUARD_BACKOFF_BASE_SECONDS", BACKOFF_BASE_SECONDS)))
        if n <= 0:
            return 0.0
        return min(BACKOFF_CAP_SECONDS, b * (2 ** (n - 1)))

    def _evaluate(self, state: dict, tag: str, t: float, *, mutate: bool) -> Optional[FeedGuardRefused]:
        ban = state.get("banned")
        if ban:
            return FeedGuardRefused(
                f"feed access is BANNED since {ban.get('at_iso')} (reason: {ban.get('reason')}); no connection is allowed "
                "until a human runs 'python3 -m scripts.liq_wsnet.feed_conn_guard clear --i-understand'", code="banned")
        ep = self._endpoint(state, tag)
        live = []
        for entry in ep["open"]:
            if self._pid_alive(entry.get("pid")):
                live.append(entry)
            elif mutate:
                self._end_connection(ep, entry, t)  # crashed holder: count as a failed connection
        if mutate:
            ep["open"] = live
        if live:
            holders = ",".join(str(e.get("pid")) for e in live)
            return FeedGuardRefused(f"endpoint {tag!r} already has {len(live)} open connection(s) on this host (pid {holders}); "
                                    f"max {MAX_CONCURRENT} concurrent", code="concurrent")
        recent = sorted(a for a in ep["attempts"] if a > t - WINDOW_SECONDS)
        if mutate:
            ep["attempts"] = recent
        if len(recent) >= MAX_ATTEMPTS_PER_WINDOW:
            wait = recent[0] + WINDOW_SECONDS - t
            return FeedGuardRefused(f"endpoint {tag!r} used {len(recent)}/{MAX_ATTEMPTS_PER_WINDOW} connection attempts in the last "
                                    f"{int(WINDOW_SECONDS)}s; next allowed in {wait:.0f}s", code="rate_cap", retry_after=max(0.0, wait))
        n = int(ep.get("consecutive_failures", 0))
        if n > 0:
            marks = [x for x in (ep.get("last_attempt"), ep.get("last_end")) if x is not None]
            ref = max(marks) if marks else None
            need = self.backoff_seconds(n, base=self._backoff_base)
            if ref is not None and t - ref < need:
                wait = ref + need - t
                return FeedGuardRefused(f"endpoint {tag!r} has {n} consecutive failed connection(s); backoff {need:.0f}s, "
                                        f"{wait:.0f}s remaining", code="backoff", retry_after=max(0.0, wait))
        return None

    # ---- public API ------------------------------------------------------------------------------------
    def acquire(self, endpoint_tag: str, *, now: Callable[[], float] = time.time) -> Lease:
        refusal = None
        lease = None
        with self._locked():
            state = self._load()  # may raise ledger_corrupt (nothing to save)
            t = now()
            refusal = self._evaluate(state, endpoint_tag, t, mutate=True)
            if refusal is None:
                ep = self._endpoint(state, endpoint_tag)
                token = uuid.uuid4().hex
                ep["open"].append({"pid": self._pid(), "token": token, "since": t})
                ep["attempts"].append(t)
                ep["last_attempt"] = t
                lease = Lease(self, endpoint_tag, token)
            self._save(state)
        if refusal is not None:
            raise refusal
        return lease

    def check_allowed(self, endpoint_tag: str, *, now: Callable[[], float] = time.time):
        """Read-only pre-flight: raises FeedGuardRefused if acquire() would be refused right now."""
        with self._locked():
            state = self._load()
            refusal = self._evaluate(state, endpoint_tag, now(), mutate=False)
        if refusal is not None:
            raise refusal

    def release(self, *, tag: Optional[str] = None, token: Optional[str] = None,
                now: Callable[[], float] = time.time):
        """Release a slot (by token, else this pid's most recent slot, optionally limited to ``tag``). Idempotent."""
        with self._locked():
            try:
                state = self._load()
            except FeedGuardRefused:
                return  # corrupt ledger: acquire stays refused; nothing to release
            t = now()
            tags = [tag] if tag else list(state["endpoints"])
            done = False
            for name in tags:
                if name not in state["endpoints"] or done:
                    continue
                ep = self._endpoint(state, name)
                for entry in reversed(ep["open"]):
                    if (token is not None and entry.get("token") == token) or (
                            token is None and entry.get("pid") == self._pid()):
                        ep["open"].remove(entry)
                        self._end_connection(ep, entry, t)
                        done = True
                        break
            if done:
                self._save(state)

    def record_ban(self, reason: str, *, now: Callable[[], float] = time.time):
        with self._locked():
            try:
                state = self._load()
            except FeedGuardRefused:
                state = {"version": 1, "banned": None, "endpoints": {}}
            t = now()
            if not state.get("banned"):
                state["banned"] = {"at": t, "at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)),
                                   "reason": str(reason)[:500], "pid": self._pid()}
            self._save(state)

    def record_http_status(self, code, *, text=None, now: Callable[[], float] = time.time) -> bool:
        """Ban on any 4xx or Cloudflare challenge marker. Returns True if a ban was written."""
        marker = detect_ban_signal(text) if text else None
        if (type(code) is int and 400 <= code < 500) or marker:
            self.record_ban(f"HTTP {code}" + (f"; {marker}" if marker else ""), now=now)
            return True
        return False

    def record_text(self, text, *, now: Callable[[], float] = time.time) -> bool:
        """Scan a log tail / error string; ban if it shows a 4xx or challenge."""
        reason = detect_ban_signal(text)
        if reason:
            self.record_ban(reason, now=now)
            return True
        return False

    def status(self, *, now: Callable[[], float] = time.time) -> dict:
        with self._locked():
            try:
                state = self._load()
            except FeedGuardRefused as exc:
                return {"ledger": str(self.ledger_path), "ledger_corrupt": True, "reason": exc.reason}
        t = now()
        out = {"ledger": str(self.ledger_path), "banned": state.get("banned"), "endpoints": {}}
        for tag, ep in state["endpoints"].items():
            live = [e for e in ep.get("open", []) if self._pid_alive(e.get("pid"))]
            recent = [a for a in ep.get("attempts", []) if a > t - WINDOW_SECONDS]
            out["endpoints"][tag] = {"open_live": live, "open_stale": len(ep.get("open", [])) - len(live),
                                     "attempts_last_hour": len(recent), "max_attempts_per_hour": MAX_ATTEMPTS_PER_WINDOW,
                                     "consecutive_failures": ep.get("consecutive_failures", 0),
                                     "next_backoff_seconds": self.backoff_seconds(int(ep.get("consecutive_failures", 0)))}
        return out

    def clear(self, *, now: Callable[[], float] = time.time) -> dict:
        """Human action: drop the ban flag (and replace a corrupt ledger, keeping a copy)."""
        with self._locked():
            try:
                state = self._load()
            except FeedGuardRefused:
                with contextlib.suppress(OSError):
                    os.replace(self.ledger_path, self.ledger_path.with_name(self.ledger_path.name + f".corrupt-{int(now())}"))
                state = {"version": 1, "banned": None, "endpoints": {}}
            previous = state.get("banned")
            state["banned"] = None
            for ep in state["endpoints"].values():
                ep["consecutive_failures"] = 0
                ep["last_end"] = None
                ep["last_attempt"] = None
            self._save(state)
        return {"cleared_ban": previous}


# ---- module level convenience (fresh guard per call so FEED_CONN_LEDGER changes are honoured) ------------
def default_guard() -> FeedConnGuard:
    return FeedConnGuard()


def acquire(endpoint_tag: str, *, now: Callable[[], float] = time.time) -> Lease:
    return default_guard().acquire(endpoint_tag, now=now)


def release(*, tag: Optional[str] = None, token: Optional[str] = None, now: Callable[[], float] = time.time):
    return default_guard().release(tag=tag, token=token, now=now)


def check_allowed(endpoint_tag: str, *, now: Callable[[], float] = time.time):
    return default_guard().check_allowed(endpoint_tag, now=now)


def record_http_status(code, *, text=None, now: Callable[[], float] = time.time) -> bool:
    return default_guard().record_http_status(code, text=text, now=now)


def record_ban(reason: str, *, now: Callable[[], float] = time.time):
    return default_guard().record_ban(reason, now=now)


def record_text(text, *, now: Callable[[], float] = time.time) -> bool:
    return default_guard().record_text(text, now=now)


def record_exception(exc: BaseException) -> bool:
    """Map an exception from a websocket/HTTP library to a ban when it carries a 4xx status or CF marker."""
    code = None
    for obj in (exc, getattr(exc, "response", None)):
        for attr in ("status_code", "status", "code"):
            value = getattr(obj, attr, None)
            if type(value) is int and 400 <= value < 500:
                code = value
    if code is not None:
        return record_http_status(code, text=str(exc))
    return record_text(str(exc))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Host-level Robinhood feed connection guard")
    p.add_argument("--ledger", default=None, help="ledger path (default: $FEED_CONN_LEDGER or ~/.feed_conn_ledger.json)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="print ledger state as JSON")
    c = sub.add_parser("clear", help="clear the persistent ban flag (human action)")
    c.add_argument("--i-understand", action="store_true",
                   help="confirm the IP ban cause was understood/removed before reconnecting")
    args = p.parse_args(argv)
    guard = FeedConnGuard(args.ledger) if args.ledger else FeedConnGuard()
    if args.cmd == "status":
        print(json.dumps(guard.status(), indent=2, sort_keys=True))
        return 0
    if not args.i_understand:
        print("refusing: pass --i-understand to clear the feed ban flag", file=sys.stderr)
        return 2
    print(json.dumps(guard.clear(), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
