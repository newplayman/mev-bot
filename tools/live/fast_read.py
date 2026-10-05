#!/usr/bin/env python3
"""
tools/live/fast_read.py -- R20-LIVE-SPEED: the OPTIONAL low-latency read endpoint of the live runner (default OFF).

The RH public RPC answers in ~1 s per call and its head trails the sequencer, while the runner needs 5-8 reads per
order. With ``--fast-read-secrets-file PATH`` (or ``--fast-read-endpoint-env NAME``) EVERY read of the runner --
including the reads of the submitter (nonce / head / receipts), which is handed the same budgeted transport -- goes to
ONE paid read endpoint (Chainstack, billed per RU) instead of the public RPC. Nothing falls back to the public RPC.

Rules (every one of them is covered by a test and by a mutation experiment):
  * the URL comes from the shadow's dotenv secrets file (``tools.shadow.provider.load_provider_config``: live may import
    shadow, never the other way round) or from a named environment variable; it embeds the API key, so it never appears
    on a command line, in a log, in the summary or in an exception message: everything shows ``https://<host>/REDACTED``;
  * the host of the loaded URL must END WITH a Chainstack domain (``CHAINSTACK_HOST_SUFFIXES``), the transport is pinned
    to EXACTLY that host (https, no userinfo, port 443 only, no query / fragment, conservative path = the key), and an
    optional ``--fast-read-host`` must equal it exactly;
  * only read methods: calls still go through ``live_submitter.Reader`` (read-method allow-list) and the ONE
    ``BudgetedTransport`` (every fast call counts in the RPC budget); same session guard rails as the public path
    (``trust_env = False``, redirects never followed -- it uses ``HttpTransport``'s session factory);
  * a process-local rate limit (``--fast-read-max-rps``, default 8: the Chainstack account is shared with the shadow, ~25 RPS
    in total, the shadow limits itself to 22; a sliding 1 s window, a call over the rate sleeps for its slot) and HTTP
    429 back-off. A call that hits a 429 back-off raises ``FastRateLimited``: for the whole order up to the charge
    (evaluation, signing, the submitter's pre-charge reads) the runner skips the order (``skipped_fast_rate_limited``;
    nothing is charged yet) -- it NEVER falls back to the public RPC. Only while the receipt of an already SENT tx is
    awaited (and at startup) the limiter is patient instead: it waits out the back-off and retries;
  * this module has NOTHING to do with the send path: the broadcast endpoint stays the sequencer allow-list in
    ``live_submitter`` (untouched).

No keys, no signing, no broadcast method names in this module.
"""
from __future__ import annotations

import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import live_submitter as ls  # noqa: E402
from tools.live.live_submitter import TransportResult  # noqa: E402

FAST_CHANNEL = "fast"
REDACTED = "REDACTED"
DEFAULT_MAX_RPS = 8.0
# --live-fast-path: the limiter becomes a token bucket (capacity FAST_PATH_BURST, refilled at max_rps tokens / s, starts full): an order's
# ~4-6 reads go out back to back instead of queueing behind a sliding window, while the sustained rate is still max_rps.
FAST_PATH_BURST = 6
# The real RH Chainstack endpoint host ends with .core.chainstack.com (confirmed by the coordinator): the loaded URL's host
# must end with it AND have at least one more label in front. Nothing wider (no .chainstack.com, no .p2pify.com).
CHAINSTACK_HOST_SUFFIXES = (".core.chainstack.com",)
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 5.0
PATIENT_MAX_ATTEMPTS = 5

_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_PATH = re.compile(r"^(/[A-Za-z0-9._~-]{1,200}){0,4}/?$")


class FastEndpointError(Exception):
    """Bad fast-endpoint configuration. The message NEVER carries the URL (or any part of it)."""


class FastRateLimited(Exception):
    """The fast endpoint is rate limited (local limiter or HTTP 429 back-off). Deliberately NOT an RpcError: the
    runner's per-step RPC-error handlers must not mistake it for a failed read -- the order is skipped as a whole."""


