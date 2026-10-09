"""Fail-closed RH JSON-RPC pool for the user-only operator runtime."""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .intent import CHAIN_ID

READ_METHODS = frozenset({
    "eth_chainId", "eth_getBalance", "eth_getTransactionCount", "eth_getCode",
    "eth_call", "eth_gasPrice", "eth_estimateGas", "eth_getTransactionReceipt",
    "eth_getTransactionByHash", "eth_blockNumber", "eth_getBlockByNumber",
})
_TX_HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")
_REQUIRED = READ_METHODS | {"eth_sendRawTransaction"}


class OperatorRpcError(RuntimeError):
    pass


@dataclass(frozen=True)
class Endpoint:
    name: str
    provider: str
    url: str
    capabilities: frozenset[str]
    max_rps: float
    fallback: bool = False
    max_share: float = 0.0
    fallback_hard_cap: bool = False


class FileRateGate:
    """Cross-process per-endpoint no-burst limiter; state path is operator-owned."""
    def __init__(self, state_path: Path, max_rps: float,
                 clock: Callable[[], float] = time.time,
                 sleeper: Callable[[float], None] = time.sleep):
        if not 0 < max_rps <= 5:
            raise ValueError("endpoint max_rps must be in (0, 5]")
        self.path, self.interval, self.clock, self.sleeper = state_path, 1.0 / max_rps, clock, sleeper

    def wait(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="ascii") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.seek(0)
            raw = stream.read().strip()
            previous = float(raw) if raw else 0.0
            now = self.clock()
            delay = self.interval - (now - previous)
            if delay > 0:
                self.sleeper(delay)
                now = self.clock()
            stream.seek(0)
            stream.truncate()
            stream.write(str(now))
            stream.flush()
            os.fsync(stream.fileno())
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class UsageLedger:
    """Durable process-shared counters; the fallback share is an observed target unless configured as a circuit breaker."""
    def __init__(self, path: Path):
        self.path = path
        self.target_exceeded = False

    def claim(self, *, fallback: bool, max_share: float = 0.0,
              hard_cap: bool = False) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.seek(0)
            raw = stream.read().strip()
            try:
                counts = json.loads(raw) if raw else {"normal": 0, "fallback": 0}
                normal, fallback_count = int(counts["normal"]), int(counts["fallback"])
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                raise OperatorRpcError("RPC usage ledger is corrupt; fail closed")
            projected_share = ((fallback_count + 1) / (normal + fallback_count + 1)) if fallback else 0.0
            over_target = fallback and (normal + fallback_count == 0 or projected_share > max_share)
            if over_target and hard_cap:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                return False
            if over_target:
                self.target_exceeded = True
                counts["over_target_events"] = int(counts.get("over_target_events", 0)) + 1
            key = "fallback" if fallback else "normal"
            counts[key] += 1
            stream.seek(0)
            stream.truncate()
            stream.write(json.dumps(counts, sort_keys=True))
            stream.flush()
            os.fsync(stream.fileno())
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            return True

    def snapshot(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"normal": 0, "fallback": 0, "fallback_share": 0.0,
                    "target_exceeded": False}
        with self.path.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.seek(0)
            try:
                counts = json.loads(stream.read() or "{}")
                normal, fallback = int(counts.get("normal", 0)), int(counts.get("fallback", 0))
                exceeded = int(counts.get("over_target_events", 0)) > 0
            except (json.JSONDecodeError, TypeError, ValueError):
                raise OperatorRpcError("RPC usage ledger is corrupt; fail closed")
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        total = normal + fallback
        return {"normal": normal, "fallback": fallback,
                "fallback_share": fallback / total if total else 0.0,
                "target_exceeded": exceeded}


