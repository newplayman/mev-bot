import json, os, struct, tempfile, unittest, zlib
import analyzer, monitor

def frame(payload, opcode=1, fin=True, rsv1=False, masked=False):
    n=len(payload); first=(0x80 if fin else 0)|(0x40 if rsv1 else 0)|opcode
    second=(0x80 if masked else 0)|(n if n<126 else 126)
    h=bytes([first,second])+(struct.pack("!H",n) if n>=126 else b"")
    if masked:
        key=b"abcd";payload=bytes(c^key[i%4] for i,c in enumerate(payload));return h+key+payload
    return h+payload

class FakeSocket:
    def __init__(self,data=b""):self.data=bytearray(data);self.sent=[]
    def recv(self,n):
        if not self.data:raise monitor.socket.timeout()
        out=bytes(self.data[:n]);del self.data[:n];return out
    def sendall(self,b):self.sent.append(b)
    def close(self):pass

class MonitorTests(unittest.TestCase):
    def ws(self,wire):
        w=monitor.WS.__new__(monitor.WS);w.sock=FakeSocket(wire);w.buf=bytearray();w.parts=[];w.compressed=False;w.pmd=True;w.reset=True;w.inflater=zlib.decompressobj(-15);w.last_recv_ns=1;return w
    def test_pmd_fragmented_message_and_masked_client_ack(self):
        obj={"jsonrpc":"2.0","id":1,"result":"sub-1"}; raw=json.dumps(obj,separators=(",",":")).encode();c=zlib.compressobj(wbits=-15);packed=c.compress(raw)+c.flush(zlib.Z_SYNC_FLUSH);packed=packed[:-4]
        split=len(packed)//2; w=self.ws(frame(packed[:split],opcode=1,fin=False,rsv1=True)+frame(packed[split:],opcode=0))
        got=w.read();self.assertEqual(got[1],obj);self.assertTrue(monitor.valid_subscription_ack(got[1]))
        w.send({"jsonrpc":"2.0","id":1,"method":"eth_subscribe","params":["newHeads"]})
        sent=w.sock.sent[0];self.assertTrue(sent[1]&0x80);self.assertTrue(sent[0]&0x80)
    def test_ack_failure_and_timeout(self):
        self.assertFalse(monitor.valid_subscription_ack({"id":1,"error":{"code":-1}}));self.assertFalse(monitor.valid_subscription_ack({"id":2,"jsonrpc":"2.0","result":"x"}));self.assertFalse(monitor.valid_subscription_ack({"id":True,"jsonrpc":"2.0","result":"x"}));self.assertFalse(monitor.valid_subscription_ack({"id":1,"jsonrpc":"1.0","result":"x"}))
        self.assertIsNone(self.ws(b"").read())
        self.assertTrue(monitor.valid_subscription_notification({"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"s1","result":{}}},"s1"));self.assertFalse(monitor.valid_subscription_notification({"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"other","result":{}}},"s1"))
    def test_invalid_server_frames_and_close_handshake(self):
        with self.assertRaisesRegex(ValueError,"server_frame_must_not_be_masked"):self.ws(frame(b"x",masked=True)).read()
        with self.assertRaisesRegex(ValueError,"reserved_rsv2_rsv3"):self.ws(bytes([0xA1,0x00])).read()
        w=self.ws(frame(b"\x03\xe8",opcode=8))
        with self.assertRaises(EOFError):w.read()
        self.assertTrue(w.sock.sent and w.sock.sent[0][1]&0x80)
    def test_disk_threshold_and_partial_censored_end(self):
        self.assertFalse(monitor.over_disk_limit(85,85));self.assertTrue(monitor.over_disk_limit(85.1,50));self.assertTrue(monitor.over_disk_limit(10,85.1));self.assertTrue(monitor.disk_stop_event(86,50)["stop"])
        from unittest.mock import patch
        from types import SimpleNamespace
        with patch.object(monitor.os,"statvfs",return_value=SimpleNamespace(f_blocks=100,f_bfree=20,f_bavail=10)):
            self.assertGreater(monitor._disk_pct("/"),85)
        h="0x"+"a"*64;rows=[{"kind":"feed","seq":1,"block_hash":h,"mono_ns":10},{"kind":"head","block":1,"hash":h,"mono_ns":20},{"kind":"end","complete":False,"queue_dropped":2,"channels_active_at_stop":{"feed":False,"head":True}}]
        summary,_=analyzer.analyze(rows);self.assertEqual(summary["coverage"]["queue_dropped_max"],2);self.assertFalse(summary["coverage"]["feed_right_censored"]);self.assertTrue(summary["coverage"]["feed_outage_open_at_stop"]);self.assertTrue(summary["coverage"]["head_right_censored"]);self.assertFalse(summary["coverage"]["complete_end_record"])
    def test_metric_labels_are_discarded_and_aliases_anonymized(self):
        from unittest.mock import patch
        class S:
            def __init__(self,*a,**k):self.data=bytearray(b'HTTP/1.1 200 OK\r\n\r\n arb_feed_connected{source="secret-url-token"} 1\narb_feed_connected{source="different-secret"} 2\nother_secret{source="do-not-read"} 2\n')
            def settimeout(self,*a):pass
            def sendall(self,*a):pass
            def recv(self,n):x=bytes(self.data);self.data.clear();return x
            def close(self):pass
        with patch.object(monitor.socket,"create_connection",S):
            out=monitor.metric_scrape({})
        self.assertEqual(sorted(out["metrics"].values()),[1.0,2.0]);self.assertNotIn("secret-url-token",json.dumps(out));self.assertNotIn("different-secret",json.dumps(out));self.assertEqual(out["source_aliases"],["SOURCE_1","SOURCE_2"])
    def test_metric_connection_error_and_alias_bound(self):
        from unittest.mock import patch
        with patch.object(monitor.socket,"create_connection",side_effect=ConnectionRefusedError()):
            failed=monitor.metric_scrape({})
        self.assertFalse(failed["ok"]);self.assertEqual(failed["error"],"ConnectionRefusedError")
        body="".join(f'arb_feed_sources_connected{{source="secret-{i}"}} 1\n' for i in range(monitor.MAX_SOURCE_ALIASES+1)).encode()
        class S:
            def __init__(self,*a,**k):self.data=bytearray(b"HTTP/1.1 200 OK\r\n\r\n"+body)
            def settimeout(self,*a):pass
            def sendall(self,*a):pass
            def recv(self,n):x=bytes(self.data[:n]);del self.data[:n];return x
            def close(self):pass
        aliases={}
        with patch.object(monitor.socket,"create_connection",S):out=monitor.metric_scrape(aliases)
        self.assertTrue(out["source_alias_overflow"]);self.assertEqual(len(aliases),monitor.MAX_SOURCE_ALIASES);self.assertNotIn("secret-256",json.dumps(out))
    def test_hash_priority_negative_positive_gap_duplicate_reorg(self):
        h="0x"+"a"*64; h2="0x"+"b"*64; p="0x"+"c"*64
        rows=[{"kind":"feed","seq":10,"block_hash":h,"mono_ns":200_000_000},{"kind":"feed","seq":12,"block_hash":h2,"mono_ns":900_000_000},{"kind":"feed","seq":13,"block_hash":h,"mono_ns":1_200_000_000},
              {"kind":"head","block":10,"hash":h,"parent_hash":p,"mono_ns":100_000_000},{"kind":"head","block":12,"hash":h2,"parent_hash":p,"mono_ns":1_000_000_000},
              {"kind":"head","block":12,"hash":h2,"parent_hash":p,"mono_ns":1_100_000_000},{"kind":"head","block":13,"hash":"0x"+"d"*64,"parent_hash":p,"mono_ns":1_300_000_000},{"kind":"end","complete":True}]
        s,pairs=analyzer.analyze(rows);self.assertEqual(pairs[0]["head_minus_feed_ms"],-100);self.assertEqual(pairs[1]["head_minus_feed_ms"],100);self.assertEqual(s["coverage"]["head_gaps_total"],1);self.assertEqual(s["coverage"]["duplicate_heads"],1);self.assertEqual(s["coverage"]["reorg_parent_mismatches"],1);self.assertGreaterEqual(s["coverage"]["hash_conflicts"],1)
    def test_seq_fallback_assumption_and_no_future_metric(self):
        rows=[{"kind":"feed","seq":7,"mono_ns":70},{"kind":"feed","seq":7,"mono_ns":50},{"kind":"head","block":7,"hash":"x","mono_ns":100},{"kind":"metric","mono_ns":101,"ok":True,"source_aliases":["x"],"metrics":{"arb_feed_x":2}}]
        s,p=analyzer.analyze(rows);self.assertEqual(p[0]["pair_method"],"seq_offset0_assumption");self.assertTrue(p[0]["metric_missing"])
        self.assertEqual(p[0]["feed_mono_ns"],50);self.assertEqual(s["coverage"]["feed_duplicate_sequences"],1)
    def test_stale_metric_is_missing(self):
        rows=[{"kind":"feed","seq":1,"mono_ns":1_000_000_000},{"kind":"head","block":1,"hash":"x","mono_ns":3_000_000_000},{"kind":"metric","mono_ns":1_000_000_000,"ok":True,"metrics":{}}]
        self.assertTrue(analyzer.analyze(rows)[1][0]["metric_missing"])
    def test_small_sample_unknown_and_lag_degenerate_then_sign_flip(self):
        s,_=analyzer.analyze([]);self.assertEqual(s["verdict"],"UNKNOWN");self.assertEqual(s["metric_join"]["source_gauge_correlation"]["status"],"UNKNOWN")
        base=[{"kind":"connection","channel":"feed","state":"connected","mono_ns":0},{"kind":"connection","channel":"feed","state":"disconnected","mono_ns":10}]
        s,_=analyzer.analyze(base);self.assertEqual(s["metric_join"]["source_gauge_correlation"]["status"],"UNKNOWN")
    def test_source_gauge_correlation_sign_flips(self):
        def sample(reverse):
            rows=[]; vals=list(range(1,25))
            for i in range(24):
                t=(i+1)*3_000_000_000; delta=(i+1)*100
                bh="0x"+format(i+1,"064x")
                rows.extend([{"kind":"feed","seq":i+1,"block_hash":bh,"mono_ns":t-delta*1_000_000},
                             {"kind":"head","block":i+1,"hash":bh,"parent_hash":"0x"+"0"*64,"mono_ns":t}])
                target=t-100_000_000
                level=vals[i] if not reverse else vals[23-i]
                rows.extend([{"kind":"metric","mono_ns":target-1,"ok":True,"metrics":{"arb_feed_sources_connected":0}},
                             {"kind":"metric","mono_ns":target+1,"ok":True,"metrics":{"arb_feed_sources_connected":level}}])
            return analyzer.analyze(rows)[0]["metric_join"]["source_gauge_correlation"]["lags_ms"]["arb_feed_sources_connected"]["100"]["pearson_r"]
        self.assertGreater(sample(False),0.99);self.assertLess(sample(True),-0.99)