def validate_env_name(name: Any) -> str:
    """The CLI value is an environment variable NAME. Anything that is not an identifier (a pasted URL, say) is refused
    WITHOUT being echoed: it may be the key-bearing URL."""
    if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
        raise FastEndpointError(
            "--fast-read-endpoint-env must be the NAME of an environment variable holding the URL "
            "(letters, digits, underscore) -- never the URL itself; the given value is not shown"
        )
    return name


def validate_pin_host(host: Any) -> str:
    """--fast-read-host: one exact lowercase DNS host (no scheme / port / path / wildcard), never a sequencer host."""
    if not isinstance(host, str) or not _HOST.fullmatch(host.strip().lower()):
        raise FastEndpointError("--fast-read-host must be one exact DNS host name (no scheme, port, path or wildcard)")
    h = host.strip().lower()
    if h in ls.LIVE_ALLOWED_SEQUENCER_HOSTS:
        raise FastEndpointError("--fast-read-host must not be the sequencer host (the send path is not a read endpoint)")
    return h


def redacted_display(host: str) -> str:
    return f"https://{host}/{REDACTED}"


def host_is_chainstack(host: str) -> bool:
    return any(host.endswith(sfx) and len(host) > len(sfx) for sfx in CHAINSTACK_HOST_SUFFIXES)


def validate_fast_endpoint(url: Any, pin_host: Optional[str] = None) -> Tuple[str, str, str]:
    """-> (normalised secret URL, host, redacted display). https only; the host must be a Chainstack domain (and equal
    `pin_host` when given); no userinfo / port other than 443 / query / fragment; conservative path. Raises
    FastEndpointError WITHOUT any part of the URL."""
    pin = validate_pin_host(pin_host) if pin_host is not None else None
    bad = FastEndpointError("fast read URL is invalid (details withheld: it carries the API key); expected https://<chainstack host>/<key>")
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?%@" for c in url):
        raise bad
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise bad from None
    if u.scheme != "https" or not _HOST.fullmatch(host):
        raise bad
    if not host_is_chainstack(host):
        raise FastEndpointError("fast read URL host is not a Chainstack domain (https only); the URL is not shown")
    if pin is not None and host != pin:
        raise FastEndpointError("fast read URL host does not equal --fast-read-host; the URL is not shown")
    if u.username is not None or u.password is not None or port not in (None, 443):
        raise bad
    if u.params or u.query or u.fragment or ".." in u.path or not _PATH.fullmatch(u.path or ""):
        raise bad
    return f"https://{host}{u.path}", host, redacted_display(host)


def load_fast_url(secrets_file: Optional[Path], env_name: Optional[str], env: Any) -> str:
    """The raw URL (secret: the caller validates it at once and keeps it nowhere else). `env_name` -> that environment
    variable of `env`; else `secrets_file` -> the shadow's own loader (tools.shadow.provider: it resolves the process
    environment first, then the dotenv file). Errors are static texts."""
    if env_name is not None:
        url = env.get(env_name)
        if not url:
            raise FastEndpointError(f"environment variable {env_name} is not set or empty")
        return str(url)
    from tools.shadow.provider import load_provider_config  # live -> shadow only (shadow never imports live)

    try:
        cfg = load_provider_config(Path(str(secrets_file)))
    except (RuntimeError, OSError, UnicodeError):
        raise FastEndpointError("the secrets file is unreadable or defines no RH_SHADOW_RPC_HTTP_URL") from None
    url = cfg.http_url
    del cfg
    return str(url)


class FastHttpTransport(ls.HttpTransport):
    """``live_submitter.HttpTransport`` (same session factory: trust_env False, JSON headers) for the fast endpoint.
    The secret URL lives only in ``_secret_url``; ``url`` / ``repr`` show host + REDACTED. Redirects are never followed;
    failures report the exception CLASS only (HTTP-library messages embed URLs). ``last_retry_after`` carries the
    Retry-After seconds of the last 429 (None when absent)."""

    def __init__(self, url: str, pin_host: Optional[str] = None, timeout: float = 5.0) -> None:  # noqa: super().__init__ refuses paths
        secret, host, display = validate_fast_endpoint(url, pin_host)
        self._secret_url = secret
        self.host = host
        self.url = display
        self.timeout = timeout
        self._session = None
        self.last_retry_after: Optional[float] = None

    def __repr__(self) -> str:
        return f"FastHttpTransport({self.url})"

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        if self._session is None:
            self._session = self._new_session()
        try:
            resp = self._session.post(self._secret_url, data=json.dumps(payload), timeout=self.timeout, allow_redirects=False)
            self.last_retry_after = None
            if resp.status_code == 429:
                try:
                    self.last_retry_after = float(resp.headers.get("Retry-After"))
                except (TypeError, ValueError, AttributeError):
                    self.last_retry_after = None
            try:
                body = resp.json()
            except ValueError:
                return TransportResult(resp.status_code, None, "invalid_json")
            return TransportResult(resp.status_code, body if isinstance(body, dict) else None, None)
        except Exception as ex:  # noqa: BLE001 -- class name only (messages may embed the URL)
            self._session = None
            return TransportResult(None, None, type(ex).__name__)


