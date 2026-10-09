"""Fail-closed RH JSON-RPC pool for the user-only operator runtime."""
from __future__ import annotations

import fcntl
import hashlib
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


class FileBackoffLedger:
    """Persistent exponential cooldown per endpoint; read requests may rotate elsewhere."""
    def __init__(self, path: Path, clock: Callable[[], float] = time.time,
                 base_s: float = 1.0, max_s: float = 60.0):
        self.path, self.clock = path, clock
        self.base_s, self.max_s = base_s, max_s

    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+", encoding="utf-8")
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        stream.seek(0)
        try:
            state = json.loads(stream.read() or "{}")
        except json.JSONDecodeError as exc:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()
            raise OperatorRpcError("RPC backoff ledger is corrupt; fail closed") from exc
        if not isinstance(state, dict):
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()
            raise OperatorRpcError("RPC backoff ledger schema is corrupt; fail closed")
        return stream, state

    def blocked(self, endpoint: str) -> bool:
        stream, state = self._locked()
        try:
            row = state.get(endpoint, {})
            return float(row.get("retry_at", 0)) > self.clock()
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()

    def record_429(self, endpoint: str) -> float:
        stream, state = self._locked()
        try:
            prior = state.get(endpoint, {})
            failures = int(prior.get("failures", 0)) + 1
            delay = min(self.base_s * (2 ** (failures - 1)), self.max_s)
            state[endpoint] = {"failures": failures, "retry_at": self.clock() + delay}
            stream.seek(0)
            stream.truncate()
            stream.write(json.dumps(state, sort_keys=True))
            stream.flush()
            os.fsync(stream.fileno())
            return delay
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()

    def record_success(self, endpoint: str) -> None:
        stream, state = self._locked()
        try:
            if endpoint in state:
                state[endpoint] = {"failures": 0, "retry_at": 0}
                stream.seek(0)
                stream.truncate()
                stream.write(json.dumps(state, sort_keys=True))
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()

    def snapshot(self, endpoint: str) -> dict[str, Any]:
        stream, state = self._locked()
        try:
            return dict(state.get(endpoint, {"failures": 0, "retry_at": 0}))
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()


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


def _valid_hash(value: Any) -> str | None:
    if not isinstance(value, str) or not _TX_HASH.fullmatch(value):
        return None
    return value.lower()