class IndependentRegressionTests(unittest.TestCase):
    def test_same_height_hash_conflict_never_observed(self):
        rows=[];parent="0x"+"0"*64
        for i in range(1,22):
            h="0x"+format(i,"064x");t=i*1_000_000_000
            rows.extend([{"kind":"feed","seq":i,"block_hash":h,"mono_ns":t-1},
                         {"kind":"head","block":i,"hash":h,"parent_hash":parent,"mono_ns":t},
                         {"kind":"metric","mono_ns":t-1,"ok":True,"metrics":{}}]);parent=h
        rows.extend([{"kind":"head","block":21,"hash":"0x"+"f"*64,"parent_hash":parent,"mono_ns":22_000_000_000},
                     {"kind":"end","complete":True}])
        result,_=analyzer.analyze(rows)
        self.assertEqual(result["coverage"]["same_height_different_hash_reorgs"],1)
        self.assertEqual(result["coverage"]["paired"],20)
        self.assertEqual(result["coverage"]["reorg_parent_mismatches"],0)
        self.assertEqual(result["verdict"],"DEGRADED")
    def test_lag_window_requires_two_distinct_observed_metric_samples(self):
        rows=[]
        for i in range(24):
            t=(i+1)*3_000_000_000;h="0x"+format(i+1,"064x")
            rows.extend([{"kind":"feed","seq":i+1,"block_hash":h,"mono_ns":t-200_000_000},
                         {"kind":"head","block":i+1,"hash":h,"mono_ns":t},
                         {"kind":"metric","mono_ns":t-150_000_000,"ok":True,
                          "metrics":{"arb_feed_sources_connected":2}}])
        result,_=analyzer.analyze(rows)
        c=result["metric_join"]["source_gauge_correlation"]
        self.assertEqual(c["lags_ms"]["arb_feed_sources_connected"]["100"]["n"],0)
        self.assertEqual(c["status"],"UNKNOWN")

if __name__=="__main__":unittest.main()
