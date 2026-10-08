#!/usr/bin/env python3
"""Read-only bounded observer for Robinhood feed, local newHeads and metrics."""
import argparse, base64, hashlib, json, os, queue, re, signal, socket, ssl, struct, sys, threading, time, zlib

MAX_FRAME = 2 * 1024 * 1024
MAX_MESSAGE = 8 * 1024 * 1024
MAX_FRAGMENTS = 128
MAX_FEED_MESSAGES = 4096
MAX_SOURCE_ALIASES = 256
HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
stop = threading.Event()

def valid_subscription_ack(message, request_id=1):
    return (isinstance(message,dict) and message.get("jsonrpc")=="2.0" and type(message.get("id")) is int and message.get("id")==request_id and isinstance(message.get("result"),str) and bool(message["result"].strip()))

def valid_subscription_notification(message, subscription_id):
    return isinstance(message,dict) and message.get("jsonrpc")=="2.0" and message.get("method")=="eth_subscription" and isinstance(message.get("params"),dict) and message["params"].get("subscription")==subscription_id and isinstance(message["params"].get("result"),dict)

def over_disk_limit(root_pct, data_pct):
    return (root_pct is not None and root_pct>85) or (data_pct is not None and data_pct>85)

def disk_stop_event(root_pct,data_pct):
    return {"kind":"health_event","event":"disk_over_85pct","root_disk_pct":root_pct,"data_disk_pct":data_pct,"stop":over_disk_limit(root_pct,data_pct)}

def emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":"), sort_keys=True) + "\n"); sys.stdout.flush()

