import importlib.util
import io
import json
import os
import queue
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]/"tools"
spec=importlib.util.spec_from_file_location('recovery_capture', ROOT/'feed_stage0_capture.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
class FDStdout:
    def __init__(self, fd): self.fd=fd
    def fileno(self): return self.fd
class SocketStub:
    def __init__(self): self.closed=threading.Event()
    def shutdown(self, how): pass
    def close(self): self.closed.set()
    def fileno(self): return -1 if self.closed.is_set() else 123
class RecoveryTests(unittest.TestCase):
    def collector(self): return m.FeedStage0Collector(m.parse_args([]))
    def test_bytes_boundary_and_overflow_stop_socket(self):
        c=self.collector(); sock=SocketStub(); c.active_sockets=[sock]
        rec={'kind':'x','mono_ns':99,'raw':'abc'}
        size=len((json.dumps(rec,separators=(',',':'))+'\n').encode())
        c.writer_byte_limit=size
        c.emit(rec)
        self.assertEqual(c.writer_pending_bytes,size)
        with self.assertRaises(SystemExit): c.emit(rec)
        self.assertTrue(sock.closed.is_set()); self.assertTrue(c.shutdown_event.is_set())
        self.assertTrue(c.writer_failed.is_set()); self.assertEqual(c.writer_pending_bytes,size)
    def test_count_cap_rolls_back_byte_reservation(self):
        c=self.collector(); c.writer_queue=queue.Queue(maxsize=1)
        c.emit({'kind':'feed','raw':'x'})
        pending=c.writer_pending_bytes
        with self.assertRaises(SystemExit): c.emit({'kind':'feed','raw':'y'})
        self.assertEqual(c.writer_pending_bytes,pending)
        self.assertEqual(c.writer_queue.qsize(),1)
        self.assertTrue(c.writer_failed.is_set())
    def test_more_than_256_preserves_raw_timestamps_order_end(self):
        c=self.collector(); r,w=os.pipe(); data=bytearray()
        def reader():
            while True:
                x=os.read(r,65536)
                if not x: break
                data.extend(x)
        readthread=threading.Thread(target=reader); readthread.start()
        records=[{'kind':'feed','mono_ns':i,'wall_ns':i+20,'raw':'exact\\n原文'+str(i)} for i in range(700)]
        for rec in records: c.emit(rec)
        c.emit({'kind':'end','status':'COMPLETED'})
        with patch.object(m.sys,'stdout',FDStdout(w)):
            t=threading.Thread(target=c.writer_worker); t.start()
            self.assertTrue(c.finish_writer(t,timeout=2))
        os.close(w); readthread.join(2); os.close(r)
        self.assertFalse(readthread.is_alive())
        parsed=[json.loads(x) for x in bytes(data).splitlines()]
        self.assertEqual(parsed[:-1],records)
        self.assertEqual(parsed[-1]['kind'],'end')
        self.assertTrue(c.writer_end_written.is_set()); self.assertEqual(c.writer_pending_bytes,0)
    def test_inflight_backpressure_guard_closes_and_drain_timeout(self):
        c=self.collector(); r,w=os.pipe(); sock=SocketStub(); c.active_sockets=[sock]
        c.emit({'kind':'feed','mono_ns':123,'raw':'z'*1024*1024})
        reserved=c.writer_pending_bytes
        with patch.object(m.sys,'stdout',FDStdout(w)):
            t=threading.Thread(target=c.writer_worker); t.start()
            deadline=time.monotonic()+1
            while c.writer_queue.qsize() and time.monotonic()<deadline: time.sleep(.005)
            self.assertEqual(c.writer_pending_bytes,reserved)
            with patch.object(m,'check_p4_window',return_value=True):
                guard=threading.Thread(target=c.guard_monitor_worker); guard.start(); guard.join(.5)
                self.assertFalse(guard.is_alive()); self.assertTrue(sock.closed.is_set())
            self.assertFalse(c.finish_writer(t,timeout=.05))
            self.assertFalse(t.is_alive()); self.assertTrue(c.writer_failed.is_set())
            self.assertFalse(c.writer_end_written.is_set())
        os.close(w); os.close(r)
    def test_broken_pipe_fails_closed(self):
        c=self.collector(); r,w=os.pipe(); os.close(r)
        sock=SocketStub(); c.active_sockets=[sock]; c.emit({'kind':'end'})
        with patch.object(m.sys,'stdout',FDStdout(w)):
            t=threading.Thread(target=c.writer_worker); t.start()
            self.assertFalse(c.finish_writer(t,timeout=.5))
        os.close(w)
        self.assertTrue(sock.closed.is_set()); self.assertFalse(c.writer_end_written.is_set())
    def test_ssh_flags_present(self):
        source=(ROOT/'feed_stage0_capture_local.py').read_text()
        # AST/string source check only; production SSH is never invoked.
        self.assertIn('"-C"',source)
        self.assertIn('"ServerAliveInterval=15"',source)
        self.assertIn('"ServerAliveCountMax=4"',source)
if __name__=='__main__': unittest.main(verbosity=2)
