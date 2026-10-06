//! Loopback permessage-deflate feed server -> `spawn_feed_arrivals` -> `FeedArrivals`.
use base64::Engine;
use flate2::{Compress, Compression, FlushCompress};
use rh_engine::shadow_instr::spawn_feed_arrivals;
use rh_engine::timing::FeedArrivals;
use rh_hotpath::stats::LiveCounters;
use sha1::{Digest, Sha1};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

fn deflate_sync(c: &mut Compress, data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut input = data;
    while !input.is_empty() {
        out.reserve(4096);
        let before = (c.total_in(), c.total_out());
        c.compress_vec(input, &mut out, FlushCompress::None).unwrap();
        let consumed = (c.total_in() - before.0) as usize;
        if consumed == 0 && c.total_out() == before.1 {
            break;
        }
        input = &input[consumed..];
    }
    loop {
        out.reserve(4096);
        let before = c.total_out();
        c.compress_vec(&[], &mut out, FlushCompress::Sync).unwrap();
        if c.total_out() == before {
            break;
        }
    }
    out.truncate(out.len() - 4);
    out
}

#[test]
fn feed_frames_become_block_keyed_arrivals() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut buf = vec![0u8; 4096];
        let n = stream.read(&mut buf).unwrap();
        let req = String::from_utf8_lossy(&buf[..n]).to_string();
        let key = req
            .lines()
            .find(|l| l.to_lowercase().starts_with("sec-websocket-key:"))
            .map(|l| l.split(':').nth(1).unwrap().trim().to_string())
            .unwrap();
        let mut h = Sha1::new();
        h.update(key.as_bytes());
        h.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
        let accept = base64::engine::general_purpose::STANDARD.encode(h.finalize());
        let resp = format!(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\nSec-WebSocket-Extensions: permessage-deflate; server_no_context_takeover; client_no_context_takeover\r\n\r\n"
        );
        stream.write_all(resp.as_bytes()).unwrap();
        for seq in [5001u64, 5002, 5003] {
            let json = format!(
                r#"{{"version":1,"messages":[{{"sequenceNumber":{seq},"message":{{"header":{{"blockNumber":10}}}}}}]}}"#
            );
            let mut c = Compress::new_with_window_bits(Compression::default(), false, 15);
            let payload = deflate_sync(&mut c, json.as_bytes());
            let mut frame = vec![0xC1u8]; // fin + rsv1 + text
            assert!(payload.len() <= 125);
            frame.push(payload.len() as u8);
            frame.extend_from_slice(&payload);
            stream.write_all(&frame).unwrap();
            stream.flush().unwrap();
            std::thread::sleep(Duration::from_millis(30));
        }
        let mut dummy = [0u8; 128];
        while let Ok(n) = stream.read(&mut dummy) {
            if n == 0 {
                break;
            }
        }
    });

    let stop = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let (rx, handles) =
        spawn_feed_arrivals(format!("ws://127.0.0.1:{port}"), stop.clone(), counters.clone()).unwrap();
    let mut got = Vec::new();
    for _ in 0..3 {
        got.push(rx.recv_timeout(Duration::from_secs(5)).expect("arrival"));
    }
    stop.store(true, Ordering::Relaxed);
    for h in handles {
        let _ = h.join();
    }
    let _ = server.join();

    assert_eq!(got.iter().map(|g| g.0).collect::<Vec<_>>(), vec![5001, 5002, 5003]);
    assert!(got.windows(2).all(|w| w[1].1 >= w[0].1), "arrival stamps must be monotonic");
    let mut fa = FeedArrivals::new(-5000);
    for (seq, ns) in &got {
        fa.insert(*seq, *ns);
    }
    assert_eq!(fa.get(1), Some(got[0].1));
    assert_eq!(fa.get(3), Some(got[2].1));
    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 3);
}
