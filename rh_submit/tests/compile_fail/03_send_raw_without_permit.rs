use rh_sender::Sender;
use rh_sender::types::SignedRawTx;

fn main() {
    // Attempting to call send_raw without a valid Permit type MUST fail to compile.
    let mut sender: Sender = unsafe { std::mem::zeroed() };
    let tx = SignedRawTx {
        order_id: "test".to_string(),
        tx_hash: "0x123".to_string(),
        nonce: 0,
        raw_bytes: vec![],
        timestamp_max: None,
    };

    // Passing a non-Permit type violates type signature
    let _ = sender.send_raw(&tx, None, &"not_a_permit", false);
}
