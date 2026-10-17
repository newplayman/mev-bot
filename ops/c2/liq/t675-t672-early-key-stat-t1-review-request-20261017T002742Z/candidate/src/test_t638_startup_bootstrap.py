"""T638 offline harness. All generated files retained under this new ROOT.

No production key/sign/send. The 20-submit tests use invalid 0x7f-prefixed stub
bytes and a loopback chain; the test clock there is explicitly process-local.
All subject main/cursor/bootstrap/Coordinator/ledger bodies execute unchanged.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import mock

import pytest

SRC = Path(__file__).resolve().parent
CANDIDATE = SRC.parent
ROOT = CANDIDATE.parent
TMP = ROOT.parent / "tmp"
TMP.mkdir(exist_ok=True)
os.environ["TMPDIR"] = str(TMP)
sys.path.insert(0, str(SRC / "tests"))
sys.path.insert(0, str(SRC / "base"))
import arb_runtime_adapter as rt
import r7_batch as batch
import r7_extension_bootstrap_once as boot
import test_t579_complete_cli as cli
import test_t518_native_loader_authority as nf
import test_t545_two_attempt_serial_sender as serial

cli.ART.mkdir(parents=True, exist_ok=True)
NETWORK = {"external_denied": 0, "loopback_connects": 0}


@contextlib.contextmanager
def offline_guard():
    connect = socket.socket.connect
    getaddrinfo = socket.getaddrinfo
    def guarded(self, address):
        if self.family != socket.AF_UNIX:
            if address[0] != "127.0.0.1":
                NETWORK["external_denied"] += 1
                raise AssertionError("T638_EXTERNAL_SOCKET_DENIED")
            NETWORK["loopback_connects"] += 1
        return connect(self, address)
    def resolve(host, *a, **kw):
        if host != "127.0.0.1":
            NETWORK["external_denied"] += 1
            raise AssertionError("T638_EXTERNAL_DNS_DENIED")
        return getaddrinfo(host, *a, **kw)
    with mock.patch.object(socket.socket, "connect", guarded), mock.patch.object(socket, "getaddrinfo", resolve):
        yield


@pytest.fixture(autouse=True)
def guarded_test(request):
    calls={"real_key_factory":0,"real_sign":0,"real_submit":0}
    def deny_key(*a,**kw):
        calls["real_key_factory"]+=1
        raise AssertionError("T638_REAL_SIGNER_FORBIDDEN")
    def deny_submit(*a,**kw):
        calls["real_submit"]+=1
        raise AssertionError("T638_REAL_SUBMIT_FORBIDDEN")
    if request.node.originalname and request.node.originalname.startswith(("test_t650_", "test_t651_")):
        with offline_guard():
            yield
    else:
        with offline_guard(),mock.patch.object(rt,"R2FileSigner",deny_key),mock.patch.object(rt,"official_submit_post",deny_submit):
            yield
    write(fresh("network-counters-")/"COUNTERS.json",dict(calls,**NETWORK))
    assert calls=={"real_key_factory":0,"real_sign":0,"real_submit":0}


@pytest.fixture
def env():
    with nf.offline_mapping(), mock.patch.object(rt, "_single_http_post", rt.loopback_post):
        e = cli.Environment()
        try:
            yield e
        finally:
            e.close()


def fresh(prefix="fixture-"):
    return Path(tempfile.mkdtemp(prefix=prefix, dir=TMP))


def write(path, value):
    return cli.write(path, value)


def policy_for(path, **limits):
    return dict(schema=batch.CURSOR_SCHEMA, journal_path=str(path),
                producer_journal_path=str(path.parent / "nodestate" / "nodestate-would-send-journal.jsonl"),
                producer_run_path=str(path.parent), producer_clock_basis=batch.TEST_CLOCK_BASIS,
                **(dict(batch.CURSOR_LIMITS, readonly_idle_ns=1_500_000_000) | limits))


def simple_record(stamp=None, boot_id="T566-TEST-BOOT"):
    return {"outcome": "NODESTATE_WOULD_SEND", "would_send": {
        "calldata_constructed_mono_ns": stamp or time.clock_gettime_ns(time.CLOCK_MONOTONIC),
        "producer_boot_id": boot_id, "clock_basis": batch.TEST_CLOCK_BASIS}}


def rows(path):
    return [json.loads(s) for s in path.read_bytes().splitlines() if s]


def cursor_context(raw, **limits):
    folder = fresh("cursor-")
    path = folder / "nodestate-events.jsonl"
    (folder/"nodestate").mkdir()
    write(folder/"nodestate/nodestate-would-send-journal.jsonl",b"")
    write(path, raw)
    output = (folder / "audit.jsonl").open("xb")
    policy = policy_for(path, **limits)
    cursor = batch.StartupCursor(path, policy, rt.sha256(rt.canonical_json(policy)), output, test_fixture=True)
    return folder, path, output, cursor


def run_main(e, *, records=None, prefix=None, change=None, mode="readonly", fixture_io=None, finite_clock=False, delay=0, fresh_after_wait=False, wait_ns=1_500_000_000, heartbeats=False, before_main=None, producer_prefix=b"", prefix_source=None):
    run = Path(tempfile.mkdtemp(prefix="t638-main-", dir=e.folder))
    path = run / "nodestate-events.jsonl"
    (run/"nodestate").mkdir()
    producer_path=run/"nodestate/nodestate-would-send-journal.jsonl"
    prefix = prefix if prefix is not None else [simple_record(time.clock_gettime_ns(time.CLOCK_MONOTONIC)-1_000_000_000)]
    if prefix_source is not None:
        with Path(prefix_source).open("rb") as source,path.open("xb") as destination:
            __import__("shutil").copyfileobj(source,destination,65_536)
    else:
        write(path, prefix if isinstance(prefix,bytes) else b"".join(rt.canonical_json(r)+b"\n" for r in prefix))
    events = records if records is not None else [e.record()]
    producer = []
    for r in events:
        w = r["would_send"]
        producer.append({"event_id": str(r["block"])+":nodestate", "calldata_sha256": w["calldata_sha256"],
                         "sequence": w["sequence"], "signed_tx_sha256": w["signed_tx_sha256"]})
    write(producer_path, producer_prefix + (b"" if fresh_after_wait else b"".join(rt.canonical_json(r)+b"\n" for r in producer)))
    write(run/"nodestate-would-send-journal.jsonl",b"")  # Empty top-level FULLEXEC decoy.
    # A static policy, shared byte-for-byte by readonly/live candidates.
    policy=policy_for(path,readonly_idle_ns=wait_ns)
    pref=write(run / "policy.json", policy)
    frozen={"schema":"t638-reviewed-startup-cursor/v1", "generator_sha256":rt.sha256((SRC/"r7_batch.py").read_bytes()),
            "policy_path":pref["path"],"policy_sha256":pref["sha256"],"policy":policy}
    review=copy.deepcopy(e.bundle.documents["independent_review"])
    review["reviewed_startup_cursor"]=frozen
    source={"schema":"t434-source-artifact/v1","type":"independent_review",
            "candidate_sha256":e.bundle.candidate_sha256,"source_id":"SYNTHETIC-T638-CURSOR-REVIEW",
            "fields":dict({key:review[key] for key in rt.SOURCE_FIELD_REQUIREMENTS["independent_review"]},
                          reviewed_startup_cursor=frozen)}
    review["source_files"]=[write(run/"SYNTHETIC-cursor-review-source.json",source)]
    manifest=json.loads(e.bundle.manifest_path.read_bytes())
    manifest["evidence"]["independent_review"]=write(run/"SYNTHETIC-cursor-review.json",review)
    mref=write(run/"cursor-evidence-manifest.json",manifest)
    extension = e.config.readonly_extension_ledger_path if mode == "readonly" else e.config.extension_ledger_path
    lock = e.config.readonly_wallet_lock_path if mode == "readonly" else e.config.wallet_lock_path
    argv = ["arb_candidate.py", "--mode", mode, "--config", str(e.config.path),
            "--evidence-manifest", str(mref["path"]), "--journal", str(path),
            "--inputs", str(e.inputref["path"]), "--producer-journal", str(producer_path),
            "--output", str(run/"out.jsonl"), "--extension-ledger", str(extension),
            "--wallet-lock", str(lock), "--final-level1-record", str(e.config.final_level1_record_path),
            "--cursor-policy", str(run/"policy.json"), "--test-only-fixture"]
    write(run/"argv.json", argv)
    errors = []
    producer_done=threading.Event()
    if before_main:before_main(run,path,producer_path)
    def produce():
        try:
            deadline = time.monotonic()+5
            while time.monotonic() < deadline:
                out = run/"out.jsonl"
                if out.exists() and b'"audit":"CURSOR_READY"' in out.read_bytes():
                    break
                time.sleep(.001)
            else:
                # Negative startup cases have no readiness event and no producer activity.
                return
            if delay:time.sleep(delay)
            if fresh_after_wait:
                events[:]=[e.record()]
                w=events[0]["would_send"]
                with producer_path.open("ab") as f:
                    f.write(rt.canonical_json({"event_id":str(events[0]["block"])+":nodestate",
                        "calldata_sha256":w["calldata_sha256"],"sequence":w["sequence"],
                        "signed_tx_sha256":w["signed_tx_sha256"]})+b"\n");f.flush();os.fsync(f.fileno())
            if change:
                change(events)
            for r in events:
                if fixture_io is not None:
                    # Only produce next after real loopback closeout of the prior attempt.
                    index = events.index(r)
                    deadline = time.monotonic()+5
                    while len(e.chain.submissions) < index:
                        if time.monotonic()>deadline: raise AssertionError("prior synthetic submit did not finish")
                        time.sleep(.001)
                with path.open("ab") as f:
                    f.write(rt.canonical_json(r)+b"\n"); f.flush(); os.fsync(f.fileno())
            if heartbeats:
                while not producer_done.wait(.005):
                    with path.open("ab") as f:f.write(b'{"event":{"outcome":"HEARTBEAT"}}\n')
        except BaseException as exc:
            errors.append(repr(exc))
    t = threading.Thread(target=produce, daemon=True)
    stdout, stderr = io.StringIO(), io.StringIO()
    t.start()
    with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        rc = batch.main(fixture_io=fixture_io)
    producer_done.set()
    t.join(6)
    write(run/"stdout.raw", stdout.getvalue().encode()); write(run/"stderr.raw", stderr.getvalue().encode())
    write(run/"rc.txt", (str(rc)+"\n").encode()); write(run/"producer-errors.json", errors)
    assert not t.is_alive() and not errors
    return rc, run, rows(run/"out.jsonl") if (run/"out.jsonl").exists() else [], stdout.getvalue()


def genesis_fixture(e, *, config=None):
    config = config or e.config
    native, attempts = boot.native_source(config)
    binding = boot.bindings(config, native, attempts)
    folder = Path(tempfile.mkdtemp(prefix="genesis-record-", dir=e.folder))
    refs = {}
    for name in boot.EVIDENCE:
        doc = copy.deepcopy(e.bundle.documents[name])
        if name == "host_config_approval":
            doc.update(config_sha256=config.config_sha256,
                       extension_ledger_path_sha256=rt.sha256(str(config.extension_ledger_path).encode()))
        if name == "independent_review":
            specialist = {"schema": "t434-source-artifact/v1", "type": name,
                "candidate_sha256": binding["candidate_sha256"], "source_id": "SYNTHETIC-T638-SPECIALIST",
                "fields": {"reviewer_id": doc["reviewer_id"], "author_id": doc["author_id"],
                           "reviewed_candidate_sha256": binding["candidate_sha256"],
                           "genesis_only_bindings": binding, "genesis_only_permissions": boot.PERMISSIONS,
                           "genesis_only_decision": "MOCK_ACCEPT_GENESIS_ONLY"}}
            sref = write(folder/"SYNTHETIC-specialist.json", specialist)
            doc["source_files"] = [sref]
        refs[name] = write(folder/(name+".json"), doc)
    record = {"schema": boot.SCHEMA, "scope": boot.SCOPE, "decision": "MOCK_ACCEPT_GENESIS_ONLY",
              "permissions": boot.PERMISSIONS, "bindings": binding, "origin": "synthetic-test-fixture",
              "test_only_fixture": True, "author_id": "SYNTHETIC-AUTHOR", "reviewer_id": "SYNTHETIC-REVIEWER",
              "evidence": refs, "specialist_source": sref, "art_source": None,
              "t2_self_check_opinion": {"path":str(ROOT/"data/T2-SELF-CHECK-OPINION.txt"),"sha256":boot.T2_OPINION_SHA}}
    path = folder/"SYNTHETIC-genesis-record.json"
    write(path, record)
    return path, record


def bootstrap_target(e):
    # Existing fixture directory and approved existing lock; new extension path only.
    parent=e.folder/"approved-extension-parent"
    parent.mkdir()
    config = dict(e.cfgdoc, extension_ledger_path=str(parent/"once-extension.jsonl"))
    path = e.folder/"once-config.json"
    write(path, config)
    parsed = rt.load_config(path)
    record_path, record = genesis_fixture(e, config=parsed)
    return parsed, record_path, record


def test_real_main_old_prefix_then_fresh_nodestate(env):
    original = env.config.native_ledger_path.read_bytes()
    rc, run, audit, stdout = run_main(env)
    assert rc == 0, stdout
    excluded = [r for r in audit if r.get("audit") == "PRE_ADMISSION_UNATTEMPTED"]
    ready = next(r for r in audit if r.get("audit") == "CURSOR_READY")
    result = next(r for r in audit if r.get("stage") == "pre_sign_readonly")
    assert ready["excluded_would_send"] == len(excluded) == 1
    assert ready["submit_started_delta"] == 0
    assert result["timing_mono_ns"]["constructed"] < result["timing_mono_ns"]["received"]
    assert result["producer_to_final_gate_ns"] <= 300_000_000
    assert result["extension_provenance"]=="RO_SYNTHETIC_GENESIS"
    assert result["production_extension_copy"]=="NOT_AVAILABLE"
    assert env.config.native_ledger_path.read_bytes() == original
    assert not env.chain.submissions and not env.config.signer_path.exists()
    with nf.offline_mapping():
        coordinator = rt.ArbCoordinator(env.config, rt.JsonRpcReadOnlyAdapter(env.config.rpc_url), env.bundle)
        assert coordinator._ledger_state()[1]["submit_started_counts"]["arb"] == 0
    write(run/"claims.json", {"production_copy": "NOT_AVAILABLE", "readonly_genesis": "RO_SYNTHETIC_GENESIS",
                              "real_key_reads": 0, "real_sign_calls": 0, "real_submit_calls": 0})


@pytest.mark.parametrize("kind", ["boot", "future", "old", "bad_json"])
def test_main_new_record_clock_rejection_no_recursor(env, kind):
    def change(events):
        w=events[0]["would_send"]
        if kind=="boot": w["producer_boot_id"]="other-boot"
        if kind=="future": w["calldata_constructed_mono_ns"]=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+10**9
        if kind=="old": w["calldata_constructed_mono_ns"]=time.clock_gettime_ns(time.CLOCK_MONOTONIC)-301_000_000
        if kind=="bad_json": events[0].clear(); events[0]["event"]="invalid"
    rc, run, audit, stdout=run_main(env,change=change)
    assert rc==2 and "BLOCKED" in stdout
    assert len([r for r in audit if r.get("audit")=="CURSOR_READY"])==1
    assert not env.chain.submissions and not env.config.signer_path.exists()


def test_actual_main_preparation_latency_still_counts_300ms(env):
    env.chain.estimate_delay=.31
    rc, _, audit, stdout=run_main(env)
    assert rc==2 and "STALE" in stdout
    assert not env.chain.submissions
    assert len([r for r in audit if r.get("audit")=="CURSOR_READY"])==1


def test_concurrent_append_snapshot_and_half_lf_preserved():
    first=rt.canonical_json({"event":{"outcome":"heartbeat"}})+b"\n"
    half=b'{"event":{"outcome":"heart'
    folder,path,out,cursor=cursor_context(first+half)
    began,done=threading.Event(),threading.Event()
    def append():
        assert began.wait(2)
        with path.open("ab") as f: f.write(b'beat"}}\n'); f.flush(); os.fsync(f.fileno())
        done.set()
    t=threading.Thread(target=append); t.start()
    read=os.read
    def read_after_append(fd,n):
        if fd==cursor.fd and not began.is_set():
            began.set(); assert done.wait(2)
        return read(fd,n)
    with out, mock.patch.object(os,"read",read_after_append):
        with cursor:
            fd=cursor.fd
            result=[next(cursor.records(follow=False))]
            assert cursor.fd==fd
    t.join(2)
    assert result==[(b'{"event":{"outcome":"heartbeat"}}\n', len(first)+len(b'{"event":{"outcome":"heartbeat"}}\n'))]
    ready=next(r for r in rows(folder/"audit.jsonl") if r.get("audit")=="CURSOR_READY")
    assert ready["offset"]==len(first) and ready["prefix_sha256"]==rt.sha256(first)
    assert ready["preserved_tail_bytes"]==len(half)


@pytest.mark.parametrize("kind", ["bytes","lines","time","bad","inode","truncate","symlink","half","clock"])
def test_cursor_fail_closed(kind):
    raw=b'{}\n{}\n'
    kw={"max_prefix_bytes":1} if kind=="bytes" else {"max_prefix_lines":1} if kind=="lines" else {"max_scan_ns":1} if kind=="time" else {}
    if kind=="bad": raw=b'{broken}\n'
    if kind=="half": raw=b'{"unfinished":'
    folder,path,out,cursor=cursor_context(raw,**kw)
    with out, pytest.raises((batch.BatchFailure,OSError)):
        if kind=="symlink":
            path.rename(folder/"original-retained"); path.symlink_to(folder/"original-retained")
        with cursor:
            if kind=="inode":
                path.rename(folder/"original-retained"); write(path,b'{}\n')
            if kind=="truncate":
                with path.open("r+b") as f: f.truncate(0)
            if kind=="clock": cursor.last_clock=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+10**10
            list(cursor.records(follow=False))


def test_cursor_idle_stop_without_new_candidate():
    folder,path,out,cursor=cursor_context(b'{}\n')
    sentinel=folder/"STOP"
    cursor.stop_sentinels=(sentinel,)
    with out,cursor:
        write(sentinel,b'STOP\n')
        with pytest.raises(rt.GateFailure):next(cursor.records(follow=True))


@pytest.mark.parametrize("field,value", [("max_scan_ns",0),("max_prefix_bytes",2**40),("max_prefix_lines",True),
                                         ("producer_clock_basis","LAB"),("schema","unknown")])
def test_policy_no_missing_or_relaxation_defaults(field,value):
    folder=fresh(); path=folder/"nodestate-events.jsonl"; policy=policy_for(path); policy[field]=value
    ref=write(folder/"policy.json",policy)
    with pytest.raises((batch.BatchFailure,rt.GateFailure)):
        batch.load_cursor_policy(ref["path"],journal=path,producer_journal=folder/"nodestate/nodestate-would-send-journal.jsonl",test_fixture=True)
    with pytest.raises(rt.GateFailure):
        batch.load_cursor_policy(folder/"MISSING",journal=path,producer_journal=folder/"nodestate/nodestate-would-send-journal.jsonl",test_fixture=True)


def test_bootstrap_once_no_funds_review_no_key_no_native_write(env):
    config,record,_=bootstrap_target(env)
    original=config.native_ledger_path.read_bytes()
    assert not config.final_level1_record_path.exists()
    result=boot.bootstrap_once(config.path,record,fixture=True,audit_dir=record.parent)
    assert result["status"]=="RO_SYNTHETIC_GENESIS" and result["production_copy"]=="NOT_AVAILABLE"
    assert result["key_reads"]==result["sign_calls"]==result["submit_calls"]==0
    assert config.native_ledger_path.read_bytes()==original and not config.signer_path.exists()
    event=rows(config.extension_ledger_path)
    assert len(event)==1 and event[0]["event"]=="import" and event[0]["next_nonce"]==320
    assert event[0]["source_ledger_sha256"]==boot.NATIVE_SHA
    with pytest.raises(rt.GateFailure):
        rt.verify_final_level1_binding(record,expected_candidate_sha256=rt.candidate_digest())
    with pytest.raises(rt.GateFailure): boot.bootstrap_once(config.path,record,fixture=True)


@pytest.mark.parametrize("kind", ["missing_native","existing","symlink","nonce","pending","chain","history","stop","drift","source","fixture_mix","permission","forged","unknown_history","missing_lock","symlink_lock","missing_parent","runtime","owner"])
def test_bootstrap_rejections_preserve_native(env,kind):
    config,record_path,record=bootstrap_target(env)
    original=config.native_ledger_path.read_bytes()
    if kind=="existing": write(config.extension_ledger_path,b'EXISTING-DO-NOT-OVERWRITE\n')
    if kind=="symlink": config.extension_ledger_path.symlink_to(config.native_ledger_path)
    if kind=="nonce": env.chain.nonce=321
    if kind=="stop": write(config.stop_sentinels[0],b'STOP\n')
    if kind in ("missing_lock","symlink_lock"):
        retained=config.wallet_lock_path.with_name("original-lock-retained")
        config.wallet_lock_path.rename(retained)
        if kind=="symlink_lock":config.wallet_lock_path.symlink_to(retained)
    if kind=="missing_parent":
        config.extension_ledger_path.parent.rename(env.folder/"approved-parent-retained")
    if kind in ("missing_native","history","unknown_history"):
        doc=dict(env.cfgdoc,extension_ledger_path=str(config.extension_ledger_path))
        if kind=="missing_native":doc["native_ledger_path"]=str(env.folder/"ABSENT-NATIVE")
        else:
            events=[]
            if kind=="unknown_history":
                previous=None
                for i,body in enumerate([{"event":"attempt","attempt_id":"unknown-fixture","kind":"arb","nonce":320,"max_cost_wei":1},
                                         {"event":"unknown","attempt_id":"unknown-fixture"}]):
                    body.update(schema=rt.ac.JOURNAL_SCHEMA,seq=i,previous_event_sha256=previous)
                    body["event_sha256"]=rt.sha256(rt.canonical_json(body));previous=body["event_sha256"];events.append(body)
            p=env.folder/"incomplete-history.json"
            write(p,{"schema":rt.ATTEMPT_IMPORT_SCHEMA,"history_complete":kind=="unknown_history","events":events})
            doc["attempt_history_path"]=str(p)
        p=env.folder/"negative-config.json";write(p,doc); config=rt.load_config(p)
    if kind in ("fixture_mix","permission","forged"):
        if kind=="fixture_mix":record["test_only_fixture"]=False
        if kind=="permission":record["permissions"]=[*record["permissions"], "SEND"]
        if kind=="forged":record["specialist_source"]=record["t2_self_check_opinion"]
        record_path=env.folder/"rejected-record.json";write(record_path,record)
    real_handle=env.chain.handle
    def handle(request):
        if kind=="pending" and request["method"]=="eth_getTransactionCount" and request["params"][1]=="pending":return hex(321)
        if kind=="chain" and request["method"]=="eth_chainId":return "0x1"
        if kind=="runtime" and request["method"]=="eth_getCode":return "0x6000"
        if kind=="owner" and request["method"]=="eth_call":return "0x"+"0"*64
        if kind=="drift" and request["method"]=="eth_getTransactionCount" and request["params"][1]=="pending":
            with config.path.open("ab") as f:f.write(b' ')
        return real_handle(request)
    env.chain.handle=handle
    if kind=="source":
        src=Path(record["specialist_source"]["path"])
        with src.open("ab") as f:f.write(b' ')
    with pytest.raises((rt.GateFailure,OSError)):boot.bootstrap_once(config.path,record_path,fixture=True)
    assert (env.folder/"native-original-copy.jsonl").read_bytes()==original
    assert not env.chain.submissions and not config.signer_path.exists()



def test_bootstrap_post_create_drift_is_blocked_artifact_retained(env):
    config,record,_=bootstrap_target(env)
    real_open=os.open
    def drift_on_create(path,flags,*a,**kw):
        if Path(path)==config.extension_ledger_path and flags & os.O_EXCL:
            with config.attempt_history_path.open("ab") as f:f.write(b" ")
        return real_open(path,flags,*a,**kw)
    with mock.patch.object(os,"open",drift_on_create),pytest.raises(rt.GateFailure) as rejected:
        boot.bootstrap_once(config.path,record,fixture=True)
    assert rejected.value.code=="GENESIS_CREATED_POSTCHECK_FAILED_RETAIN_ARTIFACT"
    assert config.extension_ledger_path.is_file() and len(rows(config.extension_ledger_path))==1
    assert rt.sha256(config.native_ledger_path.read_bytes())==boot.NATIVE_SHA
    assert not env.chain.submissions and not config.signer_path.exists()

def test_formal_configuration_paths_and_fixture_separation(env):
    case=cli.CompleteCLI("test_production_config_false_exact_url_and_near_misses")
    case.e=env
    case.test_production_config_false_exact_url_and_near_misses()
    config,record,_=bootstrap_target(env)
    with pytest.raises(rt.GateFailure): boot.bootstrap_once(config.path,record,fixture=False)
    with pytest.raises(rt.GateFailure):
        boot.load_genesis_authority(record,config,env.native,env.attempts,fixture=False)
    # CLI cannot turn a fixture into live; only process-local harness injection can exercise it.
    rc,_,_,stdout=run_main(env,mode="live")
    assert rc==2 and "TEST_FIXTURE_CANNOT_AUTHORIZE_LIVE" in stdout



def test_formal_art_requires_official_committed_original():
    for ref in (None, {}, {"repository":"/self-made-repository","commit":"a"*40,
                          "relative_path":"verdict.json","sha256":"b"*64}):
        with pytest.raises(rt.GateFailure) as rejected:
            boot.verify_genesis_art(ref,{"path":"/NOT_READ","sha256":"b"*64})
        assert rejected.value.code=="GENESIS_FORMAL_ART_SOURCE_REQUIRED"


def test_cursor_policy_requires_reviewed_original(env):
    path=env.folder/"events.jsonl";policy=policy_for(path)
    with pytest.raises(batch.BatchFailure) as rejected:
        batch.verify_cursor_review(env.bundle,env.folder/"policy.json",policy,rt.sha256(rt.canonical_json(policy)))
    assert rejected.value.code=="CURSOR_POLICY_INDEPENDENT_REVIEW_REQUIRED"

def child_bootstrap(config,record,out):
    with offline_guard(),nf.offline_mapping():
        with mock.patch.object(sys,"argv",["bootstrap","--config",config,"--genesis-review-record",record,"--output",out,"--test-only-fixture"]):
            return boot.main()


def test_two_process_wrapper_shared_lock_at_most_one_creation(env):
    config,record,_=bootstrap_target(env)
    original=config.native_ledger_path.read_bytes()
    children=[]
    for i in range(2):
        command=[sys.executable,str(Path(__file__).resolve()),"--bootstrap-child",str(config.path),str(record),str(env.folder/f"child-{i}.json")]
        children.append((command,subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                                 env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",TMPDIR=str(TMP)))))
    results=[]
    for i,(cmd,child) in enumerate(children):
        out,err=child.communicate(timeout=15); results.append(child.returncode)
        write(env.folder/f"child-{i}-command.json",cmd);write(env.folder/f"child-{i}-stdout.raw",out)
        write(env.folder/f"child-{i}-stderr.raw",err);write(env.folder/f"child-{i}-rc.txt",str(child.returncode).encode())
    assert sorted(results)==[0,2]
    assert len(rows(config.extension_ledger_path))==1 and config.native_ledger_path.read_bytes()==original


def test_two_forked_processes_actual_kernel_o_excl(env):
    config,record,_=bootstrap_target(env)
    native,attempts=boot.native_source(config)
    bundle=boot.load_genesis_authority(record,config,native,attempts,fixture=True)
    env.close()  # No server threads are needed by the inherited-FD O_EXCL test.
    ctx=multiprocessing.get_context("fork"); barrier=ctx.Barrier(2)
    # Both children inherit one already-held lock/OFD. This isolates the kernel
    # O_EXCL backstop; normal wrapper concurrency is tested separately above.
    with rt.WalletLock(config.wallet_lock_path) as lock:
        def child(index):
            real_open=os.open
            def compete(path,flags,*a,**kw):
                if Path(path)==config.extension_ledger_path and flags & os.O_EXCL:
                    barrier.wait(timeout=5)
                return real_open(path,flags,*a,**kw)
            stdout,stderr=io.StringIO(),io.StringIO();rc=0
            with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr),mock.patch.object(os,"open",compete):
                try:
                    rt.ArbExtensionLedger(config.extension_ledger_path).initialize(config=config,native_state=native,
                        attempts=attempts,lock=lock,bundle=bundle,test_only_fixture=False)
                    print("O_EXCL_CREATED")
                except rt.GateFailure as exc:rc=2;print(exc.code)
            write(env.folder/f"excl-{index}-stdout.raw",stdout.getvalue().encode());write(env.folder/f"excl-{index}-stderr.raw",stderr.getvalue().encode())
            write(env.folder/f"excl-{index}-rc.txt",str(rc).encode());os._exit(rc)
        processes=[ctx.Process(target=child,args=(i,)) for i in range(2)]
        for p in processes:p.start()
        for p in processes:p.join(8)
    assert sorted(p.exitcode for p in processes)==[0,2]
    assert len(rows(config.extension_ledger_path))==1
    assert rt.sha256(config.native_ledger_path.read_bytes())==boot.NATIVE_SHA


@pytest.mark.parametrize("finish,preexisting", [("success",0),("rollback",0),("unknown",0),("success",19)])
def test_real_main_20_submits_no_21st_candidate_or_wait(env,finish,preexisting):
    # Clock controlled only for this finite-count fixture. Real-clock 300ms tests
    # above independently prove stale/future/preparation rejection.
    base=time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    with mock.patch.object(time,"clock_gettime_ns",lambda clock:base):
        first=env.chain.head_number
        events=[]
        for i in range(20):
            env.chain.head_number=first+i*20;env.chain.nonce=320+i
            events.append(env.record())
        env.chain.head_number=first;env.chain.nonce=320
        env.chain.next_heads=[first+(i+1)*20 for i in range(20)]
        counters={"real_key_reads":0,"real_sign_calls":0,"real_submit_calls":0,"stub_sign":0,"loopback_submit":0}
        def signer():
            counters["stub_sign"]+=1
            return serial.SyntheticSigningStub(env.chain)
        def submit(url,body,headers):
            counters["loopback_submit"]+=1
            if finish=="unknown" and counters["loopback_submit"]==20:
                raise OSError("SYNTHETIC_20TH_SUBMIT_UNKNOWN")
            response=rt.loopback_post(env.config.rpc_url,body,headers)
            if finish=="rollback" and counters["loopback_submit"]==20:
                txhash=json.loads(response)["result"]
                env.chain.receipts[txhash]["status"]="0x0";env.chain.receipts[txhash]["logs"]=[]
            return response
        if preexisting:
            rpc=rt.JsonRpcReadOnlyAdapter(env.config.rpc_url,audit_dir=env.folder)
            coordinator=rt.ArbCoordinator(env.config,rpc,env.bundle)
            for event in events[:preexisting]:
                raw=rt.canonical_json(event)+b"\n"
                proof=batch.bind_t551_record(event,raw,env.config)
                folder=Path(tempfile.mkdtemp(prefix="existing-closed-",dir=env.folder))
                intent=batch.record_inputs.derive_intent(event,proof,env.config,rpc,env.inputs,folder)
                now,epoch=rt._parse_utc_now()
                result=coordinator.send_once(intent,now_utc=now,now_epoch=epoch,now_unix_ns=time.time_ns(),
                    allow_fixture=True,signer_factory=signer,submit_post=submit,sleeper=lambda _:None)
                assert result["status"]=="settled"
            assert coordinator._ledger_state()[1]["submit_started_counts"]["arb"]==preexisting
        began=time.monotonic()
        rc,run,audit,stdout=run_main(env,records=events[preexisting:],prefix=[],mode="live",
            fixture_io=SimpleNamespace(signer_factory=signer,submit_post=submit))
        elapsed=time.monotonic()-began
        write(run/"COUNTERS.json",dict(counters,elapsed_seconds=elapsed,
              fixture_clock="PROCESS_LOCAL_FIXED_MONOTONIC_NOT_LIVECLOCK",production_copy="NOT_AVAILABLE"))
        with nf.offline_mapping():
            coordinator=rt.ArbCoordinator(env.config,rt.JsonRpcReadOnlyAdapter(env.config.rpc_url),env.bundle)
            _,state=coordinator._ledger_state()
        assert state["submit_started_counts"]["arb"]==20, stdout
        assert counters["stub_sign"]==counters["loopback_submit"]==20
        assert counters["real_key_reads"]==counters["real_sign_calls"]==counters["real_submit_calls"]==0
        assert elapsed<15 and rt.sha256(env.config.native_ledger_path.read_bytes())==boot.NATIVE_SHA
        if finish=="unknown":
            assert rc==2 and "UNKNOWN_NO_RETRY" in stdout and state["unknown"] and state["stopped"]
        else:
            assert rc==0, stdout
            assert audit[-1]=={"audit":"BATCH_SUBMIT_CAP_COMPLETE","submit_started":20}
            result=audit[-2]
            assert result["status"]==("settled_rollback" if finish=="rollback" else "settled")
            if finish=="rollback":assert result["settlement"]["status"]==0
            # Restart against the same authoritative extension: immediate return,
            # no cursor wait or additional reserve/key/stub-sign/submit.
            before=env.config.extension_ledger_path.read_bytes()
            argv=json.loads((run/"argv.json").read_bytes())
            argv[argv.index("--output")+1]=str(run/"restart-cap-out.jsonl")
            with mock.patch.object(sys,"argv",argv):
                restarted=batch.main(fixture_io=SimpleNamespace(signer_factory=signer,submit_post=submit))
            assert restarted==0 and env.config.extension_ledger_path.read_bytes()==before
            assert counters["stub_sign"]==counters["loopback_submit"]==20
            assert rows(run/"restart-cap-out.jsonl")==[{"audit":"BATCH_SUBMIT_CAP_COMPLETE","submit_started":20}]


FIRST10_SHA="dfea1b7cfe4157d85647b93487404a9ae95bcea21d88f17349de5b9cef4b98ba"


def test_t641_real_first10_aggregate_capacity_timing_and_original_clocks():
    raw=(ROOT/"data/first10/nodestate-events.jsonl.raw").read_bytes()
    journal=(ROOT/"data/first10/nodestate__nodestate-would-send-journal.jsonl.raw").read_bytes()
    assert len(raw)==10972066 and raw.count(b"\n")==6671 and rt.sha256(raw)==FIRST10_SHA
    folder,path,out,cursor=cursor_context(raw)
    with (folder/"nodestate/nodestate-would-send-journal.jsonl").open("wb") as f:f.write(journal)
    write(folder/"nodestate-would-send-journal.jsonl",b"")
    calls=[];original_fsync=os.fsync
    def counted(fd):calls.append(fd);return original_fsync(fd)
    began=time.perf_counter_ns()
    with out,mock.patch.object(os,"fsync",counted):
        with cursor:
            observed_fd=cursor.fd
            assert cursor.offset==len(raw) and cursor.fd==observed_fd
    elapsed=time.perf_counter_ns()-began
    audit=rows(folder/"audit.jsonl");prefix,ready=audit
    source_events=[row.get("event",row) for row in map(json.loads,raw.splitlines())]
    originals=[e["would_send"] for e in source_events if e.get("outcome")=="NODESTATE_WOULD_SEND"]
    assert prefix["audit"]=="PRE_ADMISSION_UNATTEMPTED" and prefix["prefix_lines"]==6671
    assert prefix["excluded_would_send"]==ready["excluded_would_send"]==3
    assert prefix["prefix_sha256"]==ready["prefix_sha256"]==FIRST10_SHA
    assert [c["producer_constructed_mono_ns"] for c in prefix["original_clock_samples"]]==[w["calldata_constructed_mono_ns"] for w in originals]
    assert len(calls)==1 and len(audit)==2 and (folder/"audit.jsonl").stat().st_size<16384
    assert elapsed<=batch.CURSOR_LIMITS["max_scan_ns"]
    write(folder/"FIRST10-MEASUREMENT.json",{"source_sha256":FIRST10_SHA,"source_bytes":len(raw),"source_lines":6671,
          "excluded_candidates":3,"prefix_fsync_calls":len(calls),"elapsed_ns":elapsed,
          "configured_max_scan_ns":batch.CURSOR_LIMITS["max_scan_ns"],"host":"MAC_OFFLINE_NOT_OHIO",
          "original_records_unchanged":True,"historical_clock_comparison":"NOT_CROSS_HOST_COMPARED_NOT_ELIGIBLE"})


def test_t641_main_real_first10_exact_c1_to_fresh_record_and_existing_tax_gate(env):
    raw=(ROOT/"data/first10/nodestate-events.jsonl.raw").read_bytes()
    journal=(ROOT/"data/first10/nodestate__nodestate-would-send-journal.jsonl.raw").read_bytes()
    rc,run,audit,stdout=run_main(env,prefix=raw,delay=.65,fresh_after_wait=True,wait_ns=2_000_000_000,producer_prefix=journal)
    assert rc==2 and "TAX_SCOPE_POINT_MISSING_OR_AMBIGUOUS" in stdout,stdout
    ready=next(r for r in audit if r.get("audit")=="CURSOR_READY")
    fresh=next(r for r in audit if r.get("audit")=="FRESH_RECORD_OBSERVED")
    assert ready["prefix_sha256"]==FIRST10_SHA and ready["prefix_lines"]==6671 and ready["excluded_would_send"]==3
    assert fresh["receiver_monotonic_ns"]-ready["receiver_monotonic_ns"]>500_000_000
    assert 0<=fresh["receiver_monotonic_ns"]-fresh["producer_constructed_mono_ns"]<=300_000_000
    assert (run/"nodestate-would-send-journal.jsonl").read_bytes()==b""
    assert (run/"nodestate/nodestate-would-send-journal.jsonl").read_bytes().startswith(journal)
    assert rt.sha256((run/"nodestate-events.jsonl").read_bytes()[:len(raw)])==FIRST10_SHA
    assert len([r for r in audit if r.get("audit")=="CURSOR_READY"])==1
    assert not env.chain.submissions
    write(run/"T641-REACHABILITY.json",{"status":"NOT_READY_EXISTING_TAX_QUALIFICATION_BLOCK",
          "fresh_record_after_500ms_wait":True,"main_cursor_bootstrap_not_mocked":True,
          "source_prefix_sha256":FIRST10_SHA,"production_pass":False})


@pytest.mark.parametrize("heartbeats",[False,True])
def test_t641_no_candidate_timeout_is_not_ready_even_with_heartbeats(env,heartbeats):
    began=time.monotonic()
    rc,run,audit,stdout=run_main(env,records=[],prefix=[],wait_ns=150_000_000,heartbeats=heartbeats)
    assert rc==2 and "READONLY_FRESH_CANDIDATE_TIMEOUT" in stdout
    assert time.monotonic()-began<2
    expired=next(r for r in audit if r.get("audit")=="READONLY_WAIT_EXPIRED")
    assert expired["status"]=="NOT_READY" and expired["fresh_candidate_validated"] is False
    assert not env.chain.submissions and not any(r.get("stage")=="pre_sign_readonly" for r in audit)


def test_t641_late_stored_record_keeps_original_mono_and_is_stale(env):
    rc,run,audit,stdout=run_main(env,delay=.65,wait_ns=1_500_000_000)
    assert rc==2 and "STALE_OR_FUTURE" in stdout
    assert len([r for r in audit if r.get("audit")=="CURSOR_READY"])==1
    assert not env.chain.submissions


@pytest.mark.parametrize("kind",["old_event_name","top_level_journal","other_run","symlink_nested","symlink_journal","replace_nested","truncate_journal"])
def test_t641_exact_c1_policy_and_nofollow_identities(kind):
    folder,path,out,cursor=cursor_context(b'{}\n')
    policy=cursor.policy
    if kind in ("old_event_name","top_level_journal","other_run"):
        if kind=="old_event_name":policy["journal_path"]=str(folder/"events.jsonl")
        if kind=="top_level_journal":policy["producer_journal_path"]=str(folder/"nodestate-would-send-journal.jsonl")
        if kind=="other_run":policy["producer_run_path"]=str(folder/"other")
        ref=write(folder/"wrong-policy.json",policy)
        with out,pytest.raises(batch.BatchFailure):
            batch.load_cursor_policy(ref["path"],journal=Path(policy["journal_path"]),producer_journal=Path(policy["producer_journal_path"]),test_fixture=True)
        return
    nested=folder/"nodestate";journal=nested/"nodestate-would-send-journal.jsonl"
    with journal.open("wb") as f:f.write(b'{}\n')
    with out,pytest.raises((batch.BatchFailure,OSError)):
        if kind=="symlink_nested":
            nested.rename(folder/"original-nodestate");nested.symlink_to(folder/"original-nodestate",target_is_directory=True)
        if kind=="symlink_journal":
            journal.rename(nested/"original-journal");journal.symlink_to(nested/"original-journal")
        with cursor:
            if kind=="replace_nested":
                nested.rename(folder/"original-nodestate");nested.mkdir();write(journal,b'{}\n')
            if kind=="truncate_journal":
                with journal.open("r+b") as f:f.truncate(0)
            next(cursor.records(follow=True))


def test_t641_t639_opinion_consumed_without_new_paste_gate_or_final_funds(env):
    opinion=boot.consume_t2_opinion({"path":str(ROOT/"data/T2-SELF-CHECK-OPINION.txt"),"sha256":boot.T2_OPINION_SHA})
    assert opinion["classification"]=="T2_SELF_CHECK_OPINION_NOT_NEW_USER_AUTHORIZATION"
    config,record_path,record=bootstrap_target(env)
    assert "t2_self_check" not in record and "paste_original" not in record
    assert not config.final_level1_record_path.exists()
    result=boot.bootstrap_once(config.path,record_path,fixture=True)
    assert result["t2_self_check_opinion_sha256"]==boot.T2_OPINION_SHA
    assert result["authority"]=="ORIGINAL_R7_7d_16ef_POSTS_NOT_T639"
    with pytest.raises(rt.GateFailure):rt.verify_final_level1_binding(record_path,expected_candidate_sha256=rt.candidate_digest())
    with pytest.raises(rt.GateFailure):boot.consume_t2_opinion({"path":str(ROOT/"data/T2-SELF-CHECK-OPINION.txt"),"sha256":"0"*64})


def test_frozen_pins_and_change_boundary():
    mapping=json.loads((ROOT/"COPY-MAP-R1.json").read_bytes())
    changed=[]
    for row in mapping["files"]:
        if rt.sha256((CANDIDATE/row["path"]).read_bytes())!=row["source_sha256"]:changed.append(row["path"])
    assert set(changed)=={"src/r7_batch.py","src/r7_extension_bootstrap_once.py","src/test_t638_startup_bootstrap.py"}
    for pin in mapping["pins"]:
        assert rt.sha256((CANDIDATE/pin["path"]).read_bytes())==pin["expected"]
    write(fresh("freeze-")/"RESULT.json",{"changed_baseline_files":changed,"pins":9,"all_match":True})


# T650: all positive authority records remain explicitly synthetic MOCK records.
def t650_authority(e):
    import hashlib, zlib
    config, record_path, record = bootstrap_target(e)
    folder = record_path.parent
    b = boot.bindings(config, *boot.native_source(config))
    frozen = {"candidate_sha256": b["candidate_sha256"], "bootstrap_code_sha256": b["bootstrap_code_sha256"],
        "config_sha256": b["config_sha256"], "native_sha256": b["native_sha256"],
        "history_sha256": b["history_sha256"], "r7_text_sha256": rt.R7_USER_AUTH_SHA256,
        "t2_opinion_sha256": boot.T2_OPINION_SHA, "dependency_order_sha256": boot.T648_SHA}
    deps = {}
    for name, decision in (("final_sender_freeze", "MOCK_FINAL_SENDER_FROZEN"),
            ("independent_full_sender_review", "MOCK_ACCEPT_FULL_SENDER_CODE"),
            ("t1_full_code_a_review", "MOCK_ACCEPT_FULL_CODE_A")):
        doc = dict(schema="t650-single-genesis-code-dependency/v1", type=name, bindings=frozen,
            decision=decision, test_only_fixture=True, funds_authorization=False,
            origin="synthetic-test-fixture", author_id="FIXTURE-AUTHOR", reviewer_id="FIXTURE-NONAUTHOR")
        if name == "final_sender_freeze": doc["tax_integration"] = "SYNTHETIC_NOT_REAL_TAX_FIX"
        else: doc["final_sender_freeze_sha256"] = deps["final_sender_freeze"]["sha256"]
        if name == "t1_full_code_a_review": doc["independent_review_sha256"] = deps["independent_full_sender_review"]["sha256"]
        deps[name] = write(folder/(name+".json"), doc)
    repo = folder/"SYNTHETIC-SELECTIVE-ART.git"
    repo.mkdir(); (repo/"objects").mkdir(); (repo/"refs").mkdir()
    objects = []
    def obj(kind, body):
        raw=(kind+" "+str(len(body))).encode()+b"\x00"+body
        oid=hashlib.sha1(raw).hexdigest(); compressed=zlib.compress(raw)
        target=repo/"objects"/oid[:2]/oid[2:];target.parent.mkdir(exist_ok=True)
        target.write_bytes(compressed); target.chmod(0o444)
        objects.append(dict(oid=oid,type=kind,size=len(body),compressed_sha256=rt.sha256(compressed),raw_sha256=rt.sha256(raw)))
        return oid
    blob=Path(record["specialist_source"]["path"]).read_bytes();relative="ops/fixture-only/genesis-specialist.json"
    oid=obj("blob",blob);parts=Path(relative).parts
    for i in range(len(parts)-1,-1,-1):
        oid=obj("tree",(b"100644" if i==len(parts)-1 else b"40000")+b" "+parts[i].encode()+b"\x00"+bytes.fromhex(oid))
    commit=obj("commit",("tree "+oid+"\nauthor T650 Fixture <fixture@invalid> 1 +0000\ncommitter T650 Fixture <fixture@invalid> 1 +0000\n\nSYNTHETIC DATA ONLY; NOT AN APPROVAL\n").encode())
    for name, raw in (("config",boot.MIRROR_CONFIG),("HEAD",boot.MIRROR_HEAD)):
        (repo/name).write_bytes(raw); (repo/name).chmod(0o444)
    for directory in sorted([d for d in repo.rglob("*") if d.is_dir()],key=lambda d:len(d.parts),reverse=True):directory.chmod(0o555)
    repo.chmod(0o555)
    closure=write(folder/"SELECTIVE-OBJECT-CLOSURE.json",dict(schema="t650-selective-art-object-closure/v1",
        commit=commit,record_path=relative,record_sha256=rt.sha256(blob),test_only_fixture=True,objects=objects))
    art=dict(repository=str(repo),commit=commit,relative_path=relative,sha256=rt.sha256(blob))
    policy=dict(schema="t650-reviewed-genesis-trust/v1",stage="MOCK_FINAL_SENDER_CODE_REVIEW_FIXTURE",
        test_only_fixture=True,funds_authorization=False,**frozen,dependency_records=deps,
        art=dict(art,closure_manifest=closure,uid=os.geteuid()))
    pref=write(folder/"SYNTHETIC-TRUST-POLICY.json",policy);record["art_source"]=art
    record_path=folder/"SYNTHETIC-genesis-record-with-art.json";write(record_path,record)
    kwargs=dict(fixture=True,review_trust_policy=Path(pref["path"]),review_trust_policy_sha256=pref["sha256"],config_sha256=config.config_sha256)
    trust=boot.load_review_trust(config,Path(pref["path"]),pref["sha256"],config.config_sha256,fixture=True)
    write(folder/"T650-CASE-MAP.json",dict(config=str(config.path),record=str(record_path),trusted_cli=kwargs|{"review_trust_policy":str(kwargs["review_trust_policy"])},fixture_only=True,mirror_deployment="NOT_STAGED"))
    return SimpleNamespace(config=config,record_path=record_path,record=record,policy=policy,pref=pref,trust=trust,kwargs=kwargs,repo=repo,folder=folder)


def test_t650_selective_mirror_git_show_and_once_wrapper(env):
    a=t650_authority(env)
    result=boot.verify_genesis_art(a.record["art_source"],a.record["specialist_source"],trust=a.trust)
    write(a.folder/"MIRROR-VERIFICATION.json",result)
    assert result["git_show_sha256"]==a.record["specialist_source"]["sha256"] and result["mirror_status"]=="FIXTURE_ONLY"
    assert not a.config.final_level1_record_path.exists()
    original=a.config.native_ledger_path.read_bytes()
    observer=batch.ReadonlyObservation(a.config);observer.start()
    try:
        result=boot.bootstrap_once(a.config.path,a.record_path,**a.kwargs)
        observed=dict(flags=observer.flags(),counts=observer.counts.copy())
    finally:observer.close()
    write(a.folder/"BOOTSTRAP-RESULT.json",result);write(a.folder/"OBSERVED-COUNTERS.json",observed)
    assert all(flag is False for flag in observed["flags"].values())
    assert a.config.extension_ledger_path.exists() and a.config.native_ledger_path.read_bytes()==original
    assert not env.chain.submissions and not a.config.signer_path.exists()
    with pytest.raises(rt.GateFailure):boot.bootstrap_once(a.config.path,a.record_path,**a.kwargs)
    with pytest.raises(rt.GateFailure):rt.verify_final_level1_binding(a.record_path,expected_candidate_sha256=rt.candidate_digest())


@pytest.mark.parametrize("field,value",[("repository","/untrusted/selfmade.git"),("commit","a"*40),("relative_path","wrong.json"),("sha256","b"*64)])
def test_t650_untrusted_record_cannot_choose_source(env,field,value):
    a=t650_authority(env);ref=dict(a.record["art_source"],**{field:value})
    with pytest.raises(rt.GateFailure) as exc:boot.verify_genesis_art(ref,a.record["specialist_source"],trust=a.trust)
    assert exc.value.code=="UNTRUSTED_RECORD_CANNOT_SELECT_ART_IDENTITY"


@pytest.mark.parametrize("fault",["policy_sha","config_sha","wrong_stage","old_digest","fake_accept","missing_nonauthor","funds_permission","wrong_tax","wrong_order","formal_fixture_mix","unreviewed_repo"])
def test_t650_trusted_cli_dependency_contract_rejects(env,fault):
    a=t650_authority(env);policy=copy.deepcopy(a.policy);policysha=a.pref["sha256"];configsha=a.config.config_sha256
    if fault=="policy_sha":policysha="0"*64
    elif fault=="config_sha":configsha="1"*64
    elif fault=="wrong_stage":policy["stage"]="COMPONENT_ONLY"
    elif fault=="old_digest":policy["candidate_sha256"]="2"*64
    elif fault=="formal_fixture_mix":policy["test_only_fixture"]=False
    elif fault=="unreviewed_repo":policy["art"]["repository"]="/tmp/SELF-MADE.git"
    else:
        name="final_sender_freeze" if fault=="wrong_tax" else "t1_full_code_a_review"
        ref=policy["dependency_records"][name];doc=json.loads(Path(ref["path"]).read_bytes())
        if fault=="fake_accept":doc["decision"]="ACCEPT"
        elif fault=="missing_nonauthor":policy["dependency_records"].pop("independent_full_sender_review")
        elif fault=="funds_permission":doc["funds_authorization"]=True
        elif fault=="wrong_tax":doc["tax_integration"]="COMPONENT_ONLY"
        elif fault=="wrong_order":doc["independent_review_sha256"]="3"*64
        policy["dependency_records"][name]=write(a.folder/(fault+"-dependency.json"),doc)
    if fault not in ("policy_sha","config_sha"):
        ref=write(a.folder/(fault+"-policy.json"),policy);policysha=ref["sha256"];path=Path(ref["path"])
    else:path=Path(a.pref["path"])
    with pytest.raises(rt.GateFailure):boot.load_review_trust(a.config,path,policysha,configsha,fixture=True)
    assert not a.config.extension_ledger_path.exists() and not env.chain.submissions


@pytest.mark.parametrize("fault",["symlink_repo","symlink_object","replace_ref","alternate","object_bytes","wrong_mode","unknown_file","missing_commit"])
def test_t650_mirror_identity_closure_rejects(env,fault):
    a=t650_authority(env);ref=dict(a.record["art_source"])
    if fault=="symlink_repo":
        moved=a.repo.with_name("RETAINED-REAL-MIRROR.git");a.repo.rename(moved);a.repo.symlink_to(moved,target_is_directory=True)
    elif fault in ("replace_ref","alternate","unknown_file"):
        a.repo.chmod(0o755);path=a.repo/({"replace_ref":"refs/replace/fake","alternate":"objects/info/alternates","unknown_file":"unexpected"}[fault])
        if fault=="replace_ref":(a.repo/"refs").chmod(0o755)
        if fault=="alternate":(a.repo/"objects").chmod(0o755)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"FAKE\n");path.chmod(0o444)
        for d in [path.parent,a.repo/"refs",a.repo/"objects",a.repo]:d.chmod(0o555)
    else:
        spec=json.loads(Path(a.policy["art"]["closure_manifest"]["path"]).read_bytes())["objects"][0]
        path=a.repo/"objects"/spec["oid"][:2]/spec["oid"][2:]
        if fault=="symlink_object":
            path.parent.chmod(0o755);moved=path.with_name("RETAINED-OBJECT");path.rename(moved);path.symlink_to(moved);path.parent.chmod(0o555)
        elif fault=="wrong_mode":path.chmod(0o600)
        elif fault=="object_bytes":path.chmod(0o644);path.write_bytes(b"CORRUPT");path.chmod(0o444)
        elif fault=="missing_commit":
            a.trust=copy.deepcopy(a.trust);a.trust["document"]["art"]["commit"]="a"*40;ref["commit"]="a"*40
    with pytest.raises(rt.GateFailure):boot.verify_genesis_art(ref,a.record["specialist_source"],trust=a.trust)


def test_t650_c4_real_main_fixture_observes_checks_not_production_ready(env):
    key=env.config.signer_path;key.write_bytes(b"T650-NOT-A-KEY");key.chmod(0o600)
    fixed=time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    with mock.patch.object(time,"clock_gettime_ns",lambda clock:fixed):
        rc,run,audit,stdout=run_main(env)
    write(run/"CLOCK-LABEL.json",{"clock":"PROCESS_LOCAL_FIXED_MONOTONIC_NOT_LIVECLOCK","production_evidence":False})
    result=next(r for r in audit if r.get("schema")=="t650-c4-readonly-observation/v1")
    assert rc==2 and result["status"]=="NOT_READY",stdout
    assert result["offline_branch_complete"] and result["data_checks"]["key_metadata_stat_only"]
    assert result["data_checks"]["cross_sender_source_files"] and result["data_checks"]["original_monotonic_300ms"]
    assert not result["data_checks"]["readonly_copy_sha_before_run"] and not result["data_checks"]["real_production_context"]
    assert all(result[f] is False for f in ("key_read","sign","send","signer_factory_called"))
    assert result["observation_counts"]==dict.fromkeys(("key_read","sign","send","signer_factory_called"),0)
    assert result["funds_review"]=={"status":"PENDING_FINAL_LEVEL1_BINDING","authorized":False}
    write(run/"C4-REPORT-SAMPLE.json",result)
    assert not env.chain.submissions


@pytest.mark.parametrize("fault",["missing_key","mode","symlink","oversize","copy_absent","cross_missing","stale","empty"])
def test_t650_c4_real_main_negative_paths(env,fault):
    key=env.config.signer_path
    if fault!="missing_key":
        if fault=="symlink":
            target=env.folder/"NOT-A-KEY-METADATA";target.write_bytes(b"NOT-KEY");target.chmod(0o600);key.symlink_to(target)
        else:key.write_bytes(b"X"*(257 if fault=="oversize" else 20));key.chmod(0o644 if fault=="mode" else 0o600)
    if fault=="copy_absent":env.config.readonly_extension_ledger_path.rename(env.folder/"RETAINED-READONLY-LEDGER.jsonl")
    events=[env.record()]
    if fault=="cross_missing":
        path,doc,_=env.inputs["loaded"]["cross"];source=Path(doc["source_files"][0]["path"]);source.rename(source.with_name("RETAINED-"+source.name))
    change=(lambda events:events[0]["would_send"].update(calldata_constructed_mono_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)-400_000_000)) if fault=="stale" else None
    fixed=time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    with mock.patch.object(time,"clock_gettime_ns",lambda clock:fixed) if fault not in ("stale","empty") else contextlib.nullcontext():
        rc,run,audit,stdout=run_main(env,records=[] if fault=="empty" else events,change=change,wait_ns=100_000_000)
    assert rc==2 and not any(r.get("status")=="READY_FOR_REVIEW" for r in audit),stdout
    assert not env.chain.submissions
    if fault in ("missing_key","mode","symlink","oversize"):
        c4=next(r for r in audit if r.get("schema")=="t650-c4-readonly-observation/v1")
        assert c4["data_checks"]["key_metadata_stat_only"] is False


def test_t650_observer_blocks_key_content_and_real_signer_before_body(env):
    key=env.config.signer_path;key.write_bytes(b"NOT-KEY");key.chmod(0o600)
    observer=batch.ReadonlyObservation(env.config);observer.start()
    try:
        with pytest.raises(batch.BatchFailure):key.read_bytes()
        assert observer.flags()["key_read"] is True
        original=next(code for code,name in batch._C4_FORBIDDEN.items() if name=="signer_factory_called")
        import types
        real=types.FunctionType(original,rt.__dict__)
        with pytest.raises(batch.BatchFailure):real(object(),key,expected_sha256="0"*64,expected_address=env.config.owner)
        assert observer.counts["signer_factory_called"]==1
    finally:observer.close()
    assert all(v is None for v in observer.flags().values())


def test_t650_observation_conflict_is_unknown(env):
    observer=batch.ReadonlyObservation(env.config);sys.setprofile(lambda *a:None)
    try:
        with pytest.raises(batch.BatchFailure):observer.start()
        assert all(v is None for v in observer.flags().values())
    finally:sys.setprofile(None)


def test_t650_linux_literal_layout_and_fixture_boundary_without_production_stat():
    literal="/home/ubuntu/ohio_research/liq-art-readonly.git"
    assert boot.reviewed_mirror_path(literal,fixture=False)==Path(literal)
    for path in ("/Volumes/Mac/art.git",literal+"-wrong","/home/ubuntu/ohio_research/../fake.git"):
        with pytest.raises(rt.GateFailure):boot.reviewed_mirror_path(path,fixture=False)
    with pytest.raises(rt.GateFailure):boot.reviewed_mirror_path(literal,fixture=True)


def test_t650_two_process_real_bootstrap_cli_shared_lock(env):
    a=t650_authority(env);native=a.config.native_ledger_path.read_bytes();children=[]
    for i in range(2):
        cmd=[sys.executable,str(Path(__file__).resolve()),"--t650-bootstrap-child",str(a.config.path),str(a.record_path),
            str(a.kwargs["review_trust_policy"]),a.kwargs["review_trust_policy_sha256"],a.config.config_sha256,str(a.folder/f"child-{i}-audit.json")]
        children.append((cmd,subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=dict(os.environ,TMPDIR=str(TMP),PYTHONDONTWRITEBYTECODE="1"))))
    codes=[]
    for i,(cmd,child) in enumerate(children):
        stdout,stderr=child.communicate(timeout=20);codes.append(child.returncode)
        write(a.folder/f"child-{i}-command.json",cmd);write(a.folder/f"child-{i}-stdout.raw",stdout);write(a.folder/f"child-{i}-stderr.raw",stderr);write(a.folder/f"child-{i}-rc.txt",str(child.returncode).encode())
    assert sorted(codes)==[0,2] and len(rows(a.config.extension_ledger_path))==1
    for i in range(2):
        observed=json.loads((a.folder/f"child-{i}-audit.observed.json").read_bytes())
        assert all(flag is False for flag in observed["flags"].values())
    assert a.config.native_ledger_path.read_bytes()==native and not env.chain.submissions and not a.config.signer_path.exists()


# T651 size/clock fixtures: synthetic datasets never represent production bytes.
T651_SCALE_TARGET = 147_638_656
T651_FIRST10 = ROOT / "data/first10/nodestate-events.jsonl.raw"


def t651_generate_scale():
    import inspect, resource
    generation_started=time.perf_counter_ns()
    raw=T651_FIRST10.read_bytes()
    assert len(raw)==10972066 and rt.sha256(raw)==FIRST10_SHA
    originals=[json.loads(line) for line in raw.splitlines()]
    assert len(originals)==6671
    monos=[]
    def collect(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if k.endswith("_mono_ns") and type(v) is int and v>0:monos.append(v)
                else:collect(v)
        elif isinstance(value,list):
            for v in value:collect(v)
    for row in originals:collect(row)
    span=max(monos)-min(monos)+1_000_000_000
    block_span=max(r["block"] for r in originals)-min(r["block"] for r in originals)+1
    run=ROOT/"data/SYNTHETIC_SIZE_SCALE-run"
    run.mkdir();(run/"nodestate").mkdir()
    path=run/"nodestate-events.jsonl";journal=run/"nodestate/nodestate-would-send-journal.jsonl"
    digest=__import__("hashlib").sha256();total=lines=would=cycles=max_line=0
    last_mono=last_sequence=0;first_mono=None
    def shift(value,delta):
        if isinstance(value,dict):
            for k,v in value.items():
                if k.endswith("_mono_ns") and type(v) is int and v>0:value[k]=v+delta
                else:shift(v,delta)
        elif isinstance(value,list):
            for v in value:shift(v,delta)
    with path.open("xb") as output,journal.open("xb") as producer:
        while total<T651_SCALE_TARGET:
            for original in originals:
                row=copy.deepcopy(original);shift(row,cycles*span);row["block"]+=cycles*block_span
                event=row.get("event",row)
                if event.get("outcome") in ("NODESTATE_WOULD_SEND","SHADOW_WOULD_SEND"):
                    would+=1;w=event["would_send"];w["sequence"]=would
                    stamp=w["calldata_constructed_mono_ns"]
                    assert stamp>last_mono and w["sequence"]>last_sequence
                    last_mono,last_sequence=stamp,w["sequence"]
                    if first_mono is None:first_mono=stamp
                    producer.write(rt.canonical_json(dict(event_id=str(row["block"])+":nodestate",
                        calldata_sha256=w["calldata_sha256"],sequence=would,signed_tx_sha256=w.get("signed_tx_sha256")))+b"\n")
                encoded=rt.canonical_json(row)+b"\n";output.write(encoded);digest.update(encoded)
                total+=len(encoded);lines+=1;max_line=max(max_line,len(encoded))
                if total>=T651_SCALE_TARGET:break
            cycles+=1
    meta=dict(classification="SYNTHETIC_SIZE_SCALE",path=str(path),producer_journal=str(journal),
        source_path=str(T651_FIRST10),source_sha256=FIRST10_SHA,source_bytes=len(raw),source_lines=6671,
        bytes=total,lines=lines,sha256=digest.hexdigest(),excluded_would_send=would,max_line_bytes=max_line,
        cycles=cycles,cycle_mono_shift_ns=span,block_shift_per_cycle=block_span,
        first_would_mono_ns=first_mono,last_would_mono_ns=last_mono,producer_sequence_monotonic=True,
        transformation="Stream canonical JSON of original full rows in source order; each cycle shifts positive *_mono_ns by fixed span, root block by block_span; would sequence increases. Other fields retained. Historical-only, never fresh/send eligible.",
        producer_journal_sha256=rt.sha256(journal.read_bytes()),generator_function_sha256=rt.sha256(inspect.getsource(t651_generate_scale).encode()),
        host="MAC_OFFLINE_NOT_OHIO",production_prefix_sha_equality="NOT_CLAIMED",liveclock="NOT_CLAIMED")
    write(ROOT/"data/SYNTHETIC_SIZE_SCALE.json",meta)
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_factor=1 if sys.platform=="darwin" else 1024
    write(ROOT/"data/SYNTHETIC-GENERATION-MEASUREMENT.json",dict(classification="SYNTHETIC_SIZE_SCALE_GENERATION_ONLY",elapsed_ns=time.perf_counter_ns()-generation_started,ru_maxrss_raw=rss,ru_maxrss_units="bytes" if rss_factor==1 else "KiB",ru_maxrss_bytes=rss*rss_factor,includes_generator_and_loaded_source=True,cursor_scan_included=False))
    print(json.dumps(meta,sort_keys=True))
    return 0


def t651_scan_child(case):
    import resource
    meta=json.loads((ROOT/"data/SYNTHETIC_SIZE_SCALE.json").read_bytes())
    run=Path(meta["path"]).parent;path=Path(meta["path"]);policy=policy_for(path)
    if case=="byte":policy["max_prefix_bytes"]=meta["bytes"]-1
    elif case=="line":policy["max_prefix_lines"]=meta["lines"]-1
    elif case=="128m":policy["max_prefix_bytes"]=128*1024*1024
    elif case=="time":policy["max_scan_ns"]=1
    folder=fresh("t651-scan-"+case+"-");pref=write(folder/"POLICY.json",policy)
    policy,policysha=batch.load_cursor_policy(Path(pref["path"]),journal=path,
        producer_journal=run/"nodestate/nodestate-would-send-journal.jsonl",test_fixture=True)
    before=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    started=time.perf_counter_ns();syncs=[];real_fsync=os.fsync;rc=0;failure=None
    def sync(fd):syncs.append(fd);return real_fsync(fd)
    with (folder/"audit.jsonl").open("xb") as output,mock.patch.object(os,"fsync",sync):
        try:
            with batch.StartupCursor(path,policy,policysha,output,test_fixture=True) as cursor:
                assert cursor.offset==meta["bytes"] and os.lseek(cursor.fd,0,os.SEEK_CUR)==cursor.offset
        except batch.BatchFailure as exc:rc=2;failure=exc.code
    elapsed=time.perf_counter_ns()-started
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    factor=1 if sys.platform=="darwin" else 1024
    audit=rows(folder/"audit.jsonl")
    result=dict(case=case,classification="SYNTHETIC_SIZE_SCALE",dataset=meta,
        policy=policy,policy_sha256=policysha,elapsed_ns=elapsed,peak_rss_raw=peak,
        peak_rss_units="bytes" if factor==1 else "KiB",peak_rss_bytes=peak*factor,
        pre_scan_peak_rss_bytes=before*factor,peak_rss_increase_bytes=max(0,peak-before)*factor,
        measurement_scope="FRESH_CHILD_PROCESS_INCLUDING_IMPORTS; NOT_GENERATOR; MAC_NOT_OHIO",
        prefix_fsync_calls=len(syncs),audit_rows=len(audit),rc=rc,code=failure,folder=str(folder),
        production_key_sign_submit=0)
    if case=="normal":
        ready=next(r for r in audit if r.get("audit")=="CURSOR_READY")
        assert ready["offset"]==meta["bytes"] and ready["prefix_sha256"]==meta["sha256"]
        assert ready["prefix_lines"]==meta["lines"] and ready["excluded_would_send"]==meta["excluded_would_send"]
        assert ready["submit_started_delta"]==0 and ready["complete_lf_boundary"]
        assert len(syncs)==1 and len(audit)==2 and peak*factor<256*1024*1024
        result["cursor_ready"]=ready
    write(folder/"MEASUREMENT.json",result);print(json.dumps(result,sort_keys=True));return rc


def t651_subcommand(label,argv):
    folder=ROOT/"commands";cmd=[sys.executable,str(Path(__file__).resolve()),*argv]
    write(folder/(label+"-command.json"),cmd)
    env=dict(os.environ,TMPDIR=str(TMP),PYTHONDONTWRITEBYTECODE="1")
    result=subprocess.run(cmd,env=env,capture_output=True,timeout=40)
    write(folder/(label+"-stdout.raw"),result.stdout);write(folder/(label+"-stderr.raw"),result.stderr)
    write(folder/(label+"-rc.txt"),(str(result.returncode)+"\n").encode())
    return result


@pytest.fixture(scope="module")
def scale_dataset():
    import inspect
    path=ROOT/"data/SYNTHETIC_SIZE_SCALE.json"
    if not path.exists():
        result=t651_subcommand("01-generate-scale",["--t651-generate-scale"])
        assert result.returncode==0,result.stderr.decode()
    meta=json.loads(path.read_bytes())
    assert meta["generator_function_sha256"]==rt.sha256(inspect.getsource(t651_generate_scale).encode())
    assert meta["bytes"]>=T651_SCALE_TARGET
    assert meta["bytes"]<=2*1024**3 and meta["lines"]<=2_000_000
    return meta


def test_t665_resource_policy_exact_ceiling_and_tightening():
    assert batch.CURSOR_LIMITS["max_prefix_bytes"] == 2 * 1024**3
    assert batch.CURSOR_LIMITS["max_prefix_lines"] == 2_000_000
    assert batch.CURSOR_LIMITS["max_scan_ns"] == 10_000_000_000
    folder=fresh("t665-policy-boundary-"); path=folder/"nodestate-events.jsonl"
    producer=folder/"nodestate/nodestate-would-send-journal.jsonl"
    accepted=policy_for(path,max_prefix_bytes=2*1024**3,max_prefix_lines=2_000_000)
    pref=write(folder/"accepted-policy.json",accepted)
    parsed,_=batch.load_cursor_policy(pref["path"],journal=path,producer_journal=producer,test_fixture=True)
    assert parsed["max_prefix_bytes"]==2*1024**3 and parsed["max_prefix_lines"]==2_000_000
    for field,value in (("max_prefix_bytes",2*1024**3+1),("max_prefix_lines",2_000_001)):
        rejected=accepted|{field:value}; ref=write(folder/(field+"-over-policy.json"),rejected)
        with pytest.raises(batch.BatchFailure):
            batch.load_cursor_policy(ref["path"],journal=path,producer_journal=producer,test_fixture=True)


@pytest.mark.parametrize("case,code",[("normal",None),("byte","CURSOR_PREFIX_BYTE_LIMIT"),
    ("128m","CURSOR_PREFIX_BYTE_LIMIT"),("line","CURSOR_PREFIX_LINE_LIMIT"),("time","CURSOR_PREFIX_TIME_LIMIT")])
def test_t651_100mb_real_cursor_measurement_and_resource_stops(scale_dataset,case,code):
    # The cursor/JSON parser/clock checks run without substitutes in a fresh child.
    result=t651_subcommand("02-scale-"+case,["--t651-scan-child",case])
    assert result.returncode==(0 if case=="normal" else 2),result.stderr.decode()
    observed=json.loads(result.stdout)
    assert observed["code"]==code and observed["dataset"]["sha256"]==scale_dataset["sha256"]
    assert observed["policy"]["max_prefix_bytes"]<=2*1024**3


@pytest.mark.parametrize("fault,code",[("wall_back","CURSOR_FOLLOW_WALL_CLOCK_REGRESSION_OR_INVALID"),
    ("wall_invalid","CURSOR_FOLLOW_WALL_CLOCK_REGRESSION_OR_INVALID"),
    ("mono_back","CURSOR_RECEIVER_CLOCK_ANOMALY"),("mono_invalid","CURSOR_RECEIVER_CLOCK_ANOMALY"),
    ("normal_deadline","CURSOR_AUTHORIZATION_WINDOW_ENDED"),("frozen_wall","CURSOR_AUTHORIZATION_WINDOW_ENDED"),
    ("wall_forward","CURSOR_AUTHORIZATION_WINDOW_ENDED")])
def test_t651_real_main_follow_dual_clock_fail_closed(env,fault,code):
    cutoff=int(__import__("datetime").datetime.strptime(rt.BATCH_STOP_UTC,"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=__import__("datetime").timezone.utc).timestamp())*1_000_000_000
    real_mono=time.clock_gettime_ns;began=real_mono(time.CLOCK_MONOTONIC);trigger=threading.Event()
    base=cutoff-(70_000_000 if fault in ("normal_deadline","frozen_wall") else 2_000_000_000)
    calls={"signer_factory":0,"submit":0}
    def mono(clock):
        value=real_mono(clock)
        if trigger.is_set() and fault=="mono_back":return began-1
        if trigger.is_set() and fault=="mono_invalid":return "INVALID_MONO_FIXTURE"
        return value
    def wall():
        value=base+(0 if fault=="frozen_wall" else real_mono(time.CLOCK_MONOTONIC)-began)
        if trigger.is_set() and fault=="wall_back":return value-3_000_000_000
        if trigger.is_set() and fault=="wall_invalid":return "INVALID_WALL_FIXTURE"
        if trigger.is_set() and fault=="wall_forward":return cutoff+1
        return value
    def activate(events):
        # Wait until the fixed anchor audit actually exists before the fault.
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            found=list(env.folder.glob("t638-main-*/out.jsonl"))
            if found and b'"audit":"FOLLOW_DEADLINE_ARMED"' in found[-1].read_bytes():break
            time.sleep(.001)
        else:raise AssertionError("FOLLOW_DEADLINE_NOT_ARMED")
        trigger.set()
    def signer():calls["signer_factory"]+=1;raise AssertionError("NO_CANDIDATE_NO_SIGNER")
    def submit(*a):calls["submit"]+=1;raise AssertionError("NO_CANDIDATE_NO_SUBMIT")
    with mock.patch.object(time,"time_ns",wall),mock.patch.object(time,"clock_gettime_ns",mono):
        rc,run,audit,stdout=run_main(env,records=[],prefix=[],mode="live",change=activate,heartbeats=True,
            fixture_io=SimpleNamespace(signer_factory=signer,submit_post=submit))
    assert rc==2 and code in stdout,stdout
    assert calls=={"signer_factory":0,"submit":0} and not env.chain.submissions
    anchors=[r for r in audit if r.get("audit")=="FOLLOW_DEADLINE_ARMED"]
    assert len(anchors)==1 and anchors[0]["original_stop_utc"]==rt.BATCH_STOP_UTC
    assert anchors[0]["fixed_stop_mono_ns"]==anchors[0]["anchor_receiver_mono_ns"]+max(0,cutoff-anchors[0]["anchor_wall_ns"])
    if fault=="frozen_wall":
        ended=next(r for r in audit if r.get("audit")=="AUTHORIZATION_WINDOW_ENDED")
        assert ended["mono_deadline_reached"] and not ended["wall_deadline_reached"]
    write(run/"T651-CLOCK-RESULT.json",dict(fault=fault,rc=rc,code=code,fixture="PROCESS_LOCAL_CLOCK_FAULT_NOT_PRODUCTION",
        calls=calls,original_stop_utc=rt.BATCH_STOP_UTC,real_elapsed_ns=real_mono(time.CLOCK_MONOTONIC)-began))


def t651_main_scale_child():
    import resource
    meta=json.loads((ROOT/"data/SYNTHETIC_SIZE_SCALE.json").read_bytes())
    with nf.offline_mapping(),mock.patch.object(rt,"_single_http_post",rt.loopback_post):
        e=cli.Environment()
        try:
            before=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss;began=time.perf_counter_ns()
            rc,run,audit,stdout=run_main(e,prefix_source=Path(meta["path"]),
                producer_prefix=Path(meta["producer_journal"]).read_bytes(),fresh_after_wait=True,delay=.03)
            elapsed=time.perf_counter_ns()-began;peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            ready=next(r for r in audit if r.get("audit")=="CURSOR_READY")
            fresh_row=next(r for r in audit if r.get("audit")=="FRESH_RECORD_OBSERVED")
            assert rc==2 and "TAX_SCOPE_POINT_MISSING_OR_AMBIGUOUS" in stdout,stdout
            assert ready["prefix_sha256"]==meta["sha256"] and ready["offset"]==meta["bytes"]
            assert ready["excluded_would_send"]==meta["excluded_would_send"] and ready["submit_started_delta"]==0
            assert len([r for r in audit if r.get("audit")=="CURSOR_READY"])==1
            assert 0<=fresh_row["receiver_monotonic_ns"]-fresh_row["producer_constructed_mono_ns"]<=300_000_000
            assert not e.chain.submissions and not e.config.signer_path.exists()
            unit=1 if sys.platform=="darwin" else 1024
            assert peak*unit<256*1024*1024
            report=dict(classification="SYNTHETIC_SIZE_SCALE_REAL_MAIN_WITH_REALCLOCK_FRESH_FIXTURE",
                host="MAC_OFFLINE_NOT_OHIO",main_rc=rc,production_c4="NOT_READY_EXISTING_TAX_QUALIFICATION_BLOCK",
                dataset_sha256=meta["sha256"],dataset_bytes=meta["bytes"],dataset_lines=meta["lines"],
                main_fixture_path=str(run),elapsed_ns=elapsed,scope="stream copy + actual main/profile + fresh producer, excludes source generation",
                scan_elapsed_ns=ready["scan_elapsed_ns"],peak_rss_bytes=peak*unit,pre_main_peak_rss_bytes=before*unit,
                cursor_ready=ready,fresh_record=fresh_row)
            write(run/"T651-MAIN-SCALE-RESULT.json",report);print(json.dumps(report,sort_keys=True));return 0
        finally:e.close()


def test_t651_100mb_actual_main_same_layout_then_realclock_fresh_tax_gate(scale_dataset):
    result=t651_subcommand("04-main-scale",["--t651-main-scale-child"])
    assert result.returncode==0,result.stderr.decode()
    report=json.loads(result.stdout)
    assert report["main_rc"]==2 and report["dataset_sha256"]==scale_dataset["sha256"]
    assert report["production_c4"]=="NOT_READY_EXISTING_TAX_QUALIFICATION_BLOCK"


if __name__=="__main__":
    if len(sys.argv)==2 and sys.argv[1]=="--t651-main-scale-child":
        with offline_guard():raise SystemExit(t651_main_scale_child())
    if len(sys.argv)==2 and sys.argv[1]=="--t651-generate-scale":
        with offline_guard():raise SystemExit(t651_generate_scale())
    if len(sys.argv)==3 and sys.argv[1]=="--t651-scan-child":
        with offline_guard():raise SystemExit(t651_scan_child(sys.argv[2]))
    if len(sys.argv)==8 and sys.argv[1]=="--t650-bootstrap-child":
        _,_,config,record,policy,policysha,configsha,out=sys.argv
        argv=["bootstrap","--config",config,"--genesis-review-record",record,"--output",out,"--review-trust-policy",policy,
              "--review-trust-policy-sha256",policysha,"--config-sha256",configsha,"--test-only-fixture"]
        with offline_guard(),nf.offline_mapping(),mock.patch.object(sys,"argv",argv):
            observer=batch.ReadonlyObservation(rt.load_config(Path(config)));observer.start()
            try:
                rc=boot.main();observed=dict(flags=observer.flags(),counts=observer.counts.copy())
            finally:observer.close()
            write(Path(out).with_suffix(".observed.json"),observed)
            raise SystemExit(rc)
    if len(sys.argv)==5 and sys.argv[1]=="--bootstrap-child":
        raise SystemExit(child_bootstrap(*sys.argv[2:]))
    if len(sys.argv)==2 and sys.argv[1]=="--legacy-regressions":
        class RetainTmp:
            @pytest.fixture
            def tmp_path(self):return fresh("legacy-tmp-")
            @pytest.fixture(autouse=True)
            def no_egress(self):
                with offline_guard():yield
        raise SystemExit(pytest.main([str(SRC/"test_t626_component.py"),"-vv","--tb=short","-p","no:cacheprovider"],plugins=[RetainTmp()]))
    raise SystemExit(pytest.main([str(Path(__file__).resolve()),"-q","-p","no:cacheprovider"]))


def _t672_config(folder, key):
    path=folder/"synthetic-config.json"
    path.write_text(json.dumps({"signer_path":str(key), "origin":"synthetic-test-fixture"}))
    return SimpleNamespace(path=path, signer_path=key,
        readonly_extension_ledger_path=folder/"readonly-ledger.jsonl",
        extension_ledger_path=folder/"production-ledger.jsonl",
        readonly_wallet_lock_path=folder/"readonly.lock", wallet_lock_path=folder/"production.lock",
        final_level1_record_path=folder/"reserved-final.json", test_only_fixture=True)


def _early_readonly_args(config, folder):
    return SimpleNamespace(mode="readonly", config=config.path,
        evidence_manifest=folder/"evidence.json", journal=folder/"journal.jsonl",
        inputs=folder/"inputs.json", producer_journal=folder/"producer.jsonl",
        output=folder/"output.jsonl", extension_ledger=config.readonly_extension_ledger_path,
        wallet_lock=config.readonly_wallet_lock_path, final_level1_record=config.final_level1_record_path,
        cursor_policy=folder/"cursor.json", test_only_fixture=True)


def test_t672_main_samples_and_audits_key_before_first_external_material(tmp_path, monkeypatch, capsys):
    key=tmp_path/"synthetic-key-metadata-only"
    key.write_bytes(b"SYNTHETIC-NONSECRET-METADATA-ONLY"); key.chmod(0o600)
    alias=tmp_path/"synthetic-hardlink-alias"; os.link(key, alias)
    config=_t672_config(tmp_path,key); args=_early_readonly_args(config,tmp_path)
    monkeypatch.setattr(batch.argparse.ArgumentParser, "parse_args", lambda self: args)
    calls=[]
    def full_config_loader(_path):
        assert batch._C4_ACTIVE is not None and batch._C4_ACTIVE.key_identity is not None
        calls.append("full_config")
        return config
    monkeypatch.setattr(rt, "load_config", full_config_loader)
    def cursor_loader(*a, **kw):
        calls.append("load_cursor_policy")
        return ({}, "synthetic-policy-sha")
    def evidence_loader(*a, **kw):
        calls.append("load_evidence_bundle")
        return alias.read_bytes()
    monkeypatch.setattr(batch, "load_cursor_policy", cursor_loader)
    monkeypatch.setattr(rt, "load_evidence_bundle", evidence_loader)
    monkeypatch.setattr(batch.record_inputs, "load_inputs", lambda *a, **kw: calls.append("record_inputs.load_inputs"))
    rc=batch.main(); out=json.loads(capsys.readouterr().out)
    assert rc==2 and out["status"]=="BLOCKED"
    assert out["code"]=="C4_KEY_CONTENT_OPEN_FORBIDDEN"
    assert out["key_read"] is True and calls==["full_config", "load_cursor_policy", "load_evidence_bundle"]
    assert key.read_bytes()==b"SYNTHETIC-NONSECRET-METADATA-ONLY"
    assert sys.getprofile() is None and batch._C4_ACTIVE is None


def test_t672_main_invalid_key_metadata_stops_before_external_loaders(tmp_path, monkeypatch, capsys):
    valid=tmp_path/"synthetic-valid-key"; valid.write_bytes(b"SYNTHETIC-NONSECRET"); valid.chmod(0o600)
    absent=tmp_path/"MISSING-SYNTHETIC-KEY"
    symlink=tmp_path/"synthetic-key-link"; symlink.symlink_to(valid)
    directory=tmp_path/"synthetic-key-directory"; directory.mkdir(); directory.chmod(0o600)
    wrong_mode=tmp_path/"synthetic-key-wrong-mode"; wrong_mode.write_bytes(b"x"); wrong_mode.chmod(0o640)
    oversized=tmp_path/"synthetic-key-oversized"; oversized.write_bytes(b"x"*257); oversized.chmod(0o600)
    cases=[absent,symlink,directory,wrong_mode,oversized]
    for index,key in enumerate(cases):
        config=_t672_config(tmp_path,key); args=_early_readonly_args(config,tmp_path)
        monkeypatch.setattr(batch.argparse.ArgumentParser, "parse_args", lambda self, args=args: args)
        monkeypatch.setattr(rt, "load_config", lambda _path, config=config: config)
        calls=[]
        monkeypatch.setattr(batch, "load_cursor_policy", lambda *a, **kw: calls.append("cursor"))
        monkeypatch.setattr(rt, "load_evidence_bundle", lambda *a, **kw: calls.append("evidence"))
        monkeypatch.setattr(batch.record_inputs, "load_inputs", lambda *a, **kw: calls.append("inputs"))
        rc=batch.main(); out=json.loads(capsys.readouterr().out)
        assert rc==2 and out["readonly_readiness"]=="NOT_READY", (index,out)
        assert out["key_metadata"]["content_read"] is False
        assert calls==[] and sys.getprofile() is None and batch._C4_ACTIVE is None
    real_uid=os.geteuid()
    with monkeypatch.context() as m:
        m.setattr(os, "geteuid", lambda: real_uid+1)
        config=_t672_config(tmp_path,valid); args=_early_readonly_args(config,tmp_path)
        monkeypatch.setattr(batch.argparse.ArgumentParser, "parse_args", lambda self: args)
        monkeypatch.setattr(rt, "load_config", lambda _path: config)
        calls=[]
        monkeypatch.setattr(batch, "load_cursor_policy", lambda *a, **kw: calls.append("cursor"))
        monkeypatch.setattr(rt, "load_evidence_bundle", lambda *a, **kw: calls.append("evidence"))
        monkeypatch.setattr(batch.record_inputs, "load_inputs", lambda *a, **kw: calls.append("inputs"))
        rc=batch.main(); out=json.loads(capsys.readouterr().out)
        assert rc==2 and out["readonly_readiness"]=="NOT_READY"
        assert out["key_metadata"]["content_read"] is False and calls==[]
        assert sys.getprofile() is None and batch._C4_ACTIVE is None


def test_t672_alias_audit_controls_and_metadata_rejections(tmp_path, monkeypatch):
    key=tmp_path/"synthetic-key"; key.write_bytes(b"SYNTHETIC-NONSECRET-METADATA-ONLY"); key.chmod(0o600)
    hard=tmp_path/"synthetic-hardlink"; sym=tmp_path/"synthetic-symlink"; other=tmp_path/"synthetic-distinct-file"
    replacement=tmp_path/"synthetic-replacement-key-inode"
    os.link(key,hard); sym.symlink_to(key); other.write_bytes(b"ordinary")
    replacement.write_bytes(b"SYNTHETIC-REPLACEMENT"); replacement.chmod(0o600)
    observer=batch.ReadonlyObservation(_t672_config(tmp_path,key)); observer.start()
    try:
        assert observer.key_identity is not None
        assert other.read_bytes()==b"ordinary"
        original_identity=observer.key_identity
        for alias in (key,hard,sym):
            with pytest.raises(batch.BatchFailure, match="C4_KEY_CONTENT_OPEN_FORBIDDEN"):
                alias.read_bytes()
        assert observer.counts["key_read"]==3
        moved=tmp_path/"retained-synthetic-original-key-inode"; os.rename(key,moved); os.rename(replacement,key)
        with pytest.raises(batch.BatchFailure, match="C4_KEY_METADATA_CHANGED"):
            observer.prepare({})
        assert observer.key_identity==original_identity and observer.metadata["valid"] is False
        with pytest.raises(batch.BatchFailure, match="C4_KEY_CONTENT_OPEN_FORBIDDEN"):
            hard.read_bytes()
        assert observer.counts["key_read"]==4
    finally: observer.close()
    assert sys.getprofile() is None and batch._C4_ACTIVE is None

    absent=tmp_path/"missing-key"
    symlink=tmp_path/"key-link"; symlink.symlink_to(key)
    directory=tmp_path/"key-directory"; directory.mkdir(); directory.chmod(0o600)
    wrong_mode=tmp_path/"wrong-mode"; wrong_mode.write_bytes(b"x"); wrong_mode.chmod(0o640)
    oversized=tmp_path/"oversized"; oversized.write_bytes(b"x"*257); oversized.chmod(0o600)
    for path in (absent,symlink,directory,wrong_mode,oversized):
        observer=batch.ReadonlyObservation(_t672_config(tmp_path,path))
        with pytest.raises(batch.BatchFailure, match="C4_KEY_METADATA_NOT_READY"):
            observer.start()
        assert observer.key_identity is None and observer.metadata["valid"] is False
        observer.close()
    real_uid=os.geteuid()
    with monkeypatch.context() as m:
        m.setattr(os, "geteuid", lambda: real_uid+1)
        observer=batch.ReadonlyObservation(_t672_config(tmp_path,key))
        with pytest.raises(batch.BatchFailure, match="C4_KEY_METADATA_NOT_READY"):
            observer.start()
        assert observer.metadata["valid"] is False and observer.key_identity is None
