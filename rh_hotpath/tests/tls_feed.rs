use rh_hotpath::event::HotpathEvent;
use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
use rh_hotpath::health::HealthTracker;
use rh_hotpath::stats::LiveCounters;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

#[test]
fn test_offline_end_to_end_tls_feed_ingest() {
    let _ = rustls::crypto::ring::default_provider().install_default();

    // 1. Generate self-signed certificate with rcgen
    let subject_alt_names = vec!["127.0.0.1".to_string(), "localhost".to_string()];
    let cert_key = rcgen::generate_simple_self_signed(subject_alt_names)
        .expect("rcgen self-signed generation must succeed");

    let cert_der_bytes = cert_key.cert.der().to_vec();
    let cert_der = CertificateDer::from(cert_der_bytes);
    let key_der_bytes = cert_key.key_pair.serialize_der();
    let key_der = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key_der_bytes));

    // 2. Setup TLS server
    let server_config = rustls::ServerConfig::builder_with_provider(
        Arc::new(rustls::crypto::ring::default_provider())
    )
    .with_safe_default_protocol_versions()
    .expect("safe protocols")
    .with_no_client_auth()
    .with_single_cert(vec![cert_der.clone()], key_der)
    .expect("valid server cert");

    let server_config = Arc::new(server_config);
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind listener");
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        let (tcp_stream, _) = listener.accept().expect("accept tcp connection");
        let conn = rustls::ServerConnection::new(server_config).expect("tls server conn");
        let tls_stream = rustls::StreamOwned::new(conn, tcp_stream);
        let mut ws = tungstenite::accept(tls_stream).expect("ws accept");

        let frame = r#"{"version":1,"messages":[{"sequenceNumber":888123,"message":{"header":{"blockNumber":200}}}]}"#;
        ws.write(tungstenite::Message::Text(frame.into())).expect("ws write");
        ws.flush().expect("ws flush");

        // Keep open while client reads
        while ws.read().is_ok() {}
    });

    // 3. Connect client with extra_root_certs override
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

    // 4. Assert feed frame received over TLS
    let event = rx
        .recv_timeout(Duration::from_secs(5))
        .expect("Must receive feed frame over TLS within 5s");

    match event {
        HotpathEvent::FeedMsg(m) => {
            assert_eq!(m.seq, 888123);
            assert_eq!(m.n_msgs_in_frame, 1);
        }
        other => panic!("Expected FeedMsg event, got {:?}", other),
    }

    // 5. Clean shutdown
    stop_flag.store(true, Ordering::Relaxed);
    let _ = client_handle.join();
    let _ = server_handle.join();

    assert!(health.is_healthy(true).is_ok(), "Client must be healthy upon normal stop");
    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 1);
}

#[test]
fn test_tls_verification_rejects_untrusted_cert() {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let subject_alt_names = vec!["127.0.0.1".to_string(), "localhost".to_string()];
    let cert_key = rcgen::generate_simple_self_signed(subject_alt_names)
        .expect("rcgen self-signed generation must succeed");

    let cert_der = CertificateDer::from(cert_key.cert.der().to_vec());
    let key_der = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(cert_key.key_pair.serialize_der()));

    let server_config = rustls::ServerConfig::builder_with_provider(
        Arc::new(rustls::crypto::ring::default_provider())
    )
    .with_safe_default_protocol_versions()
    .expect("safe protocols")
    .with_no_client_auth()
    .with_single_cert(vec![cert_der], key_der)
    .expect("valid server cert");

    let server_config = Arc::new(server_config);
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind listener");
    let port = listener.local_addr().unwrap().port();

    let server_handle = thread::spawn(move || {
        // Accept and attempt handshake; client should fail TLS validation
        if let Ok((tcp_stream, _)) = listener.accept() {
            if let Ok(conn) = rustls::ServerConnection::new(server_config) {
                let tls_stream = rustls::StreamOwned::new(conn, tcp_stream);
                let _ = tungstenite::accept(tls_stream);
            }
        }
    });

    let (tx, rx) = crossbeam_channel::unbounded();
    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let health = HealthTracker::new();

    // Note: extra_root_certs is empty! Verification must reject self-signed cert
    let config = FeedIngestConfig {
        feed_url: format!("wss://127.0.0.1:{}", port),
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

    // Client must NOT receive any message because TLS verification rejected the certificate
    let res = rx.recv_timeout(Duration::from_millis(500));
    assert!(res.is_err(), "Must not receive any message without trusted root");

    stop_flag.store(true, Ordering::Relaxed);
    let _ = client_handle.join();
    let _ = server_handle.join();

    assert_eq!(counters.feed_msgs.load(Ordering::Relaxed), 0);
}