class RateLimitedTransport:
    """Sliding-window limiter (`max_rps` requests per 1 s: a call over the rate sleeps until a slot frees up -- at most 1 s)
    + HTTP 429 back-off in front of the fast transport.

    ``patient`` False (an order is being evaluated): a call that falls into a 429 back-off, or that gets a 429, raises
    FastRateLimited WITHOUT (further) touching the network. ``patient`` True (startup, the submit step, receipt polling):
    waits out the back-off and retries a 429 (up to PATIENT_MAX_ATTEMPTS)."""

    def __init__(self, inner: Any, max_rps: float, clock: Any, burst: Optional[int] = None) -> None:
        if not (isinstance(max_rps, (int, float)) and not isinstance(max_rps, bool) and 0 < max_rps <= 1000):
            raise ValueError("max_rps must be in (0, 1000]")
        if burst is not None and not (type(burst) is int and 1 <= burst <= 1000):
            raise ValueError("burst must be an int in [1, 1000] (or None: sliding window)")
        self.burst = burst  # None: sliding 1 s window (default behaviour); int: token bucket of that capacity
        self._tokens = float(burst) if burst is not None else 0.0
        self._tokens_at: Optional[float] = None
        self.inner = inner
        self.max_rps = float(max_rps)
        self.clock = clock
        self.patient = True
        self._window: Deque[float] = deque()
        self._backoff_until = 0.0
        self._streak = 0
        self.http_requests = 0
        self.http_429 = 0
        self.slot_waits = 0
        self.refused = 0

    @property
    def limit(self) -> int:
        return max(1, int(self.max_rps))

    def _refuse(self) -> None:
        self.refused += 1
        raise FastRateLimited("fast read endpoint is rate limited")

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        attempts = 0
        while True:
            now = self.clock.monotonic()
            if now < self._backoff_until:
                wait = self._backoff_until - now
                if not self.patient:
                    self._refuse()
                self.clock.sleep(wait)
                continue
            if self.burst is not None:
                if self._tokens_at is not None:
                    self._tokens = min(float(self.burst), self._tokens + (now - self._tokens_at) * self.max_rps)
                self._tokens_at = now
                if self._tokens < 1.0 - 1e-9:
                    wait = (1.0 - self._tokens) / self.max_rps
                    self.slot_waits += 1
                    self.clock.sleep(max(wait, 1e-6))
                    continue
                self._tokens -= 1.0
            else:
                while self._window and now - self._window[0] >= 1.0:
                    self._window.popleft()
                if len(self._window) >= self.limit:
                    wait = self._window[0] + 1.0 - now
                    self.slot_waits += 1
                    self.clock.sleep(max(wait, 0.0))
                    continue
                self._window.append(now)
            self.http_requests += 1
            attempts += 1
            res = self.inner.post(payload)
            if res.http_status == 429:
                self.http_429 += 1
                self._streak += 1
                retry_after = getattr(self.inner, "last_retry_after", None)
                backoff = min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** (self._streak - 1)))
                if isinstance(retry_after, (int, float)) and 0 < retry_after:
                    backoff = min(BACKOFF_CAP_S, max(backoff, float(retry_after)))
                self._backoff_until = self.clock.monotonic() + backoff
                if not self.patient or attempts >= PATIENT_MAX_ATTEMPTS:
                    self._refuse()
                continue
            self._streak = 0
            return res

    def close(self) -> None:
        close = getattr(self.inner, "close", None)
        if callable(close):
            close()
