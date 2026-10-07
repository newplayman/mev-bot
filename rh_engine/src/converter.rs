use rh_hotpath::event::{encode_hex_bytes, encode_hex_prefixed, NodeFullLog};
use rh_replay::types::RawLog;
use serde_json::Value;

/// Converts a NodeFullLog into rh_replay::types::RawLog with explicit wall time.
pub fn node_full_log_to_raw_log_with_wall(log: &NodeFullLog, recv_wall: Option<f64>) -> RawLog {
    RawLog {
        block_hash: log.block_hash.map(|hash| encode_hex_prefixed(&hash)),
        address: Some(encode_hex_prefixed(&log.address)),
        topics: log.topics.iter().map(encode_hex_prefixed).collect(),
        data: Some(encode_hex_bytes(&log.data)),
        block_number: Some(Value::String(format!("0x{:x}", log.block))),
        log_index: Some(Value::String(format!("0x{:x}", log.log_index))),
        transaction_index: Some(Value::String(format!("0x{:x}", log.tx_index))),
        transaction_hash: Some(encode_hex_prefixed(&log.tx_hash)),
        removed: Some(log.removed),
        recv_ns: Some(log.recv_ns),
        recv_wall,
        // Bits are not available from NodeFullLog directly; the corpus writer stores them.
        recv_wall_bits: None,
    }
}

/// Converts a NodeFullLog into rh_replay::types::RawLog.
/// All hex strings use lowercase 0x, and quantities (blockNumber, logIndex, transactionIndex)
/// are formatted as 0x-hex strings matching eth_subscribe output.
pub fn node_full_log_to_raw_log(log: &NodeFullLog) -> RawLog {
    node_full_log_to_raw_log_with_wall(log, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_converter_node_full_log_to_raw_log() {
        let log = NodeFullLog {
            recv_ns: 1000,
            recv_wall_bits: None,
            parsed_ns: 2000,
            block: 100,
            tx_hash: [0x11; 32],
            tx_index: 3,
            log_index: 7,
            address: [0xaa; 20],
            topic0: [0xbb; 32],
            removed: false,
            data_len: 4,
            topics: vec![[0xbb; 32], [0xcc; 32]],
            data: vec![0x01, 0x02, 0x03, 0x04],
            block_hash: Some([0xdd; 32]),
        };

        let raw = node_full_log_to_raw_log(&log);
        assert_eq!(
            raw.address.as_deref(),
            Some("0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        );
        assert_eq!(raw.topics.len(), 2);
        assert_eq!(raw.data.as_deref(), Some("0x01020304"));
        assert_eq!(
            raw.block_number,
            Some(Value::String("0x64".to_string()))
        );
        assert_eq!(
            raw.log_index,
            Some(Value::String("0x7".to_string()))
        );
        assert_eq!(
            raw.transaction_index,
            Some(Value::String("0x3".to_string()))
        );
        assert_eq!(raw.removed, Some(false));

        // Test decode
        let decoded = raw.decode().expect("raw log must decode cleanly");
        assert_eq!(decoded.block, 100);
        assert_eq!(decoded.log_index, 7);
        assert_eq!(decoded.tx_index, 3);
        assert_eq!(decoded.address, [0xaa; 20]);
        assert_eq!(decoded.topics.len(), 2);
        assert_eq!(decoded.topics[0], [0xbb; 32]);
        assert_eq!(decoded.topics[1], [0xcc; 32]);
        assert_eq!(decoded.data, vec![0x01, 0x02, 0x03, 0x04]);
        assert!(!decoded.removed);
    }
}
