from __future__ import annotations
import contextlib
import io
import ipaddress
import json
import os
import pathlib
import resource
import socket
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
CANDIDATE = ROOT / "candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z"
SRC = CANDIDATE / "src"
RAW_TESTS = ROOT / "raw-tests"
RAW_TESTS.mkdir(parents=True, exist_ok=True)
RUN = RAW_TESTS / "T556-run"
RUN.mkdir(parents=True, exist_ok=True)

for name in ("stdout.raw", "stderr.raw", "exit.json", "egress.json"):
    if (RUN / name).exists():
        raise FileExistsError(f"Raw test artifact already exists: {RUN / name}")

blocked = []
allowed_loopback = []

def check_address(address, kind):
    host = address[0] if isinstance(address, tuple) and address else None
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except Exception:
        is_loopback = host in ("localhost", "127.0.0.1", "::1")
    if is_loopback:
        allowed_loopback.append({"kind": kind, "host": str(host)})
        return
    blocked.append({"kind": kind, "host": str(host)})
    raise OSError("offline-egress-guard: non-loopback destination refused")

original_connect = socket.socket.connect
original_connect_ex = socket.socket.connect_ex
original_sendto = socket.socket.sendto
original_getaddrinfo = socket.getaddrinfo

def guarded_connect(sock, address):
    check_address(address, "connect")
    return original_connect(sock, address)

def guarded_connect_ex(sock, address):
    check_address(address, "connect_ex")
    return original_connect_ex(sock, address)

def guarded_sendto(sock, data, *args):
    address = args[-1] if len(args) >= 2 else args[0]
    check_address(address, "sendto")
    return original_sendto(sock, data, *args)

def guarded_getaddrinfo(host, *args, **kwargs):
    if host not in ("127.0.0.1", "::1", "localhost", b"127.0.0.1", b"::1", b"localhost"):
        blocked.append({"kind": "getaddrinfo", "host": str(host)})
        raise OSError("offline-egress-guard: DNS refused")
    return original_getaddrinfo(host, *args, **kwargs)

socket.socket.connect = guarded_connect
socket.socket.connect_ex = guarded_connect_ex
socket.socket.sendto = guarded_sendto
socket.getaddrinfo = guarded_getaddrinfo

try:
    os.nice(10)
except OSError:
    pass

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SRC / "tests"))
sys.path.insert(0, str(SRC))
os.chdir(SRC)

out = io.StringIO()
err = io.StringIO()

with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
    # Suite 1: All 70 candidate tests
    suite_candidate = unittest.defaultTestLoader.discover(str(SRC / "tests"), pattern="test*.py")

    # Suite 2: Independent counterexample suite for T556
    import test_t556_counterexamples
    suite_counterexamples = unittest.defaultTestLoader.loadTestsFromModule(test_t556_counterexamples)

    full_suite = unittest.TestSuite([suite_candidate, suite_counterexamples])
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(full_suite)

code = 0 if result.wasSuccessful() else 1

def exclusive_write(name, raw):
    fd = os.open(RUN / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())

exclusive_write("stdout.raw", out.getvalue().encode())
exclusive_write("stderr.raw", err.getvalue().encode())

peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
egress = {
    "external_attempts_blocked": len(blocked),
    "blocked": blocked,
    "loopback_connects": allowed_loopback,
    "network_mode": "loopback-only",
    "peak_rss_platform_units": peak_rss,
    "memory_budget_bytes": 4 * 1024**3,
    "nice_requested": 10
}
exclusive_write("egress.json", (json.dumps(egress, sort_keys=True) + "\n").encode())

exit_info = {
    "exit_code": code,
    "tests_run": result.testsRun,
    "failures": len(result.failures),
    "errors": len(result.errors),
    "candidate_tests_count": suite_candidate.countTestCases(),
    "counterexample_tests_count": suite_counterexamples.countTestCases(),
    "was_successful": result.wasSuccessful()
}
exclusive_write("exit.json", (json.dumps(exit_info, sort_keys=True) + "\n").encode())

print(json.dumps({
    "exit_code": code,
    "tests_run": result.testsRun,
    "candidate_tests_count": suite_candidate.countTestCases(),
    "counterexample_tests_count": suite_counterexamples.countTestCases(),
    "external_attempts_blocked": len(blocked),
    "loopback_connects": len(allowed_loopback),
    "run_dir": str(RUN)
}, sort_keys=True))

sys.exit(code)
