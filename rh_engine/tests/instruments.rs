//! The hot-thread invariants are only meaningful if the counters can actually move. These tests prove the
//! instruments are real (separate test binary: the RPC counter is process-global).

use rh_engine::live_rpc::{hot_thread_rpc_calls, LiveRpc, LiveRpcConfig};
use rh_replay::rpc::RpcClient;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::time::Duration;

fn one_shot_rpc() -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        if let Ok((mut s, _)) = l.accept() {
            let mut r = BufReader::new(s.try_clone().unwrap());
            let mut clen = 0usize;
            let mut line = String::new();
            let _ = r.read_line(&mut line);
            loop {
                let mut h = String::new();
                if r.read_line(&mut h).unwrap_or(0) == 0 || h.trim().is_empty() {
                    break;
                }
                if let Some((k, v)) = h.trim().split_once(':') {
                    if k.eq_ignore_ascii_case("content-length") {
                        clen = v.trim().parse().unwrap_or(0);
                    }
                }
            }
            let mut b = vec![0u8; clen];
            let _ = r.read_exact(&mut b);
            let body = r#"{"jsonrpc":"2.0","id":1,"result":"0x1"}"#;
            let _ = s.write_all(
                format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", body.len(), body).as_bytes(),
            );
        }
    });
    url
}

#[test]
fn hot_thread_rpc_counter_moves_only_on_a_flagged_thread() {
    let before = hot_thread_rpc_calls();
    // unflagged thread: no increment
    let url = one_shot_rpc();
    let mut rpc = LiveRpc::new(LiveRpcConfig {
        url,
        timeout: Duration::from_millis(500),
        allow_remote_rpc: false,
    })
    .unwrap();
    let _ = rpc.call_raw("eth_blockNumber", &[]);
    assert_eq!(hot_thread_rpc_calls(), before, "unflagged thread must not count");

    // flagged (hot) thread: increments, even if the call itself fails
    let url2 = one_shot_rpc();
    let mut rpc2 = LiveRpc::new(LiveRpcConfig {
        url: url2,
        timeout: Duration::from_millis(500),
        allow_remote_rpc: false,
    })
    .unwrap();
    rh_ctl::events::set_hot_path_thread(true);
    let _ = rpc2.call_raw("eth_blockNumber", &[]);
    rh_ctl::events::set_hot_path_thread(false);
    assert_eq!(hot_thread_rpc_calls(), before + 1, "flagged thread RPC must be counted");
}
