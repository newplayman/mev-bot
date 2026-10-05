use rh_ctl::Permit;
use std::sync::atomic::AtomicBool;

fn main() {
    let flag = AtomicBool::new(false);
    let order = rh_ctl::gate::CheckOrder {
        order_id: "fake".to_string(),
        quote_block: 0,
        head_block: 0,
        now_unix: 0.0,
        nonce: 0,
        worst_case_wei: 0,
    };
    // Attempting to construct Permit outside rh_ctl MUST fail
    // because struct has private fields.
    let _permit = Permit {
        order: &order,
        lease_id_bytes: [0u8; 64],
        lease_id_len: 0,
        committed: true,
        committed_tx_hash: None,
        in_flight_ref: &flag,
        _private: (),
    };
}