class WS:
    def __init__(self, host, port, tls=False):
        raw = socket.create_connection((host, port), timeout=8)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if tls else raw
        self.sock.settimeout(1)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nArbitrum-Feed-Client-Version: 2\r\nSec-WebSocket-Extensions: permessage-deflate; client_no_context_takeover; server_no_context_takeover\r\n\r\n").encode())
        data = bytearray()
        while b"\r\n\r\n" not in data:
            if len(data) > 16384: raise ValueError("websocket_headers_too_large")
            chunk = self.sock.recv(4096)
            if not chunk: raise EOFError("websocket_handshake_eof")
            data.extend(chunk)
        header, rest = bytes(data).split(b"\r\n\r\n", 1)
        lines = header.decode("latin1").split("\r\n")
        if not lines[0].startswith("HTTP/1.1 101 "): raise ValueError("websocket_upgrade_rejected")
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k,v=line.split(":",1); headers[k.lower().strip()]=v.strip()
        expected=base64.b64encode(hashlib.sha1((key+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        if headers.get("sec-websocket-accept") != expected: raise ValueError("websocket_accept_mismatch")
        ext=headers.get("sec-websocket-extensions", "").lower().strip(); self.pmd=False; self.reset=False
        if ext:
            for negotiated in ext.split(","):
                pieces=[x.strip() for x in negotiated.split(";")]
                if pieces[0]!="permessage-deflate":raise ValueError("unsupported_websocket_extension")
                if self.pmd:raise ValueError("duplicate_websocket_extension")
                self.pmd=True
                if any(x not in ("server_no_context_takeover","client_no_context_takeover") for x in pieces[1:]):raise ValueError("unsupported_pmd_parameter")
                self.reset="server_no_context_takeover" in pieces[1:]
        self.buf=bytearray(rest); self.parts=[]; self.compressed=False; self.inflater=zlib.decompressobj(-15); self.last_recv_ns=time.monotonic_ns()
    def send(self, obj):
        data=json.dumps(obj,separators=(",",":")).encode(); mask=os.urandom(4); n=len(data)
        h=bytearray([0x81,0x80 | (n if n<126 else 126 if n<65536 else 127)])
        if n>=126:h.extend(struct.pack("!H" if n<65536 else "!Q",n))
        h.extend(mask); h.extend(bytes(c^mask[i%4] for i,c in enumerate(data))); self.sock.sendall(h)
    def send_control(self,opcode,payload):
        mask=os.urandom(4); n=len(payload)
        if n>125:raise ValueError("control_payload_too_large")
        self.sock.sendall(bytes([0x80|opcode,0x80|n])+mask+bytes(c^mask[i%4] for i,c in enumerate(payload)))
    def read(self):
        while not stop.is_set():
            if not self._need(2):return None
            first,second=self.buf[0],self.buf[1]; n=second&127; pos=2
            if n==126:
                if not self._need(4):return None
                n=struct.unpack("!H",self.buf[2:4])[0];pos=4
            elif n==127:
                if not self._need(10):return None
                n=struct.unpack("!Q",self.buf[2:10])[0];pos=10
                if n & (1<<63):raise ValueError("invalid_64bit_frame_length")
            if n>MAX_FRAME: raise ValueError("websocket_frame_limit")
            masked=bool(second&128)
            if masked:raise ValueError("server_frame_must_not_be_masked")
            if first&0x30:raise ValueError("reserved_rsv2_rsv3")
            if (first&0x40) and ((first&15)==0 or (first&15)>=8):raise ValueError("invalid_rsv1_position")
            if masked:pos+=4
            if not self._need(pos+n):return None
            frame=bytes(self.buf[pos:pos+n]); mask=bytes(self.buf[pos-4:pos]) if masked else None
            del self.buf[:pos+n]
            if masked: frame=bytes(c^mask[i%4] for i,c in enumerate(frame))
            op=first&15; fin=bool(first&128); rsv1=bool(first&64)
            if op>=8:
                if not fin or n>125: raise ValueError("invalid_control_frame")
                if op==9:
                    self.send_control(10,frame); continue
                if op==10: continue
                if op==8:
                    if n==1:raise ValueError("invalid_close_payload")
                    self.send_control(8,frame);raise EOFError("websocket_close_frame")
                raise ValueError("unknown_control_frame")
            if op in (1,2):
                if self.parts: raise ValueError("interleaved_data_message")
                self.compressed=rsv1; self.parts=[frame]
            elif op==0:
                if not self.parts: raise ValueError("unexpected_continuation")
                self.parts.append(frame)
            else: raise ValueError("unsupported_frame_opcode")
            if len(self.parts)>MAX_FRAGMENTS or sum(map(len,self.parts))>MAX_MESSAGE: raise ValueError("websocket_message_limit")
            if not fin: continue
            payload=b"".join(self.parts); self.parts=[]
            if self.compressed:
                if not self.pmd:raise ValueError("unnegotiated_compression")
                payload=self.inflater.decompress(payload+b"\x00\x00\xff\xff", MAX_MESSAGE+1)
                if len(payload)>MAX_MESSAGE or self.inflater.unconsumed_tail: raise ValueError("websocket_decompression_limit")
                if self.reset:self.inflater=zlib.decompressobj(-15)
            if len(payload)>MAX_MESSAGE: raise ValueError("websocket_message_limit")
            return self.last_recv_ns, json.loads(payload)
        return None
    def _need(self,size):
        while len(self.buf)<size:
            try:chunk=self.sock.recv(65536)
            except socket.timeout:return False
            if not chunk:raise EOFError("websocket_peer_closed")
            self.last_recv_ns=time.monotonic_ns();self.buf.extend(chunk)
            if len(self.buf)>MAX_MESSAGE+MAX_FRAME+14:raise ValueError("websocket_buffer_limit")
        return True
    def close(self):
        try:self.sock.close()
        except OSError:pass

def metric_scrape(alias_map):
    s=None
    try:
        s=socket.create_connection(("127.0.0.1",6070),timeout=1); s.settimeout(1)
        s.sendall(b"GET /debug/metrics/prometheus HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        chunks=[]; total=0; arrival_mono_ns=time.monotonic_ns()
        while total<2*1024*1024:
            try:b=s.recv(65536)
            except socket.timeout:break
            if not b:break
            chunks.append(b); total+=len(b)
            arrival_mono_ns=time.monotonic_ns()
        raw=b"".join(chunks); head,_,body=raw.partition(b"\r\n\r\n")
        if b" 200 " not in head.split(b"\r\n",1)[0]: return {"kind":"metric","ok":False,"error":"http_status"}
        metrics={}; sources=set();alias_overflow=False
        for line in body.decode("utf8","replace").splitlines():
            line=line.strip()
            if not line.startswith("arb_feed_") or line.startswith("#"):continue
            m=re.match(r"^(arb_feed_[A-Za-z0-9_:]+)(\{([^}]*)\})?\s+([-+0-9.eE]+)(?:\s+.*)?$",line)
            if not m:continue
            name,_,labels,value=m.groups()
            try:v=float(value)
            except ValueError:continue
            source_alias=None
            if labels:
                for label in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)="((?:\\.|[^"\\])*)"',labels):
                    if label.group(1).lower()=="source":
                        rawv=label.group(2)
                        if rawv not in alias_map:
                            if len(alias_map)>=MAX_SOURCE_ALIASES:alias_overflow=True;continue
                            alias_map[rawv]="SOURCE_"+str(len(alias_map)+1)
                        source_alias=alias_map[rawv];sources.add(source_alias)
            if labels and "source=" in labels and source_alias is None:continue
            metric_key=name+"#"+source_alias if source_alias else name
            if metric_key in metrics:metrics[metric_key]+=v
            else:metrics[metric_key]=v
        return {"kind":"metric","ok":True,"mono_ns":arrival_mono_ns,"metrics":metrics,"source_aliases":sorted(sources),"source_alias_overflow":alias_overflow}
    except Exception as e:return {"kind":"metric","ok":False,"error":type(e).__name__}
    finally:
        if s is not None:
            try:s.close()
            except OSError:pass

