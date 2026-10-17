#!/usr/bin/env python3
"""T677 fixed-package receiver. Reads exactly the package bytes from stdin."""
import hashlib, io, os, stat, sys, tarfile

ARCHIVE_BYTES = 280515
ARCHIVE_SHA256 = "5df70b637fc3e6fe83dd87af6dcb1a6579fb084ae18fcae027013ebf6bff2dbf"
EXPANDED_LIMIT = 2_000_000
PARENT = "/home/ubuntu/ohio_research"
BASE_NAME = "t677-cursor-perf-20261017T003438Z"
MEMBERS = {'bundle/ARGV-DRAFT.json': {'bytes': 1264, 'sha256': '7f7875673593b7d6ba8d1db9e0566d4c25806c1c23aa59061dba48db42a2a687'}, 'bundle/INPUT-SOURCE-EVIDENCE.json': {'bytes': 989, 'sha256': 'eda7beda51dda9df0eb656ba743d64d1e67f34d9a31df3e24c35c5b74553e97c'}, 'bundle/NINE-PINS-T665.json': {'bytes': 2076, 'sha256': '2aa2754099718ed5688bf68bed0ab79f6fd8e5952eb846221559bd8460ecfa02'}, 'bundle/PACKAGE-MANIFEST.json': {'bytes': 10193, 'sha256': '43c74a685ae9bed8700314dea6e1c370835c5c7c0514915fcd0f663d4a20d040'}, 'bundle/T672-SOURCE-MANIFEST.json': {'bytes': 15998, 'sha256': '31080e52bad7b243ed7116ed7745d8ac081fa09cd14d2a1f30bd6d934c1880bf'}, 'bundle/perf-config.json': {'bytes': 1394, 'sha256': 'cc2239c9a5dc5f270cca7d16294b907b38bef8ae8ad3efe8dd48682bc61d9572'}, 'bundle/perf-cursor-policy.json': {'bytes': 617, 'sha256': '53dbd40f30f092f10885c14cccae515b56f85ea9fd49288cdfaa65041551871d'}, 'bundle/perf_cursor.py': {'bytes': 6430, 'sha256': 'c38762bd78cc55b0f8e3f045e28fa6ab8d7507c62842548e6f52a060691b8a78'}, 'bundle/src/arb_candidate.py': {'bytes': 55367, 'sha256': '853612ccf980ac6c40857d7c963342c98167a7fa7cd7b310468f222650226509'}, 'bundle/src/arb_runtime_adapter.py': {'bytes': 127310, 'sha256': '9072762dbb1c36f254f6d92208b82e96d8858175c4b92cfef8d3ef5dd0fba8bf'}, 'bundle/src/base/create_entrypoint-audited-reference.py': {'bytes': 45076, 'sha256': 'ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b'}, 'bundle/src/base/early_smoke.py': {'bytes': 70090, 'sha256': '9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd'}, 'bundle/src/base/head_gate.py': {'bytes': 10652, 'sha256': '5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac'}, 'bundle/src/base/native_wei.py': {'bytes': 39928, 'sha256': '62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59'}, 'bundle/src/base/r2_sender.py': {'bytes': 25026, 'sha256': '98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262'}, 'bundle/src/base/runtime.bin': {'bytes': 14231, 'sha256': 'adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4'}, 'bundle/src/create_entrypoint.py': {'bytes': 45076, 'sha256': 'ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b'}, 'bundle/src/frozen_bridge.py': {'bytes': 30699, 'sha256': 'd8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9'}, 'bundle/src/frozen_bridge_binding.py': {'bytes': 13099, 'sha256': 'dbe0452de71e0df3e2f1a8a4a460bd9752cbc721ddc8ecc64e1f7805aad02b7c'}, 'bundle/src/head_gate.py': {'bytes': 10652, 'sha256': '5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac'}, 'bundle/src/initcode.bin': {'bytes': 14533, 'sha256': '789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d'}, 'bundle/src/native_ledger_rebuild.py': {'bytes': 19312, 'sha256': '8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8'}, 'bundle/src/native_wei.py': {'bytes': 39928, 'sha256': '62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59'}, 'bundle/src/r2_sender.py': {'bytes': 25026, 'sha256': '98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262'}, 'bundle/src/r7_batch.py': {'bytes': 63882, 'sha256': '67502af326b6f3c041ec0b9dc8db2c9f1f744fc8a2e7e8ead285f3fec0d66d1d'}, 'bundle/src/r7_extension_bootstrap_once.py': {'bytes': 30455, 'sha256': 'e00c6b66c93b9eea9a81139c19aabe0be80622af2cb6fd90379df0de69cb5a08'}, 'bundle/src/record_inputs.py': {'bytes': 13136, 'sha256': '26f6b2dcdd343973b29b3024523c9e59c5692f0ec22dd7e88e023c884caadb3e'}, 'bundle/src/runtime.bin': {'bytes': 14231, 'sha256': 'adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4'}, 'bundle/src/sender_primitive.py': {'bytes': 4424, 'sha256': 'dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e'}, 'bundle/src/tax_scope.py': {'bytes': 22404, 'sha256': '80d467eb5feafb56d85a3b314776f364168d0ffe23d14d6ad5386de603f45044'}, 'bundle/src/test_t626_component.py': {'bytes': 11958, 'sha256': '3c5348595649c421700f4d4dc1142f0550fd95b4c3d452140cc1e521ad2ed014'}, 'bundle/src/test_t638_startup_bootstrap.py': {'bytes': 82539, 'sha256': '822c4e4869f2306e5e0d61daeac8883668104758e92ba08948404c4952dbddcf'}, 'bundle/src/tests/offline_cli_entry.py': {'bytes': 2175, 'sha256': '221fa392a5d51c261e831c25ca1589c7cad9aae498f28833e8fcd29e5302be80'}, 'bundle/src/tests/synthetic_scope_support.py': {'bytes': 7461, 'sha256': '41093f8efb37a330b7a62116ea91aee79ec158619fd36bed41ad0ec274874e13'}, 'bundle/src/tests/test_bridge_integration.py': {'bytes': 13327, 'sha256': '9853cc9d3215b3091cb1da107b4ef76ecb8807ce4f1fc63de8ca11c996836c6a'}, 'bundle/src/tests/test_runtime_bridge_adapter.py': {'bytes': 5897, 'sha256': '34e5385b8afdb767363f317292cd52a1a90ab33df52aa2fde4af0f6c8d663595'}, 'bundle/src/tests/test_t500_native_rebase.py': {'bytes': 14996, 'sha256': '07f6494a730c4a18c090fed7dd121ace0497d78ce417fae7bb20b7890a3fce88'}, 'bundle/src/tests/test_t506_r4_policy_and_tightening.py': {'bytes': 16899, 'sha256': '2984ee9064bd7cabe30ece19f7cf422deccdf32b84293553464a3fe0699f17f8'}, 'bundle/src/tests/test_t518_native_loader_authority.py': {'bytes': 13277, 'sha256': '7ab01ee27ff960349363d3aeb5b51818dab5c9f46156a4ba52aa2566744522c8'}, 'bundle/src/tests/test_t538_nonce_authority.py': {'bytes': 15145, 'sha256': 'a13632aa784d889d518f29e8a7e85d1cf3f0a1f537e8ea528269d6686f3a271f'}, 'bundle/src/tests/test_t545_two_attempt_serial_sender.py': {'bytes': 24052, 'sha256': '8d7a250dde722b3c78f87c366ea5414c53ac5174390155727f8ce7a8dd03d097'}, 'bundle/src/tests/test_t566_counterexamples.py': {'bytes': 29075, 'sha256': 'daa844b7cf46471fad3b198ac797ad8907da5fd467808244ba672e6f7959cfd4'}, 'bundle/src/tests/test_t566_r7_contract.py': {'bytes': 13047, 'sha256': '049df101e7781f12f659926d9ce3712f7542eb1fdb1788d72d719b611b6f7d4e'}, 'bundle/src/tests/test_t579_complete_cli.py': {'bytes': 37773, 'sha256': 'ec17b7ddaf9885aed597dd0922368ad20b7b32987e4c860e487f88915acfd5a7'}, 'bundle/src/tests/test_t595_scope.py': {'bytes': 12548, 'sha256': 'fb106c27cc0dab559c919fe411c30ac53c131fc80e7de0c6d78b872a49f5b5c2'}, 'bundle/tests/test_perf_cursor.py': {'bytes': 5959, 'sha256': 'f9c4f4d4919b8fc14b13c48038b455c06f3536a2612aa81b23024b6eac101579'}}

