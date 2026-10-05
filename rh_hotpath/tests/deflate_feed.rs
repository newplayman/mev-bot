use flate2::{Compress, Compression, FlushCompress};
use rh_hotpath::event::HotpathEvent;
use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
use rh_hotpath::health::HealthTracker;
use rh_hotpath::stats::LiveCounters;
use rh_hotpath::ws::{WebSocket, WsError};
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

fn compress_raw_deflate_sync(compressor: &mut Compress, data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut input = data;
    while !input.is_empty() {
        out.reserve(4096);
        let before = (compressor.total_in(), compressor.total_out());
        compressor.compress_vec(input, &mut out, FlushCompress::None).unwrap();
        let consumed = (compressor.total_in() - before.0) as usize;
        if consumed == 0 && compressor.total_out() == before.1 {
            break;
        }
        input = &input[consumed..];
    }
    loop {
        out.reserve(4096);
        let before = compressor.total_out();
        compressor.compress_vec(&[], &mut out, FlushCompress::Sync).unwrap();
        if compressor.total_out() == before {
            break;
        }
    }
    assert!(out.ends_with(&[0x00, 0x00, 0xff, 0xff]));
    out.truncate(out.len() - 4);
    out
}

fn send_server_frame<W: Write>(writer: &mut W, fin: bool, rsv1: bool, opcode: u8, payload: &[u8]) {
    let mut hdr = Vec::new();
    let mut b0 = opcode;
    if fin {
        b0 |= 0x80;
    }
    if rsv1 {
        b0 |= 0x40;
    }
    hdr.push(b0);

    let len = payload.len();
    if len <= 125 {
        hdr.push(len as u8);
    } else if len <= 65535 {
        hdr.push(126);
        hdr.extend_from_slice(&(len as u16).to_be_bytes());
    } else {
        hdr.push(127);
        hdr.extend_from_slice(&(len as u64).to_be_bytes());
    }
    writer.write_all(&hdr).unwrap();
    writer.write_all(payload).unwrap();
    writer.flush().unwrap();
}

#[test]
fn test_deflate_server_rejects_client_without_deflate() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut buf = vec![0u8; 4096];
        let n = stream.read(&mut buf).unwrap();
        let req = String::from_utf8_lossy(&buf[..n]);

        if !req.to_lowercase().contains("permessage-deflate") {
            let resp = "HTTP/1.1 400 Bad Request\r\n\
                        Connection: close\r\n\
                        Content-Length: 76\r\n\
                        \r\n\
                        Compression is required: offer permessage-deflate (or Arbitrum-permessage-deflate).";
            stream.write_all(resp.as_bytes()).unwrap();
            stream.flush().unwrap();
        } else {
            panic!("Client unexpectedly offered deflate in reject test");
        }
    });

    // Client connects with offer_pmd: false
    let conn_res = WebSocket::connect(
        &format!("ws://127.0.0.1:{}", port),
        &[],
        None,
        false, // Do NOT offer pmd
    );

    assert!(conn_res.is_err(), "Handshake must fail when server rejects client");
    match conn_res {
        Err(WsError::Handshake(err)) => {
            assert!(err.contains("400 Bad Request"));
            assert!(err.contains("Compression is required"));
        }
        Err(err) => panic!("Expected Handshake error with 400 Bad Request, got WsError: {}", err),
        Ok(_) => panic!("Expected Handshake error with 400 Bad Request, got Ok"),
    }

    server_handle.join().unwrap();
}