def main():
    ap=argparse.ArgumentParser(); g=ap.add_mutually_exclusive_group(); g.add_argument("--duration",type=float,default=120); g.add_argument("--continuous",action="store_true")
    ap.add_argument("--feed-host",default="feed.mainnet.chain.robinhood.com"); ap.add_argument("--queue-size",type=int,default=4096); args=ap.parse_args()
    if not 0<args.duration<=25200:ap.error("duration must be in (0, 25200] seconds")
    if not 1<=args.queue_size<=65536:ap.error("queue-size must be 1..65536")
    begin=time.monotonic(); started_mono_ns=time.monotonic_ns(); deadline=begin+(25200 if args.continuous else args.duration); q=queue.Queue(args.queue_size); dropped=0; metric_errors=0; latest={"head_wall_ns":None,"head_mono_ns":None,"head_timestamp":None}; counters={"feed":0,"head":0,"metric":0}; epochs={"feed":0,"head":0}; live={"feed":False,"head":False}; disk_stop=False; health_degraded=False; last_head_event=0; stop_reason=None; source_alias_map={}
    def record(x):
        nonlocal dropped
        try:q.put_nowait(x)
        except queue.Full:dropped+=1
    def wsloop(channel,host,port,tls):
        nonlocal health_degraded
        delay=1
        while not stop.is_set():
            ws=None; epoch=epochs[channel]+1
            try:
                ws=WS(host,port,tls); connected_at=time.monotonic(); epochs[channel]=epoch; live[channel]=True; record({"kind":"connection","channel":channel,"state":"connected","epoch":epoch,"mono_ns":time.monotonic_ns()})
                if channel=="head":
                    ws.send({"jsonrpc":"2.0","id":1,"method":"eth_subscribe","params":["newHeads"]})
                    item=ws.read()
                    if not item or not valid_subscription_ack(item[1]):raise ValueError("newHeads_subscription_ack_invalid")
                    subscription_id=item[1]["result"]
                    record({"kind":"subscription_ack","channel":"head","ok":True,"subscription_id":subscription_id,"epoch":epoch,"mono_ns":item[0]})
                while not stop.is_set():
                    item=ws.read()
                    if item is None:continue
                    stamp,msg=item
                    if channel=="feed":
                        messages=msg.get("messages",[]) if isinstance(msg,dict) else []
                        if not isinstance(messages,list):
                            record({"kind":"health_event","event":"feed_batch_invalid_shape"});health_degraded=True;continue
                        if len(messages)>MAX_FEED_MESSAGES:
                            messages=messages[:MAX_FEED_MESSAGES];health_degraded=True
                            record({"kind":"health_event","event":"feed_batch_over_limit","limit":MAX_FEED_MESSAGES})
                        for m in messages:
                            seq=m.get("sequenceNumber"); bh=m.get("blockHash")
                            if isinstance(seq,(str,int)) and (bh is None or isinstance(bh,str) and HASH_RE.fullmatch(bh)):
                                try: seq_n=(int(seq,16) if seq.lower().startswith("0x") else int(seq,10)) if isinstance(seq,str) else seq
                                except ValueError: continue
                                record({"kind":"feed","seq":seq_n,"block_hash":bh.lower() if bh else None,"mono_ns":stamp,"epoch":epoch}); counters["feed"]+=1
                    else:
                        if not valid_subscription_notification(msg,subscription_id):raise ValueError("newHeads_notification_invalid")
                        r=msg["params"]["result"]; bh=r.get("hash"); parent=r.get("parentHash")
                        if not (isinstance(bh,str) and HASH_RE.fullmatch(bh) and isinstance(parent,str) and HASH_RE.fullmatch(parent)):continue
                        try: block=int(r["number"],0)
                        except (KeyError,ValueError,TypeError):continue
                        try:wall_ts=int(r.get("timestamp","0x0"),0)
                        except (ValueError,TypeError):continue
                        recv_wall=time.time_ns(); latest.update(head_wall_ns=recv_wall,head_mono_ns=stamp,head_timestamp=wall_ts)
                        record({"kind":"head","block":block,"hash":bh.lower(),"parent_hash":parent.lower(),"head_timestamp":wall_ts,"mono_ns":stamp,"wall_ns":recv_wall,"epoch":epoch}); counters["head"]+=1
            except Exception as e:
                if not stop.is_set():health_degraded=True;record({"kind":"connection","channel":channel,"state":"disconnected","epoch":epoch,"error":type(e).__name__,"mono_ns":time.monotonic_ns()})
            finally:
                live[channel]=False
                if ws:ws.close()
                if ws and time.monotonic()-connected_at>=60:delay=1
            if not stop.is_set():stop.wait(delay);delay=min(delay*2,30)
    def metricsloop():
        nonlocal disk_stop, health_degraded, last_head_event, stop_reason, metric_errors
        next_tick=time.monotonic(); last_health=0
        while not stop.is_set():
            now=time.monotonic();
            root_now=_disk_pct("/");data_now=_disk_pct("/data")
            if over_disk_limit(root_now,data_now):
                record(disk_stop_event(root_now,data_now));disk_stop=True;stop_reason="disk_over_85pct";stop.set();break
            head_mono=latest["head_mono_ns"];check_wall=time.time_ns();check_mono=time.monotonic_ns()
            lastrecv_age=(check_mono-head_mono)/1e9 if head_mono else (check_mono-started_mono_ns)/1e9
            timestamp_age=check_wall/1e9-latest["head_timestamp"] if latest["head_timestamp"] is not None else None
            if (lastrecv_age>2 or timestamp_age is not None and timestamp_age>2) and now-last_head_event>=1:
                record({"kind":"health_event","event":"head_stale_over_2s","head_timestamp_age_s":timestamp_age,"head_lastrecv_age_s":lastrecv_age,"head_missing":head_mono is None});health_degraded=True;last_head_event=now
            if now-last_health>=30 or last_health==0:
                root_pct=_disk_pct("/"); data_pct=_disk_pct("/data")
                rss=None
                try:
                    for line in open("/proc/self/status"):
                        if line.startswith("VmRSS:"):rss=int(line.split()[1])*1024
                except OSError:pass
                try:comm=open("/proc/self/comm").read().strip()
                except OSError:comm="unknown"
                age=(time.time_ns()/1e9-latest["head_timestamp"]) if latest["head_timestamp"] is not None else None
                last_recv_age=(time.monotonic_ns()-latest["head_mono_ns"])/1e9 if latest["head_mono_ns"] else (time.monotonic_ns()-started_mono_ns)/1e9
                record({"kind":"health","mono_ns":time.monotonic_ns(),"pid":os.getpid(),"comm":comm,"rss_bytes":rss,"cpu_ticks":_self_cpu_ticks(),"queue_size":q.qsize(),"queue_dropped":dropped,"root_disk_pct":root_pct,"data_disk_pct":data_pct,"p4_present":os.path.exists("/data/census_work/P4_WINDOW"),"head_timestamp_age_s":age,"head_lastrecv_age_s":last_recv_age})
                if over_disk_limit(root_pct,data_pct):
                    record({"kind":"health_event","event":"disk_over_85pct","data_disk_pct":data_pct,"root_disk_pct":root_pct});disk_stop=True;stop_reason="disk_over_85pct";stop.set();break
                last_health=now
            x=metric_scrape(source_alias_map)
            if not x.get("ok") or x.get("source_alias_overflow"):
                metric_errors+=1;health_degraded=True
                if x.get("source_alias_overflow"):record({"kind":"health_event","event":"source_alias_limit_reached","limit":MAX_SOURCE_ALIASES})
            mono=x.get("mono_ns",time.monotonic_ns()); x["mono_ns"]=mono; x["feed_connected"]=live["feed"]; x["head_connected"]=live["head"]; x["queue_dropped"]=dropped; x["p4_present"]=os.path.exists("/data/census_work/P4_WINDOW"); x["head_wall_timestamp"]=latest["head_timestamp"]; x["head_wall_age_s"]=(time.time_ns()/1e9-latest["head_timestamp"]) if latest["head_timestamp"] is not None else None; x["head_lastrecv_age_s"]=(mono-latest["head_mono_ns"])/1e9 if latest["head_mono_ns"] else (mono-started_mono_ns)/1e9;record(x);counters["metric"]+=1
            next_tick=max(next_tick+1,time.monotonic()+1);stop.wait(max(0,next_tick-time.monotonic()))
    threads=[threading.Thread(target=wsloop,args=("feed",args.feed_host,443,True),daemon=True),threading.Thread(target=wsloop,args=("head","127.0.0.1",8548,False),daemon=True),threading.Thread(target=metricsloop,daemon=True)]
    def request_stop(reason):
        nonlocal stop_reason
        if stop_reason is None:stop_reason=reason
        stop.set()
    signal.signal(signal.SIGTERM,lambda *_:request_stop("SIGTERM")); signal.signal(signal.SIGINT,lambda *_:request_stop("SIGINT"))
    start_ticks=None
    try:start_ticks=int(open("/proc/self/stat").read().rsplit(") ",1)[1].split()[19])
    except Exception:pass
    try:nice=os.getpriority(os.PRIO_PROCESS,0)
    except Exception:nice=None
    emit({"kind":"start","pid":os.getpid(),"comm":_self_comm(),"start_ticks":start_ticks,"nice":nice,"clock_ticks_per_sec":os.sysconf("SC_CLK_TCK"),"duration_s":min(deadline-begin,25200),"continuous":args.continuous,"clock":"node_monotonic_ns","started_mono_ns":time.monotonic_ns()})
    start_root=_disk_pct("/");start_data=_disk_pct("/data")
    record({"kind":"health","mono_ns":time.monotonic_ns(),"pid":os.getpid(),"comm":_self_comm(),"rss_bytes":_self_rss(),"cpu_ticks":_self_cpu_ticks(),"queue_size":q.qsize(),"queue_dropped":dropped,"root_disk_pct":start_root,"data_disk_pct":start_data,"p4_present":os.path.exists("/data/census_work/P4_WINDOW"),"head_timestamp_age_s":None,"head_lastrecv_age_s":0})
    if over_disk_limit(start_root,start_data):
        record({"kind":"health_event","event":"disk_over_85pct","root_disk_pct":start_root,"data_disk_pct":start_data});disk_stop=True;stop_reason="disk_over_85pct";stop.set()
    for t in threads:t.start()
    try:
        while not stop.is_set() and time.monotonic()<deadline:
            try:emit(q.get(timeout=.25))
            except queue.Empty:pass
    finally:
        if stop_reason is None:stop_reason="duration_elapsed"
        active_at_stop=dict(live);metrics_alive_at_stop=threads[2].is_alive()
        stop.set()
        for t in threads:t.join(timeout=2)
        while True:
            try:emit(q.get_nowait())
            except queue.Empty:break
        complete=stop_reason=="duration_elapsed" and dropped==0 and not health_degraded and metric_errors==0 and all(active_at_stop.values()) and metrics_alive_at_stop
        emit({"kind":"end","mono_ns":time.monotonic_ns(),"elapsed_s":time.monotonic()-begin,"queue_dropped":dropped,"metric_errors":metric_errors,"counts":counters,"channels_active_at_stop":active_at_stop,"metrics_alive_at_stop":metrics_alive_at_stop,"complete":complete,"partial":not complete,"health_degraded":health_degraded,"stop_reason":stop_reason})

def _self_cpu_ticks():
    try:
        f=open("/proc/self/stat").read().rsplit(") ",1)[1].split();return int(f[11])+int(f[12])
    except Exception:return None

def _self_comm():
    try:return open("/proc/self/comm").read().strip()
    except OSError:return "unknown"

def _self_rss():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):return int(line.split()[1])*1024
    except OSError:pass
    return None

def _disk_pct(path):
    try:
        s=os.statvfs(path);used=s.f_blocks-s.f_bfree;denom=used+s.f_bavail;return 100*used/denom if denom else None
    except OSError:return None

if __name__=="__main__":main()