class Refusal(Exception): pass

def _digest(data): return hashlib.sha256(data).hexdigest()

def _validated_members(payload):
    if len(payload) != ARCHIVE_BYTES or _digest(payload) != ARCHIVE_SHA256:
        raise Refusal("ARCHIVE_LENGTH_OR_SHA256")
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tf:
            entries = tf.getmembers()
            seen = set(); data = {}; total = 0
            for item in entries:
                name = item.name
                parts = name.split("/")
                if (not name or name.startswith("/") or ".." in parts or
                        "\\" in name or item.isdir() or not item.isfile() or item.issym() or item.islnk()):
                    raise Refusal("MEMBER_TYPE_OR_PATH")
                if name in seen or name not in MEMBERS:
                    raise Refusal("MEMBER_DUPLICATE_OR_UNKNOWN")
                seen.add(name)
                expected = MEMBERS[name]
                if item.size != expected["bytes"]:
                    raise Refusal("MEMBER_SIZE")
                handle = tf.extractfile(item)
                if handle is None: raise Refusal("MEMBER_UNREADABLE")
                raw = handle.read(expected["bytes"] + 1)
                if len(raw) != expected["bytes"] or _digest(raw) != expected["sha256"]:
                    raise Refusal("MEMBER_SHA256")
                total += len(raw)
                if total > EXPANDED_LIMIT: raise Refusal("EXPANDED_LIMIT")
                data[name] = raw
            if seen != set(MEMBERS): raise Refusal("MEMBER_SET")
            return data
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise Refusal("INVALID_TAR") from exc

