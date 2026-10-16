from pathlib import Path
import sys,socket,tempfile,unittest
sys.dont_write_bytecode=True
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'src/tests')];tempfile.tempdir=sys.argv[2]
attempts=[]
def deny(*a,**kw):attempts.append('network');raise RuntimeError('NETWORK_FORBIDDEN')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.socket.bind=deny;socket.create_connection=deny
import test_t500_native_rebase as m
names=['test_native_and_smoke_are_exact_pinned_copies','test_missing_archived_source_file_is_rejected'];r=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(m.FrozenRebaseTests(n) for n in names));assert not attempts
raise SystemExit(0 if r.wasSuccessful() else 1)