def load_verified_pool(path: Path, environ: dict[str, str] | None = None) -> tuple[list[Endpoint], Path]:
    """Load only explicit, verified endpoint metadata; never accepts inline URL/token values."""
    env = os.environ if environ is None else environ
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OperatorRpcError("verified RH RPC pool config is unavailable") from exc
    if (not isinstance(config, dict) or config.get("schema") != "rh-rpc-pool-v1"
            or config.get("verification_status") != "VERIFIED"
            or config.get("chain_id") != CHAIN_ID):
        raise OperatorRpcError("RH RPC pool must be independently verified for chain 4663")
    state_ref = config.get("limiter_state_path")
    if not isinstance(state_ref, str) or not state_ref or not Path(state_ref).is_absolute():
        raise OperatorRpcError("pool limiter_state_path must be an absolute operator-owned file reference")
    endpoints: list[Endpoint] = []
    rows = config.get("endpoints")
    if not isinstance(rows, list):
        raise OperatorRpcError("pool endpoints must be a list")
    endpoint_names: set[str] = set()
    endpoint_env_refs: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("enabled") is not True:
            continue
        provider = row.get("provider")
        if provider == "blockrazor":
            # Official RH endpoint/auth/rate profile is not verified; fail closed.
            continue
        if provider not in {"robinhood_public_rpc", "alchemy"}:
            continue
        env_ref = row.get("url_env")
        if not isinstance(env_ref, str) or not env_ref or "URL" not in env_ref.upper():
            raise OperatorRpcError("RPC URL must be referenced by environment variable name")
        name = row.get("name", provider)
        if not isinstance(name, str) or not name or name in endpoint_names or env_ref in endpoint_env_refs:
            raise OperatorRpcError("pool endpoint names and URL environment references must be unique")
        endpoint_names.add(name)
        endpoint_env_refs.add(env_ref)
        url = env.get(env_ref)
        if not url:
            continue
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise OperatorRpcError("configured operator endpoints must use HTTPS")
        capabilities = row.get("capabilities")
        if not isinstance(capabilities, list) or not set(capabilities) <= READ_METHODS | {"eth_sendRawTransaction"}:
            raise OperatorRpcError("endpoint capabilities contain unsupported methods")
        caps = frozenset(capabilities)
        if "eth_chainId" not in caps:
            continue
        max_rps = row.get("max_rps")
        if type(max_rps) not in (int, float) or not 0 < max_rps <= 5:
            raise OperatorRpcError("each endpoint must declare verified max_rps in (0, 5]")
        is_fallback = provider == "alchemy"
        if is_fallback:
            if row.get("rh_support_verified") is not True or type(row.get("max_share")) not in (int, float) or not 0 < row["max_share"] < 0.10:
                continue
            if "fallback_circuit_breaker" in row and type(row["fallback_circuit_breaker"]) is not bool:
                raise OperatorRpcError("fallback_circuit_breaker must be a JSON boolean")
        endpoints.append(Endpoint(str(row.get("name", provider)), provider, url,
                                  caps, float(max_rps), is_fallback,
                                  float(row.get("max_share", 0.0)) if is_fallback else 0.0,
                                  bool(row.get("fallback_circuit_breaker", False)) if is_fallback else False))
    if not endpoints:
        raise OperatorRpcError("no verified, configured RH RPC endpoint is available")
    return endpoints, Path(state_ref)