#[test]
fn test_deflate_feed_ingest_negotiates_and_parses_compressed_and_fragmented_frames() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut buf = vec![0u8; 4096];
        let n = stream.read(&mut buf).unwrap();
        let req = String::from_utf8_lossy(&buf[..n]);

        assert!(
            req.to_lowercase().contains("permessage-deflate"),
            "Client must offer permessage-deflate"
        );
        assert!(
            req.contains("Arbitrum-Feed-Client-Version: 2"),
            "Client must send Arbitrum-Feed-Client-Version"
        );

        // Find Sec-WebSocket-Key
        let key = req
            .lines()
            .find(|l| l.to_lowercase().starts_with("sec-websocket-key:"))
            .map(|l| l.split(':').nth(1).unwrap().trim())
            .unwrap();

        use base64::Engine;
        use sha1::{Digest, Sha1};
        let mut hasher = Sha1::new();
        hasher.update(key.as_bytes());
        hasher.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
        let accept = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());

        let resp = format!(
            "HTTP/1.1 101 Switching Protocols\r\n\
             Upgrade: websocket\r\n\
             Connection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\
             Sec-WebSocket-Extensions: permessage-deflate; server_no_context_takeover; client_no_context_takeover\r\n\
             \r\n",
            accept
        );
        stream.write_all(resp.as_bytes()).unwrap();
        stream.flush().unwrap();

        // Frame 1: Single compressed text frame
        let mut comp1 = Compress::new_with_window_bits(Compression::default(), false, 15);
        let json1 = r#"{"version":1,"messages":[{"sequenceNumber":999001,"message":{"header":{"blockNumber":10}}}]}"#;
        let compressed1 = compress_raw_deflate_sync(&mut comp1, json1.as_bytes());
        send_server_frame(&mut stream, true, true, 0x1, &compressed1);

        // Frame 2: Fragmented compressed text frame
        let mut comp2 = Compress::new_with_window_bits(Compression::default(), false, 15);
        let json2 = r#"{"version":1,"messages":[{"sequenceNumber":999002,"message":{"header":{"blockNumber":11}}}]}"#;
        let compressed2 = compress_raw_deflate_sync(&mut comp2, json2.as_bytes());
        let mid = compressed2.len() / 2;
        let frag_a = &compressed2[..mid];
        let frag_b = &compressed2[mid..];

        // Frag A: fin=false, rsv1=true, opcode=1 (Text)
        send_server_frame(&mut stream, false, true, 0x1, frag_a);
        // Frag B: fin=true, rsv1=false, opcode=0 (Continuation)
        send_server_frame(&mut stream, true, false, 0x0, frag_b);

        // Frame 3: Another compressed frame
        let mut comp3 = Compress::new_with_window_bits(Compression::default(), false, 15);
        let json3 = r#"{"version":1,"messages":[{"sequenceNumber":999003,"message":{"header":{"blockNumber":12}}}]}"#;
        let compressed3 = compress_raw_deflate_sync(&mut comp3, json3.as_bytes());
        send_server_frame(&mut stream, true, true, 0x1, &compressed3);

        // Keep socket open until client disconnects
        let mut dummy = [0u8; 128];
        while let Ok(n) = stream.read(&mut dummy) {
            if n == 0 {
                break;
            }
        }
    });

    let (tx, rx) = crossbeam_channel::unbounded();
    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let health = HealthTracker::new();

    let config = FeedIngestConfig {
        feed_url: format!("ws://127.0.0.1:{}", port),
        feed_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: Some(health.clone()),
        extra_root_certs: vec![],
    };

    let client_handle = thread::spawn(move || {
        run_feed_ingest(config);
    });

    // Receive message 1 (single compressed frame)
    let ev1 = rx.recv_timeout(Duration::from_secs(5)).expect("recv msg 1");
    match ev1 {
        HotpathEvent::FeedMsg(m) => {
            assert_eq!(m.seq, 999001);
            assert!(m.frame_compressed_bytes.is_some());
            assert!(m.frame_compressed_bytes.unwrap() > 0);
        }
        other => panic!("expected FeedMsg 1, got {:?}", other),
    }

    // Receive message 2 (fragmented compressed frame)
    let ev2 = rx.recv_timeout(Duration::from_secs(5)).expect("recv msg 2");
    match ev2 {
        HotpathEvent::FeedMsg(m) => {
            assert_eq!(m.seq, 999002);
            assert!(m.frame_compressed_bytes.is_some());
            assert!(m.frame_compressed_bytes.unwrap() > 0);
        }
        other => panic!("expected FeedMsg 2, got {:?}", other),
    }

    // Receive message 3
    let ev3 = rx.recv_timeout(Duration::from_secs(5)).expect("recv msg 3");
    match ev3 {
        HotpathEvent::FeedMsg(m) => {
            assert_eq!(m.seq, 999003);
            assert!(m.frame_compressed_bytes.is_some());
            assert!(m.frame_compressed_bytes.unwrap() > 0);
        }
        other => panic!("expected FeedMsg 3, got {:?}", other),
    }

    stop_flag.store(true, Ordering::Relaxed);
    let _ = client_handle.join();
    let _ = server_handle.join();

    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 3);
    assert_eq!(counters.feed_frames.load(Ordering::Relaxed), 3);
    assert!(health.is_healthy(true).is_ok());
}