def _open_dir_chain(path):
    path = os.path.abspath(path)
    if not path.startswith("/"): raise Refusal("PARENT_NOT_ABSOLUTE")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.split("/")[1:]:
            if not part: continue
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = nxt
        st = os.fstat(fd)
        pst = os.stat(path, follow_symlinks=False)
        if not stat.S_ISDIR(pst.st_mode) or (st.st_dev, st.st_ino) != (pst.st_dev, pst.st_ino):
            raise Refusal("PARENT_IDENTITY_CHANGED")
        return fd
    except BaseException:
        os.close(fd)
        raise

def _mkdir(parent_fd, name, mode):
    os.mkdir(name, mode=mode, dir_fd=parent_fd)
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    os.fchmod(fd, mode)
    return fd

def _write_member(stage_fd, name, raw):
    parts = name.split("/")
    if len(parts) < 2 or parts[0] != "bundle": raise Refusal("LAYOUT")
    fd = os.dup(stage_fd)
    try:
        for part in parts[:-1]:
            try: nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError: nxt = _mkdir(fd, part, 0o700)
            os.close(fd); fd = nxt
        f = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            view = memoryview(raw)
            while view:
                n = os.write(f, view)
                if n <= 0: raise OSError("SHORT_WRITE")
                view = view[n:]
            os.fchmod(f, 0o600)
            os.fsync(f)
        finally: os.close(f)
    finally: os.close(fd)

def _install_fixture(payload, parent):
    # Private offline-test seam. Production CLI never accepts or reads a destination.
    data = _validated_members(payload)  # validate the complete archive before any mkdir/write
    pfd = _open_dir_chain(parent)
    base_fd = stage_fd = -1
    try:
        pst = os.fstat(pfd)
        current = os.stat(parent, follow_symlinks=False)
        if (pst.st_dev, pst.st_ino) != (current.st_dev, current.st_ino): raise Refusal("PARENT_IDENTITY_CHANGED")
        base_fd = _mkdir(pfd, BASE_NAME, 0o700)  # EEXIST is a hard stop; no reuse/cleanup
        stage_fd = _mkdir(base_fd, "stage", 0o700)
        for name in sorted(data): _write_member(stage_fd, name, data[name])
    finally:
        if stage_fd >= 0: os.close(stage_fd)
        if base_fd >= 0: os.close(base_fd)
        os.close(pfd)
    return os.path.join(parent, BASE_NAME, "stage")

def install(payload):
    return _install_fixture(payload, PARENT)

def main():
    chunks = []; remaining = ARCHIVE_BYTES + 1
    while remaining:
        part = sys.stdin.buffer.read(remaining)
        if not part: break
        chunks.append(part); remaining -= len(part)
    raw = b"".join(chunks)
    if len(raw) != ARCHIVE_BYTES: raise Refusal("STDIN_LENGTH")
    stage = install(raw)
    print("RECEIVED_T677_PACKAGE", stage, ARCHIVE_SHA256)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
