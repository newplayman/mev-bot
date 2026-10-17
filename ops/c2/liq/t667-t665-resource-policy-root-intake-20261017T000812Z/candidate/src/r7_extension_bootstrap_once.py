"""Genesis-only extension creation. Never a sender, native initializer, or batch fallback.

Formal records use a separate namespace and bind the existing evidence source
protocol. Specialist review is our code/config/argv review duty, not a new
user authorization or paste gate. T639 is a T2 self-check opinion only; the
original R7 remains the authority and no final sender ACCEPT is consumed here.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import stat
import hashlib
import zlib
from pathlib import Path

import arb_runtime_adapter as runtime

SCHEMA = "t638-genesis-only-record/v1"
SCOPE = "T638_ARB_EXTENSION_GENESIS_ONLY"
T2_OPINION_SHA = "c90cb4f0c007fa2a07b2a1086ec80ef28b2e9744d20b297524f47471251c54e8"


def consume_t2_opinion(ref):
    # Immutable opinion provenance, never a new user grant or human paste gate.
    if (not isinstance(ref, dict) or set(ref) != {"path", "sha256"}
            or ref.get("sha256") != T2_OPINION_SHA
            or not isinstance(ref.get("path"), str) or not Path(ref["path"]).is_absolute()):
        raise runtime.GateFailure("T2_SELF_CHECK_OPINION_REFERENCE_INVALID")
    runtime.read_regular(ref["path"], expected_sha256=T2_OPINION_SHA)
    return {"classification": "T2_SELF_CHECK_OPINION_NOT_NEW_USER_AUTHORIZATION",
            "sha256": T2_OPINION_SHA, "authority": "ORIGINAL_R7_7d_16ef_POSTS"}

PERMISSIONS = ["CREATE_ARB_EXTENSION_GENESIS"]
LINUX_ART_MIRROR = Path("/home/ubuntu/ohio_research/liq-art-readonly.git")
T648_SHA = "5638b01fc0c5d7bfe547abfb1e9ce30d2d2510afb02217659b79a832905a22e3"
MIRROR_CONFIG = b"[core]\n\trepositoryformatversion = 0\n\tbare = true\n"
MIRROR_HEAD = b"ref: refs/heads/UNUSED-NO-REF-TRUST\n"
MAX_ART_OBJECT = 2 * 1024 * 1024


def _sha_value(value, length=64):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def reviewed_mirror_path(value, *, fixture):
    if not isinstance(value, str):
        raise runtime.GateFailure("TRUSTED_ART_REPOSITORY_INVALID")
    repo = Path(value)
    if not repo.is_absolute() or ".." in repo.parts or str(repo) != value:
        raise runtime.GateFailure("TRUSTED_ART_REPOSITORY_INVALID")
    if fixture:
        try: repo.relative_to(runtime.ac.OUT.resolve())
        except ValueError: raise runtime.GateFailure("FIXTURE_MIRROR_OUTSIDE_CANDIDATE") from None
    elif repo != LINUX_ART_MIRROR:
        raise runtime.GateFailure("UNREVIEWED_LINUX_MIRROR_PATH")
    return repo


def load_review_trust(config, path, expected_sha256, expected_config_sha256, *, fixture=False):
    """Trust root is the T1-reviewed exact CLI hashes, never the untrusted record.

    This component ships no production approved pin. A DRAFT/COMPONENT policy is
    rejected; fixture policies cannot be interpreted as real full-sender review.
    No policy hash is embedded back into config/source (avoids a hash cycle).
    """
    if (fixture != config.test_only_fixture or not _sha_value(expected_sha256)
            or not _sha_value(expected_config_sha256)
            or config.config_sha256 != expected_config_sha256):
        raise runtime.GateFailure("TRUSTED_CLI_CONFIG_AND_POLICY_ANCHORS_REQUIRED")
    _, raw = runtime.read_regular(path, expected_sha256=expected_sha256)
    doc = runtime._json_bytes(raw, "REVIEW_TRUST_POLICY_INVALID")
    stage = "MOCK_FINAL_SENDER_CODE_REVIEW_FIXTURE" if fixture else "FINAL_SENDER_CODE_REVIEWED"
    if (doc.get("schema") != "t650-reviewed-genesis-trust/v1" or doc.get("stage") != stage
            or doc.get("test_only_fixture") is not fixture
            or doc.get("funds_authorization") is not False
            or doc.get("config_sha256") != expected_config_sha256
            or doc.get("candidate_sha256") != runtime.candidate_digest()
            or doc.get("bootstrap_code_sha256") != runtime.sha256(Path(__file__).read_bytes())
            or doc.get("r7_text_sha256") != runtime.R7_USER_AUTH_SHA256
            or doc.get("t2_opinion_sha256") != T2_OPINION_SHA
            or doc.get("dependency_order_sha256") != T648_SHA):
        raise runtime.GateFailure("NOT_PRODUCTION_INIT_READY_FINAL_SENDER_CODE_REVIEW_REQUIRED")
    frozen = {k: doc.get(k) for k in ("candidate_sha256", "bootstrap_code_sha256", "config_sha256",
              "native_sha256", "history_sha256", "r7_text_sha256", "t2_opinion_sha256", "dependency_order_sha256")}
    if frozen["native_sha256"] != NATIVE_SHA or not _sha_value(frozen["history_sha256"]):
        raise runtime.GateFailure("FINAL_SENDER_NATIVE_HISTORY_BINDING_INVALID")
    refs = doc.get("dependency_records")
    if not isinstance(refs, dict) or set(refs) != {"final_sender_freeze", "independent_full_sender_review", "t1_full_code_a_review"}:
        raise runtime.GateFailure("SINGLE_GENESIS_DEPENDENCY_RECORDS_REQUIRED")
    loaded = {}
    for name in ("final_sender_freeze", "independent_full_sender_review", "t1_full_code_a_review"):
        entry, digest = reference(refs[name])
        decision = ("MOCK_" if fixture else "") + {
            "final_sender_freeze": "FINAL_SENDER_FROZEN",
            "independent_full_sender_review": "ACCEPT_FULL_SENDER_CODE",
            "t1_full_code_a_review": "ACCEPT_FULL_CODE_A"}[name]
        if (entry.get("schema") != "t650-single-genesis-code-dependency/v1" or entry.get("type") != name
                or entry.get("bindings") != frozen or entry.get("decision") != decision
                or entry.get("test_only_fixture") is not fixture
                or entry.get("funds_authorization") is not False
                or entry.get("origin") != ("synthetic-test-fixture" if fixture else "primary")):
            raise runtime.GateFailure("SINGLE_GENESIS_WRONG_STAGE_OR_OLD_DIGEST")
        if name == "final_sender_freeze":
            expected_tax = "SYNTHETIC_NOT_REAL_TAX_FIX" if fixture else "FINAL_SENDER_INCLUDING_REAL_TAX_IMPLEMENTATION"
            if entry.get("tax_integration") != expected_tax:
                raise runtime.GateFailure("FINAL_SENDER_TAX_INTEGRATION_NOT_FROZEN")
        else:
            if (not entry.get("author_id") or not entry.get("reviewer_id")
                    or entry["author_id"] == entry["reviewer_id"]
                    or entry.get("final_sender_freeze_sha256") != loaded["final_sender_freeze"][1]):
                raise runtime.GateFailure("FINAL_SENDER_NONAUTHOR_A_REVIEW_BINDING_INVALID")
            if name == "t1_full_code_a_review" and entry.get("independent_review_sha256") != loaded["independent_full_sender_review"][1]:
                raise runtime.GateFailure("T1_CODE_A_REVIEW_ORDER_INVALID")
        loaded[name] = (entry, digest)
    art = doc.get("art")
    if (not isinstance(art, dict) or set(art) != {"repository", "commit", "relative_path", "sha256", "closure_manifest", "uid"}
            or not _sha_value(art.get("commit"), 40) or not _sha_value(art.get("sha256"))
            or type(art.get("uid")) is not int or art["uid"] < 0
            or not isinstance(art.get("relative_path"), str) or not art["relative_path"]
            or len(Path(art["relative_path"]).parts) > 16 or Path(art["relative_path"]).is_absolute()
            or ".." in Path(art["relative_path"]).parts):
        raise runtime.GateFailure("TRUSTED_ART_BINDING_INVALID")
    reviewed_mirror_path(art["repository"], fixture=fixture)
    return {"document": doc, "path": str(path), "sha256": expected_sha256,
            "bindings": frozen, "fixture": fixture, "dependency_hashes": {n: v[1] for n, v in loaded.items()}}


def _mirror_file(path, *, uid, expected=None):
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o444):
        raise runtime.GateFailure("ART_MIRROR_FILE_METADATA_INVALID")
    _, raw = runtime.read_regular(path, expected_sha256=expected, max_bytes=MAX_ART_OBJECT)
    return raw


def verify_genesis_art(ref, specialist_ref, *, trust=None):
    if trust is None:
        raise runtime.GateFailure("GENESIS_FORMAL_ART_SOURCE_REQUIRED")
    art = trust["document"]["art"]
    expected = {k: art[k] for k in ("repository", "commit", "relative_path", "sha256")}
    if ref != expected or specialist_ref.get("sha256") != art["sha256"]:
        raise runtime.GateFailure("UNTRUSTED_RECORD_CANNOT_SELECT_ART_IDENTITY")
    manifest, _ = reference(art["closure_manifest"])
    if (manifest.get("schema") != "t650-selective-art-object-closure/v1"
            or manifest.get("commit") != art["commit"] or manifest.get("record_path") != art["relative_path"]
            or manifest.get("record_sha256") != art["sha256"]
            or manifest.get("test_only_fixture") is not trust["fixture"]):
        raise runtime.GateFailure("ART_OBJECT_CLOSURE_BINDING_INVALID")
    specs = manifest.get("objects")
    if not isinstance(specs, list) or not 1 <= len(specs) <= 64:
        raise runtime.GateFailure("ART_OBJECT_CLOSURE_REQUIRED")
    repo = Path(art["repository"]); uid = art["uid"]
    # Pin every path component, not only the final .git directory.
    fds=[];identities=[]
    try:
        parent_fd=os.open(repo.anchor,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        fds.append(parent_fd)
        current=Path(repo.anchor)
        for part in repo.parts[1:]:
            parent_fd=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent_fd)
            fds.append(parent_fd);current=current/part;st=os.fstat(parent_fd)
            identities.append((current,(st.st_dev,st.st_ino)))
        root_stat=os.fstat(fds[-1])
        if root_stat.st_uid!=uid or stat.S_IMODE(root_stat.st_mode)!=0o555:
            raise runtime.GateFailure("ART_MIRROR_DIRECTORY_METADATA_INVALID")
        expected_files={"config","HEAD"};objects={}
        for spec in specs:
            oid=spec.get("oid")
            if (not _sha_value(oid,40) or oid in objects or spec.get("type") not in ("commit","tree","blob")
                    or type(spec.get("size")) is not int or not 0<=spec["size"]<=MAX_ART_OBJECT
                    or not _sha_value(spec.get("compressed_sha256")) or not _sha_value(spec.get("raw_sha256"))):
                raise runtime.GateFailure("ART_OBJECT_SPEC_INVALID")
            relative="objects/"+oid[:2]+"/"+oid[2:];expected_files.add(relative)
            compressed=_mirror_file(repo/relative,uid=uid,expected=spec.get("compressed_sha256"))
            dec=zlib.decompressobj();raw=dec.decompress(compressed,MAX_ART_OBJECT+1)
            if len(raw)>MAX_ART_OBJECT or not dec.eof or dec.unused_data or dec.unconsumed_tail:
                raise runtime.GateFailure("ART_OBJECT_DECOMPRESSION_INVALID")
            header,sep,body=raw.partition(b"\x00")
            if (not sep or header!=(spec["type"]+" "+str(spec["size"])).encode()
                    or len(body)!=spec["size"] or hashlib.sha1(raw).hexdigest()!=oid
                    or runtime.sha256(raw)!=spec.get("raw_sha256")):
                raise runtime.GateFailure("ART_OBJECT_IDENTITY_MISMATCH")
            objects[oid]=(spec["type"],body)
        # Reject alternate stores, packs, grafts, replace refs, hooks and unknown files.
        inventory=set();stack=[repo];directories=set()
        allowed_dirs={"objects","refs"}|{str(Path(name).parent) for name in expected_files if "/" in name}
        while stack:
            directory=stack.pop();st=directory.lstat()
            if directory!=repo:
                relative=str(directory.relative_to(repo));directories.add(relative)
                if relative not in allowed_dirs or len(directories)>66:
                    raise runtime.GateFailure("ART_MIRROR_UNLISTED_DIRECTORY")
            if not stat.S_ISDIR(st.st_mode) or stat.S_IMODE(st.st_mode)!=0o555 or st.st_uid!=uid:
                raise runtime.GateFailure("ART_MIRROR_DIRECTORY_METADATA_INVALID")
            for path in directory.iterdir():
                st=path.lstat()
                if stat.S_ISLNK(st.st_mode):raise runtime.GateFailure("ART_MIRROR_SYMLINK_REJECTED")
                if stat.S_ISDIR(st.st_mode):stack.append(path)
                elif stat.S_ISREG(st.st_mode):inventory.add(str(path.relative_to(repo)))
                else:raise runtime.GateFailure("ART_MIRROR_SPECIAL_FILE_REJECTED")
        if inventory!=expected_files:
            raise runtime.GateFailure("ART_MIRROR_ALTERNATE_REPLACE_OR_UNLISTED_FILE")
        if _mirror_file(repo/"config",uid=uid)!=MIRROR_CONFIG or _mirror_file(repo/"HEAD",uid=uid)!=MIRROR_HEAD:
            raise runtime.GateFailure("ART_MIRROR_CONFIG_NOT_CANONICAL")
        kind,commit=objects.get(art["commit"],(None,b""))
        if kind!="commit":raise runtime.GateFailure("ART_FIXED_COMMIT_MISSING")
        match=re.match(rb"tree ([0-9a-f]{40})\n",commit)
        if match is None:raise runtime.GateFailure("ART_COMMIT_TREE_INVALID")
        oid=match[1].decode()
        for index,part in enumerate(Path(art["relative_path"]).parts):
            kind,body=objects.get(oid,(None,b""))
            if kind!="tree":raise runtime.GateFailure("ART_SELECTED_TREE_MISSING")
            entries={};offset=0
            while offset<len(body):
                end=body.find(b"\x00",offset)
                if end<0 or end+21>len(body):raise runtime.GateFailure("ART_TREE_INVALID")
                mode,name=body[offset:end].split(b" ",1);target=body[end+1:end+21].hex();offset=end+21
                if name in entries:raise runtime.GateFailure("ART_TREE_INVALID")
                entries[name]=(mode,target)
            mode,oid=entries.get(part.encode(),(None,None))
            last=index==len(Path(art["relative_path"]).parts)-1
            if mode not in ((b"100644",) if last else (b"40000",)):
                raise runtime.GateFailure("ART_SELECTED_PATH_MISMATCH")
        kind,blob=objects.get(oid,(None,b""))
        if kind!="blob" or runtime.sha256(blob)!=art["sha256"]:
            raise runtime.GateFailure("ART_SELECTED_BLOB_SHA_MISMATCH")
        _,source=runtime.read_regular(specialist_ref["path"],expected_sha256=art["sha256"])
        if source!=blob:raise runtime.GateFailure("ART_COMMITTED_BYTES_MISMATCH")
        # Local only; no HEAD/ref resolution, no lazy fetch, config includes, replacement or pager.
        env={"PATH":"/usr/bin:/bin","LC_ALL":"C","GIT_CONFIG_NOSYSTEM":"1",
             "GIT_CONFIG_GLOBAL":os.devnull,"GIT_NO_REPLACE_OBJECTS":"1","GIT_NO_LAZY_FETCH":"1","GIT_TERMINAL_PROMPT":"0"}
        shown=subprocess.run(["/usr/bin/git","--no-pager","--no-replace-objects","--git-dir="+str(repo),
                              "show",art["commit"]+":"+art["relative_path"]],env=env,capture_output=True,timeout=8,check=False)
        if shown.returncode!=0 or shown.stdout!=blob:
            raise runtime.GateFailure("ART_GIT_SHOW_FIXED_OBJECT_MISMATCH")
        for path,identity in identities:
            st=path.lstat()
            if not stat.S_ISDIR(st.st_mode) or (st.st_dev,st.st_ino)!=identity:
                raise runtime.GateFailure("ART_MIRROR_PATH_CHANGED")
        return {"commit":art["commit"],"record_path":art["relative_path"],"blob_sha256":art["sha256"],
                "object_count":len(objects),"git_show_sha256":runtime.sha256(shown.stdout),
                "mirror_status":"FIXTURE_ONLY" if trust["fixture"] else "VERIFIED_LOCAL_READONLY_MIRROR"}
    except (OSError,ValueError,zlib.error,subprocess.TimeoutExpired):
        raise runtime.GateFailure("ART_MIRROR_MISSING_OR_INVALID_NO_RETRY") from None
    finally:
        for fd in reversed(fds):os.close(fd)

NATIVE_SHA = "b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a"
EVIDENCE = ("independent_review", "host_config_approval",
            "arb_ledger_extension_approval", "user_batch_authorization")


def identity(path, *, directory=False):
    st = Path(path).lstat()
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise runtime.GateFailure("GENESIS_EXISTING_PATH_TYPE_INVALID")
    return [st.st_dev, st.st_ino]


def reference(ref):
    if (not isinstance(ref, dict) or set(ref) != {"path", "sha256"}
            or not isinstance(ref["path"], str) or not Path(ref["path"]).is_absolute()):
        raise runtime.GateFailure("GENESIS_SOURCE_REFERENCE_INVALID")
    _, raw = runtime.read_regular(ref["path"], expected_sha256=ref["sha256"])
    return runtime._json_bytes(raw, "GENESIS_SOURCE_JSON_INVALID"), runtime.sha256(raw)


def bindings(config, native, attempts):
    return {"candidate_sha256": runtime.candidate_digest(),
            "bootstrap_code_sha256": runtime.sha256(Path(__file__).read_bytes()),
            "batch_code_sha256": runtime.sha256(Path(__file__).with_name("r7_batch.py").read_bytes()),
            "config_sha256": config.config_sha256,
            "native_sha256": native.source_sha256, "native_events": native.source_events,
            "next_nonce": native.next_nonce, "history_sha256": attempts["sha256"],
            "native_schema": runtime.ac.NATIVE_WEI.LEDGER_SCHEMA,
            "extension_schema": runtime.EXT_SCHEMA, "r7_text_sha256": runtime.R7_USER_AUTH_SHA256,
            "t2_self_check_opinion_sha256": T2_OPINION_SHA,
            "owner": config.owner, "contract": config.contract, "chain_id": config.chain_id,
            "window_start_utc": runtime.AUTH_START_UTC, "window_end_utc": runtime.AUTH_END_UTC,
            "stop_at_utc": runtime.BATCH_STOP_UTC,
            "extension_path": str(config.extension_ledger_path),
            "extension_parent_dev_inode": identity(config.extension_ledger_path.parent, directory=True),
            "wallet_lock_path": str(config.wallet_lock_path),
            "wallet_lock_dev_inode": identity(config.wallet_lock_path)}


def load_genesis_authority(path, config, native, attempts, *, fixture=False, trust=None):
    if trust is None:
        raise runtime.GateFailure("COMPONENT_ONLY_NOT_PRODUCTION_INIT_READY")
    if (trust["bindings"]["candidate_sha256"] != runtime.candidate_digest()
            or trust["bindings"]["config_sha256"] != config.config_sha256
            or trust["bindings"]["native_sha256"] != native.source_sha256
            or trust["bindings"]["history_sha256"] != attempts["sha256"]):
        raise runtime.GateFailure("FINAL_SENDER_DIGEST_CONFIG_NATIVE_HISTORY_CHANGED")
    _, raw = runtime.read_regular(path)
    record = runtime._json_bytes(raw, "GENESIS_RECORD_JSON_INVALID")
    expected = bindings(config, native, attempts)
    is_fixture = record.get("test_only_fixture") is True
    if fixture != config.test_only_fixture or fixture != is_fixture:
        raise runtime.GateFailure("GENESIS_FIXTURE_AUTHORITY_MISMATCH")
    if (record.get("schema") != SCHEMA or record.get("scope") != SCOPE
            or record.get("decision") != ("MOCK_ACCEPT_GENESIS_ONLY" if fixture else "ACCEPT_GENESIS_ONLY")
            or record.get("permissions") != PERMISSIONS or record.get("bindings") != expected
            or record.get("origin") != ("synthetic-test-fixture" if fixture else "primary")
            or record.get("author_id") == record.get("reviewer_id")
            or not isinstance(record.get("author_id"), str) or not record["author_id"]
            or not isinstance(record.get("reviewer_id"), str) or not record["reviewer_id"]):
        raise runtime.GateFailure("GENESIS_SPECIALIST_RECORD_BINDING_INVALID")
    # No send/live/key capability is accepted, even as an extra flag.
    allowed = {"schema", "scope", "decision", "permissions", "bindings", "origin",
               "test_only_fixture", "author_id", "reviewer_id", "evidence",
               "specialist_source", "t2_self_check_opinion", "art_source"}
    if set(record) != allowed or set(record.get("evidence", {})) != set(EVIDENCE):
        raise runtime.GateFailure("GENESIS_RECORD_FIELDS_INVALID")
    verify_genesis_art(record["art_source"], record["specialist_source"], trust=trust)
    now, _ = runtime._parse_utc_now()
    runtime._check_window(now)
    docs, hashes = {}, {}
    for name in EVIDENCE:
        doc, sha = reference(record["evidence"][name])
        if (doc.get("test_only_fixture") is True) != fixture:
            raise runtime.GateFailure("GENESIS_EVIDENCE_FIXTURE_MIXED")
        runtime._validate_evidence_doc(name, doc, digest=expected["candidate_sha256"],
                                       config=config, now_utc=now, allow_fixture=fixture)
        docs[name], hashes[name] = doc, sha
    specialist, specialist_sha = reference(record["specialist_source"])
    review = docs["independent_review"]
    if (specialist.get("schema") != "t434-source-artifact/v1"
            or specialist.get("type") != "independent_review"
            or specialist.get("candidate_sha256") != expected["candidate_sha256"]
            or not specialist.get("source_id")
            or specialist.get("fields") != {
                "reviewer_id": record["reviewer_id"], "author_id": record["author_id"],
                "reviewed_candidate_sha256": expected["candidate_sha256"],
                "genesis_only_bindings": expected, "genesis_only_permissions": PERMISSIONS,
                "genesis_only_decision": record["decision"]}
            or review.get("author_id") != record["author_id"]
            or review.get("reviewer_id") != record["reviewer_id"]
            or record["specialist_source"] not in review.get("source_files", [])):
        raise runtime.GateFailure("GENESIS_SPECIALIST_SOURCE_INVALID")
    consume_t2_opinion(record["t2_self_check_opinion"])
    # The original user_batch_authorization verifier above checks the original
    # R7 source SHA. No invented paste-observation schema or additional human
    # text is required. Final funding ACCEPT remains sender-only.
    bundle = runtime.EvidenceBundle(Path(path), runtime.sha256(raw), expected["candidate_sha256"],
        config.config_sha256, docs, hashes, runtime.DAY_CAP_WEI, runtime.ROLLBACK_CAP_WEI)
    runtime._validate_approval_matches_ledger(bundle, native, config)
    return bundle


def native_source(config):
    events, native, attempts = runtime.verify_native_ledger(config.native_ledger_path,
        expected_owner=config.owner, attempt_history_path=config.attempt_history_path)
    if (native.source_sha256 != NATIVE_SHA or len(events) != 11 or native.next_nonce != 320
            or native.pending or native.unknown or native.stopped):
        raise runtime.GateFailure("GENESIS_NATIVE_BASELINE_OR_TERMINAL_INVALID")
    return native, attempts


def bootstrap_once(config_path, record_path, *, fixture=False, audit_dir=None,
                   review_trust_policy=None, review_trust_policy_sha256=None, config_sha256=None):
    config = runtime.load_config(config_path)
    if config.test_only_fixture != fixture:
        raise runtime.GateFailure("GENESIS_FIXTURE_CONFIG_MISMATCH")
    trust = load_review_trust(config, review_trust_policy, review_trust_policy_sha256,
                              config_sha256, fixture=fixture)
    if (config.owner != runtime.ac.EOA
            or config.contract != runtime.to_checksum_address(runtime.ac.CONTRACT)):
        raise runtime.GateFailure("GENESIS_R7_ACCOUNT_IDENTITY_MISMATCH")
    runtime.check_stop_sentinels(config.stop_sentinels)
    native, attempts = native_source(config)
    bundle = load_genesis_authority(record_path, config, native, attempts, fixture=fixture, trust=trust)
    original = bindings(config, native, attempts)
    # Approved parent and lock must already exist. Neither is ever created here.
    parent_fd = os.open(config.extension_ledger_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with runtime.WalletLock(config.wallet_lock_path) as lock:
            if list((os.fstat(lock.fd).st_dev, os.fstat(lock.fd).st_ino)) != original["wallet_lock_dev_inode"]:
                raise runtime.GateFailure("GENESIS_WALLET_LOCK_CHANGED")
            rpc = runtime.JsonRpcReadOnlyAdapter(config.rpc_url, audit_dir=audit_dir,
                post=runtime.loopback_post if fixture else None)
            chain = runtime._rpc_int(rpc.call("eth_chainId", []), "GENESIS_CHAIN_ID_INVALID")
            latest = runtime._rpc_int(rpc.call("eth_getTransactionCount", [config.owner, "latest"]), "GENESIS_NONCE_INVALID")
            pending = runtime._rpc_int(rpc.call("eth_getTransactionCount", [config.owner, "pending"]), "GENESIS_NONCE_INVALID")
            if chain != config.chain_id or latest != pending or latest != native.next_nonce or latest != 320:
                raise runtime.GateFailure("GENESIS_CHAIN_OR_NONCE_MISMATCH")
            code = rpc.call("eth_getCode", [config.contract, "latest"])
            if (not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", code)
                    or runtime.sha256(bytes.fromhex(code[2:])) != config.runtime_sha256):
                raise runtime.GateFailure("GENESIS_RUNTIME_IDENTITY_MISMATCH")
            owner_selector = "0x" + runtime.keccak(text="owner()")[:4].hex()
            owner_word = rpc.call("eth_call", [{"to": config.contract, "data": owner_selector}, "latest"])
            if (not isinstance(owner_word, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", owner_word)
                    or int(owner_word, 16) != int(config.owner, 16)):
                raise runtime.GateFailure("GENESIS_OWNER_IDENTITY_MISMATCH")
            current = runtime.load_config(config_path)
            new_native, new_attempts = native_source(current)
            trust_now = load_review_trust(current, review_trust_policy, review_trust_policy_sha256,
                                          config_sha256, fixture=fixture)
            refreshed = load_genesis_authority(record_path, current, new_native, new_attempts, fixture=fixture, trust=trust_now)
            if (bindings(current, new_native, new_attempts) != original
                    or refreshed.manifest_sha256 != bundle.manifest_sha256
                    or refreshed.document_hashes != bundle.document_hashes
                    or [os.fstat(parent_fd).st_dev, os.fstat(parent_fd).st_ino] != original["extension_parent_dev_inode"]):
                raise runtime.GateFailure("GENESIS_SOURCE_CHANGED_UNDER_LOCK")
            runtime._check_window(runtime._parse_utc_now()[0])
            runtime.check_stop_sentinels(current.stop_sentinels)
            # Formal initializer, including fixture tests: never bypass its schema gate.
            event = runtime.ArbExtensionLedger(current.extension_ledger_path).initialize(
                config=current, native_state=new_native, attempts=new_attempts,
                lock=lock, bundle=refreshed, test_only_fixture=False)
            os.fsync(parent_fd)
            try:
                final_config = runtime.load_config(config_path)
                final_native, final_attempts = native_source(final_config)
                final_bundle = load_genesis_authority(record_path, final_config,
                    final_native, final_attempts, fixture=fixture, trust=load_review_trust(
                    final_config, review_trust_policy, review_trust_policy_sha256, config_sha256, fixture=fixture))
                if (bindings(final_config, final_native, final_attempts) != original
                        or final_bundle.manifest_sha256 != bundle.manifest_sha256
                        or final_bundle.document_hashes != bundle.document_hashes):
                    raise runtime.GateFailure("GENESIS_SOURCE_CHANGED_AFTER_CREATE")
                runtime._check_window(runtime._parse_utc_now()[0])
                runtime.check_stop_sentinels(final_config.stop_sentinels)
            except (runtime.GateFailure, OSError):
                # Preserve the newly-created artifact and all evidence. No retry,
                # deletion, native rebuild or false successful authorization.
                raise runtime.GateFailure("GENESIS_CREATED_POSTCHECK_FAILED_RETAIN_ARTIFACT") from None
            return {"status": "RO_SYNTHETIC_GENESIS" if fixture else "GENESIS_ONLY_CREATED",
                    "production_copy": "NOT_AVAILABLE" if fixture else "NOT_ASSERTED",
                    "event_sha256": event["event_sha256"], "native_sha256": native.source_sha256,
                    "next_nonce": native.next_nonce, "key_reads": 0, "sign_calls": 0, "submit_calls": 0,
                    "funds_review": "NOT_AUTHORIZED_BY_GENESIS_RECORD",
                    "t2_self_check_opinion_sha256": T2_OPINION_SHA,
                    "authority": "ORIGINAL_R7_7d_16ef_POSTS_NOT_T639"}
    finally:
        os.close(parent_fd)


def main():
    parser = argparse.ArgumentParser(description="Create one arb extension genesis; no live/send mode")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--genesis-review-record", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--review-trust-policy", required=True, type=Path)
    parser.add_argument("--review-trust-policy-sha256", required=True)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--test-only-fixture", action="store_true")
    args = parser.parse_args()
    try:
        # Reserve a unique audit before any mutation. Failed runs retain this file.
        with args.output.open("xb") as stream:
            try:
                result = bootstrap_once(args.config, args.genesis_review_record,
                                        fixture=args.test_only_fixture, audit_dir=args.output.parent,
                                        review_trust_policy=args.review_trust_policy,
                                        review_trust_policy_sha256=args.review_trust_policy_sha256,
                                        config_sha256=args.config_sha256)
            except (runtime.GateFailure, OSError) as exc:
                result = {"status": "BLOCKED", "code": getattr(exc, "code", "GENESIS_IO_FAILURE"),
                          "key_reads": 0, "sign_calls": 0, "submit_calls": 0}
                stream.write(runtime.canonical_json(result) + b"\n")
                stream.flush(); os.fsync(stream.fileno())
                print(json.dumps(result, sort_keys=True))
                return 2
            stream.write(runtime.canonical_json(result) + b"\n")
            stream.flush(); os.fsync(stream.fileno())
        print(json.dumps(result, sort_keys=True))
        return 0
    except OSError:
        print(json.dumps({"status": "BLOCKED", "code": "GENESIS_OUTPUT_IO_FAILURE"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