def load_verified_pool(path: Path, *, trusted_pool_sha256: str | None = None,
                       trusted_measurement_sha256: str | None = None,
                       expected_chain_id: int = CHAIN_ID,
                       expected_providers: frozenset[str] = frozenset({"robinhood_public_rpc", "alchemy"}),
                       environ: dict[str, str] | None = None) -> tuple[list[Endpoint], Path]:
    """Load a separately hash-pinned RH pool plus reviewed method/rate measurement evidence."""
    env = os.environ if environ is None else environ
    expected_pool_hash = _valid_hash(trusted_pool_sha256)
    expected_measurement_hash = _valid_hash(trusted_measurement_sha256)
    if expected_pool_hash is None or expected_measurement_hash is None:
        raise OperatorRpcError("pool and measurement hashes must come from trusted external runtime config")
    try:
        pool_raw = path.read_bytes()
        config = json.loads(pool_raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise OperatorRpcError("verified RH RPC pool config is unavailable") from exc
    if hashlib.sha256(pool_raw).hexdigest() != expected_pool_hash.removeprefix("0x"):
        raise OperatorRpcError("RPC pool file does not match externally pinned SHA-256")
    if (not isinstance(config, dict) or config.get("schema") != "rh-rpc-pool-v1"
            or config.get("verification_status") != "VERIFIED"
            or config.get("chain_id") != expected_chain_id
            or expected_chain_id != CHAIN_ID):
        raise OperatorRpcError("RH RPC pool must be externally approved for chain 4663")
    evidence_path = config.get("measurement_evidence_path")
    config_evidence_hash = _valid_hash(config.get("measurement_evidence_sha256"))
    if not isinstance(evidence_path, str) or not Path(evidence_path).is_absolute() or not config_evidence_hash:
        raise OperatorRpcError("pool measurement evidence path/hash is required")
    try:
        evidence_raw = Path(evidence_path).read_bytes()
        measurement = json.loads(evidence_raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise OperatorRpcError("RPC pool measurement evidence is unavailable") from exc
    observed_evidence_hash = hashlib.sha256(evidence_raw).hexdigest()
    if (observed_evidence_hash != expected_measurement_hash.removeprefix("0x")
            or observed_evidence_hash != config_evidence_hash.removeprefix("0x")):
        raise OperatorRpcError("RPC measurement evidence is not externally hash-bound")
    if (not isinstance(measurement, dict) or measurement.get("schema") != "rh-rpc-pool-measurements-v1"
            or measurement.get("chain_id") != expected_chain_id
            or not isinstance(measurement.get("endpoints"), list)):
        raise OperatorRpcError("RPC pool measurement evidence schema/chain mismatch")
    measured = {str(row.get("name")): row for row in measurement["endpoints"] if isinstance(row, dict)}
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
        if provider not in expected_providers:
            raise OperatorRpcError("pool provider is outside the externally approved provider set")
        env_ref = row.get("url_env")
        if not isinstance(env_ref, str) or not env_ref or "URL" not in env_ref.upper():
            raise OperatorRpcError("RPC URL must be referenced by environment variable name")
        name = row.get("name", provider)
        if not isinstance(name, str) or not name or name in endpoint_names or env_ref in endpoint_env_refs:
            raise OperatorRpcError("pool endpoint names and URL environment references must be unique")
        endpoint_names.add(name)
        endpoint_env_refs.add(env_ref)
        capabilities = row.get("capabilities")
        if not isinstance(capabilities, list) or not capabilities or not set(capabilities) <= READ_METHODS | {"eth_sendRawTransaction"}:
            raise OperatorRpcError("endpoint capabilities contain unsupported methods")
        evidence_row = measured.get(name)
        if (not isinstance(evidence_row, dict) or evidence_row.get("provider") != provider
                or evidence_row.get("chain_id") != expected_chain_id
                or not set(capabilities) <= set(evidence_row.get("methods_supported", []))):
            raise OperatorRpcError("configured RPC methods/provider are not bound to measurement evidence")
        max_rps = row.get("max_rps")
        measured_rps = evidence_row.get("safe_max_rps")
        if (type(max_rps) not in (int, float) or not 0 < max_rps <= 5
                or type(measured_rps) not in (int, float) or not max_rps <= measured_rps <= 5):
            raise OperatorRpcError("endpoint max_rps exceeds measured and R-004 limits")
        is_fallback = provider == "alchemy"
        if is_fallback:
            if (row.get("rh_support_verified") is not True or evidence_row.get("rh_support_verified") is not True
                    or type(row.get("max_share")) not in (int, float) or not 0 < row["max_share"] < 0.10):
                continue
            if "fallback_circuit_breaker" in row and type(row["fallback_circuit_breaker"]) is not bool:
                raise OperatorRpcError("fallback_circuit_breaker must be a JSON boolean")
        url = env.get(env_ref)
        if not url:
            continue
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise OperatorRpcError("configured operator endpoints must use HTTPS")
        endpoints.append(Endpoint(str(name), provider, url, frozenset(capabilities),
                                  float(max_rps), is_fallback,
                                  float(row.get("max_share", 0.0)) if is_fallback else 0.0,
                                  bool(row.get("fallback_circuit_breaker", False)) if is_fallback else False))
    if not endpoints:
        raise OperatorRpcError("no verified, configured RH RPC endpoint is available")
    return endpoints, Path(state_ref)


class PublicRpcAdapter:
    """Verified public/Alchemy pool; HTTP 429 rotates reads, send outcomes never retry."""
    provider = "robinhood_rpc_pool"

    def __init__(self, pool_path: Path, *, trusted_pool_sha256: str,
                 trusted_measurement_sha256: str, expected_chain_id: int = CHAIN_ID,
                 expected_providers: frozenset[str] = frozenset({"robinhood_public_rpc", "alchemy"}),
                 timeout_s: float = 10.0, opener: Callable[..., Any] = urlopen,
                 gate_factory: Callable[[Endpoint, Path], Any] | None = None,
                 sleeper: Callable[[float], None] = time.sleep,
                 wall_clock: Callable[[], float] = time.time):
        self.endpoints, state_path = load_verified_pool(
            pool_path, trusted_pool_sha256=trusted_pool_sha256,
            trusted_measurement_sha256=trusted_measurement_sha256,
            expected_chain_id=expected_chain_id, expected_providers=expected_providers)
        self.timeout_s, self.opener, self.sleeper = timeout_s, opener, sleeper
        self.wall_clock = wall_clock
        self.gate_factory = gate_factory or (lambda ep, base: FileRateGate(base.with_name(base.name + "." + ep.name), ep.max_rps))
        self.gates = {ep.name: self.gate_factory(ep, state_path) for ep in self.endpoints}
        self.usage = UsageLedger(state_path.with_name(state_path.name + ".usage.json"))
        self.backoff = FileBackoffLedger(state_path.with_name(state_path.name + ".backoff.json"), wall_clock)
        self.request_id = 0
        self._disabled: set[str] = set()

    def _available(self, method: str) -> list[Endpoint]:
        result = [ep for ep in self.endpoints if ep.name not in self._disabled
                  and not self.backoff.blocked(ep.name) and method in ep.capabilities]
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
                self.backoff.record_429(endpoint.name)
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
        self.backoff.record_success(endpoint.name)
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


class OperatorRouteRpc:
    """Keep all preflight/reconciliation reads on the pinned public pool; route only sends."""
    def __init__(self, read_rpc: Any, send_rpc: Any):
        self.read_rpc, self.send_rpc = read_rpc, send_rpc

    def read(self, method: str, params: list[Any]) -> Any:
        return self.read_rpc.read(method, params)

    def submit_raw_transaction(self, raw_transaction: bytes, *, authorization: Any,
                               dispatch_permit: Any = None) -> str:
        return self.send_rpc.submit_raw_transaction(raw_transaction,
            authorization=authorization, dispatch_permit=dispatch_permit)


class BlockRazorAdapter:
    """Ohio RH send adapter; opt-in only, with a shared-credential 1 tx / 5 s gate.

    The caller must provide a separately approved runtime token *reference*. The
    token is read only when an explicitly enabled user runtime sends; it is never
    included in errors or request diagnostics. No retry/region rotation is done.
    """
    provider = "blockrazor"
    endpoint = "https://us.robinhood.blockrazor.io"
    verification_status = "OFFICIAL_PROTOCOL_DOCUMENTED_RUNTIME_UNVERIFIED"
    reason = "requires user runtime token reference and external route approval"
    _RATE_KEY = "blockrazor-rh-credential-global"

    def __init__(self, *, enabled: bool = False, token_env: str | None = None,
                 state_path: Path | None = None, opener: Callable[..., Any] = urlopen,
                 timeout_s: float = 10.0, wall_clock: Callable[[], float] = time.time,
                 gate_factory: Callable[[Path, float], Any] | None = None):
        self.enabled = bool(enabled)
        self.token_env = token_env
        self.opener, self.timeout_s = opener, timeout_s
        self.state_path = state_path
        self.wall_clock = wall_clock
        if self.enabled and (not token_env or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", token_env)):
            raise OperatorRpcError("enabled BlockRazor requires a user-owned token environment-variable name")
        if self.enabled and state_path is None:
            raise OperatorRpcError("enabled BlockRazor requires persistent shared rate/backoff state")
        if self.enabled and not os.environ.get(str(token_env)):
            raise OperatorRpcError("BlockRazor user token environment reference is not configured")
        self.gate = None
        self.backoff = None
        if state_path is not None:
            factory = gate_factory or (lambda path, rps: FileRateGate(path, rps))
            self.gate = factory(state_path.with_name(state_path.name + ".blockrazor-global.rate"), 0.2)
            self.backoff = FileBackoffLedger(state_path.with_name(state_path.name + ".blockrazor-global.backoff.json"), wall_clock)

    def health_check(self) -> bool:
        """Perform the documented authenticated POST /health only when explicitly enabled."""
        if not self.enabled:
            raise OperatorRpcError("BlockRazor route disabled: " + self.reason)
        token = os.environ.get(str(self.token_env), "")
        if not token:
            raise OperatorRpcError("BlockRazor user token reference is unavailable")
        request = Request(self.endpoint + "/health", data=b"", method="POST",
                          headers={"Content-Type":"application/json",
                                   "Authorization":"Bearer " + token})
        try:
            with self.opener(request, timeout=self.timeout_s) as response:
                response.read()
                return 200 <= getattr(response, "status", 200) < 300
        except Exception as exc:
            raise OperatorRpcError(f"BlockRazor health check failed ({type(exc).__name__})") from None

    def submit_raw_transaction(self, raw_transaction: bytes, *, authorization: Any,
                               dispatch_permit: Any = None) -> str:
        from .operator import LiveAuthorization, _OPERATOR_DISPATCH_PERMIT
        if not self.enabled:
            raise OperatorRpcError("BlockRazor route disabled: " + self.reason)
        if (not isinstance(authorization, LiveAuthorization)
                or not authorization.network_send_authorized
                or authorization.route != "blockrazor"
                or dispatch_permit is not _OPERATOR_DISPATCH_PERMIT):
            raise OperatorRpcError("only a validated, operator-dispatched BlockRazor send is allowed")
        if not isinstance(raw_transaction, bytes) or not raw_transaction:
            raise OperatorRpcError("signed transaction bytes are required")
        token = os.environ.get(str(self.token_env), "")
        if not token:
            raise OperatorRpcError("BlockRazor user token reference is unavailable")
        if self.backoff is None or self.gate is None:
            raise OperatorRpcError("BlockRazor persistent rate state is unavailable")
        if self.backoff.blocked(self._RATE_KEY):
            raise OperatorRpcError("BlockRazor global credential cooldown active; no send attempted")
        self.gate.wait()
        payload = json.dumps({"jsonrpc":"2.0", "id":1, "method":"eth_sendRawTransaction",
                              "params":["0x" + raw_transaction.hex()]}).encode()
        request = Request(self.endpoint, data=payload, method="POST", headers={
            "Content-Type":"application/json", "Authorization":"Bearer " + token})
        try:
            with self.opener(request, timeout=self.timeout_s) as response:
                body = json.loads(response.read())
        except HTTPError as exc:
            if exc.code == 429:
                delay = self.backoff.record_429(self._RATE_KEY)
                raise OperatorRpcError(f"BlockRazor HTTP 429; global credential backoff {delay:g}s; outcome not retried") from None
            raise OperatorRpcError(f"BlockRazor HTTP failure {exc.code}; outcome not retried") from None
        except Exception as exc:
            raise OperatorRpcError(f"BlockRazor transport failure ({type(exc).__name__}); outcome not retried") from None
        if not isinstance(body, dict) or body.get("id") != 1:
            raise OperatorRpcError("BlockRazor response id/schema mismatch; outcome not retried")
        if body.get("error"):
            error = body["error"]
            code = error.get("code") if isinstance(error, dict) else None
            raise OperatorRpcError(f"BlockRazor JSON-RPC error code={code}; outcome not retried")
        result = body.get("result")
        if not isinstance(result, str) or not _TX_HASH.fullmatch(result):
            raise OperatorRpcError("BlockRazor response is not a tx hash; outcome not retried")
        self.backoff.record_success(self._RATE_KEY)
        return result.lower()