#[test]
fn test_deflate_feed_ingest_with_context_takeover() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut buf = vec![0u8; 4096];
        let n = stream.read(&mut buf).unwrap();
        let req = String::from_utf8_lossy(&buf[..n]);

        let key = req
            .lines()
            .find(|l| l.to_lowercase().starts_with("sec-websocket-key:"))
            .map(|l| l.split(':').nth(1).unwrap().trim())
            .unwrap();

        use base64::Engine;
        use sha1::{Digest, Sha1};
        let mut hasher = Sha1::new();
        hasher.update(key.as_bytes());
        hasher.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
        let accept = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());

        // Context takeover: no server_no_context_takeover parameter!
        let resp = format!(
            "HTTP/1.1 101 Switching Protocols\r\n\
             Upgrade: websocket\r\n\
             Connection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\
             Sec-WebSocket-Extensions: permessage-deflate\r\n\
             \r\n",
            accept
        );
        stream.write_all(resp.as_bytes()).unwrap();
        stream.flush().unwrap();

        // Single continuous compressor across messages (context takeover!)
        let mut compressor = Compress::new_with_window_bits(Compression::default(), false, 15);

        let json1 = r#"{"version":1,"messages":[{"sequenceNumber":888001,"message":{"header":{"blockNumber":100}}}]}"#;
        let comp1 = compress_raw_deflate_sync(&mut compressor, json1.as_bytes());
        send_server_frame(&mut stream, true, true, 0x1, &comp1);

        let json2 = r#"{"version":1,"messages":[{"sequenceNumber":888002,"message":{"header":{"blockNumber":101}}}]}"#;
        // comp2 relies on the history dictionary from json1!
        let comp2 = compress_raw_deflate_sync(&mut compressor, json2.as_bytes());
        send_server_frame(&mut stream, true, true, 0x1, &comp2);

        let mut dummy = [0u8; 128];
        while let Ok(n) = stream.read(&mut dummy) {
            if n == 0 {
                break;
            }
        }
    });

    let (tx, rx) = crossbeam_channel::unbounded();
    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let health = HealthTracker::new();

    let config = FeedIngestConfig {
        feed_url: format!("ws://127.0.0.1:{}", port),
        feed_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: Some(health.clone()),
        extra_root_certs: vec![],
    };

    let client_handle = thread::spawn(move || {
        run_feed_ingest(config);
    });

    let ev1 = rx.recv_timeout(Duration::from_secs(5)).expect("recv msg 1");
    match ev1 {
        HotpathEvent::FeedMsg(m) => assert_eq!(m.seq, 888001),
        other => panic!("expected FeedMsg 1, got {:?}", other),
    }

    let ev2 = rx.recv_timeout(Duration::from_secs(5)).expect("recv msg 2");
    match ev2 {
        HotpathEvent::FeedMsg(m) => assert_eq!(m.seq, 888002),
        other => panic!("expected FeedMsg 2, got {:?}", other),
    }

    stop_flag.store(true, Ordering::Relaxed);
    let _ = client_handle.join();
    let _ = server_handle.join();

    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 2);
    assert!(health.is_healthy(true).is_ok());
}

#[test]
fn test_offline_tls_deflate_feed_ingest() {
    let _ = rustls::crypto::ring::default_provider().install_default();

    // 1. Generate TLS self-signed cert
    let cert_key = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_string()])
        .expect("rcgen cert generation");
    let cert_der = CertificateDer::from(cert_key.cert.der().to_vec());
    let key_der = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(cert_key.key_pair.serialize_der()));

    let server_config = rustls::ServerConfig::builder_with_provider(
        Arc::new(rustls::crypto::ring::default_provider())
    )
    .with_safe_default_protocol_versions()
    .expect("safe protocols")
    .with_no_client_auth()
    .with_single_cert(vec![cert_der.clone()], key_der)
    .expect("valid server cert");

    let server_config = Arc::new(server_config);
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        let (tcp_stream, _) = listener.accept().unwrap();
        let conn = rustls::ServerConnection::new(server_config).unwrap();
        let mut tls_stream = rustls::StreamOwned::new(conn, tcp_stream);

        let mut buf = vec![0u8; 4096];
        let n = tls_stream.read(&mut buf).unwrap();
        let req = String::from_utf8_lossy(&buf[..n]);

        assert!(req.to_lowercase().contains("permessage-deflate"));

        let key = req
            .lines()
            .find(|l| l.to_lowercase().starts_with("sec-websocket-key:"))
            .map(|l| l.split(':').nth(1).unwrap().trim())
            .unwrap();

        use base64::Engine;
        use sha1::{Digest, Sha1};
        let mut hasher = Sha1::new();
        hasher.update(key.as_bytes());
        hasher.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
        let accept = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());

        let resp = format!(
            "HTTP/1.1 101 Switching Protocols\r\n\
             Upgrade: websocket\r\n\
             Connection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\
             Sec-WebSocket-Extensions: permessage-deflate; server_no_context_takeover; client_no_context_takeover\r\n\
             \r\n",
            accept
        );
        tls_stream.write_all(resp.as_bytes()).unwrap();
        tls_stream.flush().unwrap();

        let mut comp = Compress::new_with_window_bits(Compression::default(), false, 15);
        let json = r#"{"version":1,"messages":[{"sequenceNumber":777001,"message":{"header":{"blockNumber":50}}}]}"#;
        let compressed = compress_raw_deflate_sync(&mut comp, json.as_bytes());
        send_server_frame(&mut tls_stream, true, true, 0x1, &compressed);

        let mut dummy = [0u8; 128];
        while let Ok(n) = tls_stream.read(&mut dummy) {
            if n == 0 {
                break;
            }
        }
    });

    let (tx, rx) = crossbeam_channel::unbounded();
    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let health = HealthTracker::new();

    let config = FeedIngestConfig {
        feed_url: format!("wss://127.0.0.1:{}", port),
        feed_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: Some(health.clone()),
        extra_root_certs: vec![cert_der],
    };

    let client_handle = thread::spawn(move || {
        run_feed_ingest(config);
    });

    let ev = rx.recv_timeout(Duration::from_secs(5)).expect("recv TLS deflate msg");
    match ev {
        HotpathEvent::FeedMsg(m) => {
            assert_eq!(m.seq, 777001);
            assert!(m.frame_compressed_bytes.is_some());
        }
        other => panic!("expected FeedMsg, got {:?}", other),
    }

    stop_flag.store(true, Ordering::Relaxed);
    let _ = client_handle.join();
    let _ = server_handle.join();

    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 1);
    assert!(health.is_healthy(true).is_ok());
}
