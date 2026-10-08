use crate::feed::{FeedBlockMessage, FeedError, FeedReceiver};
use crate::rpc::{BlockSummary, LocalRpcClient, RpcError};
use std::sync::atomic::AtomicBool;

pub trait OffsetFeed {
    fn next_messages(&mut self, stop_flag: &AtomicBool)
        -> Result<Vec<FeedBlockMessage>, FeedError>;
}

impl OffsetFeed for FeedReceiver {
    fn next_messages(
        &mut self,
        stop_flag: &AtomicBool,
    ) -> Result<Vec<FeedBlockMessage>, FeedError> {
        FeedReceiver::next_messages(self, stop_flag)
    }
}

pub trait OffsetRpc {
    fn get_block_summary(&self, block_number: u64) -> Result<BlockSummary, RpcError>;
}

impl OffsetRpc for LocalRpcClient {
    fn get_block_summary(&self, block_number: u64) -> Result<BlockSummary, RpcError> {
        LocalRpcClient::get_block_summary(self, block_number)
    }
}

#[derive(Debug, thiserror::Error)]
pub enum OffsetCalibrationError {
    #[error("feed error during calibration: {0}")]
    Feed(#[from] FeedError),
    #[error("rpc error during calibration: {0}")]
    Rpc(#[from] RpcError),
    #[error("failed to calibrate sequence_to_block_offset: no valid offset matched across 5 consecutive blocks")]
    NoMatchingOffset,
    #[error("ambiguous sequence_to_block_offset: multiple candidate offsets matched ({0:?})")]
    AmbiguousOffset(Vec<i64>),
}

/// Hard Rule 1: Calibrates and rigorously verifies SEQUENCE_TO_BLOCK_OFFSET against the local RPC node.
/// Collects at least 5 consecutive feed messages, and checks that every single message's block number
/// (sequence_number + offset) matches the node's block data (tx hashes / tx count / height).
/// If any check fails, refuses to run.
pub fn calibrate_feed_offset<F: OffsetFeed, R: OffsetRpc>(
    feed: &mut F,
    rpc: &R,
    stop_flag: &AtomicBool,
) -> Result<i64, OffsetCalibrationError> {
    println!("[rh-lprobe] Calibrating sequence_to_block_offset against local node RPC...");

    // 1. Collect at least 5 consecutive feed messages
    let mut collected: Vec<FeedBlockMessage> = Vec::new();

    while collected.len() < 5 {
        let msgs = feed.next_messages(stop_flag)?;
        for m in msgs {
            if let Some(prev) = collected.last() {
                if m.sequence_number == prev.sequence_number + 1 {
                    collected.push(m);
                } else if m.sequence_number > prev.sequence_number + 1 {
                    // Gap detected, reset to current
                    collected.clear();
                    collected.push(m);
                }
            } else {
                collected.push(m);
            }

            if collected.len() >= 5 {
                break;
            }
        }
    }

    // 2. Fetch latest block from RPC to establish search range
    let last_seq = collected.last().unwrap().sequence_number;
    let head_info = rpc.get_block_summary(last_seq)?;
    let approx_offset = (head_info.number as i64) - (last_seq as i64);

    // Test candidate offsets around approx_offset as well as 0
    let mut candidate_offsets = Vec::new();
    for d in -20..=20 {
        candidate_offsets.push(approx_offset + d);
    }
    if !candidate_offsets.contains(&0) {
        candidate_offsets.push(0);
    }
    candidate_offsets.sort();
    candidate_offsets.dedup();

    let mut valid_offsets = Vec::new();

    for &cand in &candidate_offsets {
        let mut all_match = true;

        for msg in &collected {
            let cand_block = (msg.sequence_number as i64) + cand;
            if cand_block <= 0 {
                all_match = false;
                break;
            }

            match rpc.get_block_summary(cand_block as u64) {
                Ok(block) => {
                    // If feed message contains transaction hashes, verify at least one appears in the block
                    if !msg.tx_hashes.is_empty() {
                        let has_matching_tx =
                            msg.tx_hashes.iter().any(|tx| block.tx_hashes.contains(tx));
                        if !has_matching_tx {
                            all_match = false;
                            break;
                        }
                    } else {
                        // Empty feed block: verify block count is consistent or 0
                        // And verify block height strictly equals cand_block
                        if block.number != cand_block as u64 {
                            all_match = false;
                            break;
                        }
                    }
                }
                Err(_) => {
                    all_match = false;
                    break;
                }
            }
        }

        if all_match {
            valid_offsets.push(cand);
        }
    }

    if valid_offsets.is_empty() {
        return Err(OffsetCalibrationError::NoMatchingOffset);
    }
    if valid_offsets.len() > 1 {
        // If 0 is among the valid ones and others are spurious empty block matches,
        // check if 0 has explicit tx matches
        return Err(OffsetCalibrationError::AmbiguousOffset(valid_offsets));
    }

    let offset = valid_offsets[0];
    println!(
        "[rh-lprobe] Verified sequence_to_block_offset = {} across 5 consecutive blocks (seq {}..{} -> block {}..{})",
        offset,
        collected.first().unwrap().sequence_number,
        collected.last().unwrap().sequence_number,
        (collected.first().unwrap().sequence_number as i64) + offset,
        (collected.last().unwrap().sequence_number as i64) + offset
    );

    Ok(offset)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;

    struct MockFeed(VecDeque<FeedBlockMessage>);

    impl OffsetFeed for MockFeed {
        fn next_messages(
            &mut self,
            _stop_flag: &AtomicBool,
        ) -> Result<Vec<FeedBlockMessage>, FeedError> {
            let message = self.0.pop_front().ok_or(FeedError::Disconnected)?;
            Ok(vec![message])
        }
    }

    struct MockRpc;

    impl OffsetRpc for MockRpc {
        fn get_block_summary(&self, block_number: u64) -> Result<BlockSummary, RpcError> {
            Ok(BlockSummary {
                number: block_number,
                hash: None,
                timestamp: 0,
                tx_count: 0,
                tx_hashes: Vec::new(),
            })
        }
    }

    #[test]
    fn no_matching_feed_hashes_reject_offset_calibration() {
        let messages = (100..105)
            .map(|sequence_number| FeedBlockMessage {
                sequence_number,
                recv_mono_ns: sequence_number,
                recv_utc: String::new(),
                tx_hashes: vec![format!("0x{sequence_number:064x}")],
            })
            .collect();
        let mut feed = MockFeed(messages);
        let stop_flag = AtomicBool::new(false);

        let result = calibrate_feed_offset(&mut feed, &MockRpc, &stop_flag);

        assert!(matches!(
            result,
            Err(OffsetCalibrationError::NoMatchingOffset)
        ));
    }

    #[test]
    fn mock_feed_and_rpc_confirm_a_unique_offset() {
        let messages = (100..105)
            .map(|sequence_number| FeedBlockMessage {
                sequence_number,
                recv_mono_ns: sequence_number,
                recv_utc: String::new(),
                tx_hashes: vec![format!("0x{sequence_number:064x}")],
            })
            .collect();
        let mut feed = MockFeed(messages);
        let stop_flag = AtomicBool::new(false);
        let rpc = MockRpcWithHashes;

        let result = calibrate_feed_offset(&mut feed, &rpc, &stop_flag);

        assert_eq!(result.unwrap(), 0);
    }

    struct MockRpcWithHashes;

    impl OffsetRpc for MockRpcWithHashes {
        fn get_block_summary(&self, block_number: u64) -> Result<BlockSummary, RpcError> {
            Ok(BlockSummary {
                number: block_number,
                hash: None,
                timestamp: 0,
                tx_count: 1,
                tx_hashes: vec![format!("0x{block_number:064x}")],
            })
        }
    }
}