class PublicRpcAdapter:
    """Verified public/Alchemy pool; HTTP 429 rotates reads, send outcomes never retry."""
    provider = "robinhood_rpc_pool"

    def __init__(self, pool_path: Path, timeout_s: float = 10.0,
                 opener: Callable[..., Any] = urlopen,
                 gate_factory: Callable[[Endpoint, Path], Any] | None = None,
                 sleeper: Callable[[float], None] = time.sleep):
        self.endpoints, state_path = load_verified_pool(pool_path)
        self.timeout_s, self.opener, self.sleeper = timeout_s, opener, sleeper
        self.gate_factory = gate_factory or (lambda ep, base: FileRateGate(base.with_name(base.name + "." + ep.name), ep.max_rps))
        self.gates = {ep.name: self.gate_factory(ep, state_path) for ep in self.endpoints}
        self.usage = UsageLedger(state_path.with_name(state_path.name + ".usage.json"))
        self.request_id = 0
        self._disabled: set[str] = set()
        self._cooldown: dict[str, float] = {}

    def _available(self, method: str) -> list[Endpoint]:
        now = time.monotonic()
        result = [ep for ep in self.endpoints if ep.name not in self._disabled
                  and self._cooldown.get(ep.name, 0) <= now and method in ep.capabilities]
        normals = [ep for ep in result if not ep.fallback]
        fallbacks = [ep for ep in result if ep.fallback]
        if normals:
            return normals + fallbacks
        return fallbacks

    def _one(self, endpoint: Endpoint, method: str, params: list[Any]) -> Any:
        self.gates[endpoint.name].wait()
        self.request_id += 1
        request_id = self.request_id
        payload = json.dumps({"jsonrpc": "2.0", "id": request_id,
                              "method": method, "params": params}).encode()
        req = Request(endpoint.url, data=payload,
                      headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self.opener(req, timeout=self.timeout_s) as response:
                body = json.loads(response.read())
        except HTTPError as exc:
            if exc.code == 429:
                self._cooldown[endpoint.name] = time.monotonic() + 1.0
                raise
            raise OperatorRpcError(f"{endpoint.name} HTTP failure {exc.code}") from None
        except Exception as exc:
            raise OperatorRpcError(f"{endpoint.name} transport failure ({type(exc).__name__})") from None
        if not isinstance(body, dict) or body.get("id") != request_id:
            raise OperatorRpcError("RPC response id/schema mismatch")
        if body.get("error"):
            error = body["error"]
            code = error.get("code") if isinstance(error, dict) else None
            if code == -32601:
                self._disabled.add(endpoint.name)
                raise OperatorRpcError("provider rejected required JSON-RPC method; endpoint disabled")
            raise OperatorRpcError(f"{endpoint.name} RPC error code={code}")
        if "result" not in body:
            raise OperatorRpcError("RPC response missing result")
        return body["result"]

    def _request(self, method: str, params: list[Any], *, allow_rotate: bool) -> Any:
        if method not in _REQUIRED:
            raise OperatorRpcError("JSON-RPC method outside operator allowlist")
        if method == "eth_sendRawTransaction" and not allow_rotate:
            raise OperatorRpcError("send method is unavailable on this call path")
        candidates = self._available(method)
        if not candidates:
            raise OperatorRpcError(f"no enabled endpoint supports {method}")
        last_429 = False
        for endpoint in candidates:
            if not self.usage.claim(fallback=endpoint.fallback,
                                    max_share=float(endpoint.max_share),
                                    hard_cap=endpoint.fallback_hard_cap):
                continue
            try:
                return self._one(endpoint, method, params)
            except HTTPError as exc:
                if exc.code == 429 and allow_rotate:
                    last_429 = True
                    continue
                raise OperatorRpcError(f"{endpoint.name} returned HTTP {exc.code}; no retry") from None
            except OperatorRpcError as exc:
                if "provider rejected required" in str(exc) and allow_rotate:
                    continue
                raise
        if last_429:
            raise OperatorRpcError("all eligible endpoints returned HTTP 429; backoff before next read")
        raise OperatorRpcError("no endpoint available after configured fallback circuit breaker")

    def read(self, method: str, params: list[Any]) -> Any:
        if method not in READ_METHODS:
            raise OperatorRpcError("read method outside read-only allowlist")
        return self._request(method, params, allow_rotate=True)

    def submit_raw_transaction(self, raw_transaction: bytes, *, authorization: Any,
                               dispatch_permit: Any = None) -> str:
        from .operator import LiveAuthorization, _OPERATOR_DISPATCH_PERMIT
        if (not isinstance(authorization, LiveAuthorization)
                or not authorization.network_send_authorized
                or authorization.route != "official_rpc"
                or dispatch_permit is not _OPERATOR_DISPATCH_PERMIT):
            raise OperatorRpcError("only a validated, operator-dispatched official RPC send is allowed")
        if not isinstance(raw_transaction, bytes) or not raw_transaction:
            raise OperatorRpcError("signed transaction bytes are required")
        candidates = [ep for ep in self._available("eth_sendRawTransaction") if not ep.fallback]
        if not candidates:
            raise OperatorRpcError("no verified primary endpoint supports transaction send")
        # Never rotate/retry a send: a transport/429 response can leave outcome uncertain.
        endpoint = candidates[0]
        if not self.usage.claim(fallback=False):
            raise OperatorRpcError("RPC usage ledger rejected primary endpoint call")
        try:
            result = self._one(endpoint, "eth_sendRawTransaction", ["0x" + raw_transaction.hex()])
        except HTTPError as exc:
            raise OperatorRpcError(f"send endpoint returned HTTP {exc.code}; outcome is not retried") from None
        except OperatorRpcError:
            raise
        except Exception as exc:
            raise OperatorRpcError(f"send transport failed ({type(exc).__name__}); outcome is not retried") from None
        if not isinstance(result, str) or not _TX_HASH.fullmatch(result):
            raise OperatorRpcError("eth_sendRawTransaction response is not a tx hash")
        return result.lower()


class BlockRazorAdapter:
    """Disabled until RH endpoint, method, auth header and rate policy are official."""
    provider = "blockrazor"
    enabled = False
    verification_status = "UNKNOWN"
    reason = "RH-specific endpoint/method/auth/token placement/5 RPS are unverified"

    def submit_raw_transaction(self, *_args: Any, **_kwargs: Any) -> str:
        raise OperatorRpcError("BlockRazor route disabled: " + self.reason)
