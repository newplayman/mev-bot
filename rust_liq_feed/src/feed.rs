//! L2 batch extraction logic adapted from rh_hotpath/src/feed.rs at da242df2.
pub const L2_MSG_KIND_BATCH: u8 = 3;
pub const L2_MSG_KIND_SIGNED_TX: u8 = 4;
pub const MAX_BATCH_NESTING_DEPTH: usize = 4;

/// Mirrors the upstream feed extractor. The caller also runs a strict validator so
/// malformed length prefixes fail closed instead of silently ending extraction.
pub fn extract_signed_tx_slices<'a>(raw: &'a [u8], depth: usize, out: &mut Vec<&'a [u8]>) {
    if raw.is_empty() || depth > MAX_BATCH_NESTING_DEPTH {
        return;
    }
    let kind = raw[0];
    if kind == L2_MSG_KIND_BATCH {
        let body = &raw[1..];
        let mut offset = 0;
        while offset + 8 <= body.len() {
            let length = u64::from_be_bytes(body[offset..offset + 8].try_into().unwrap()) as usize;
            offset += 8;
            if offset + length > body.len() {
                break;
            }
            let segment = &body[offset..offset + length];
            offset += length;
            extract_signed_tx_slices(segment, depth + 1, out);
        }
    } else if kind == L2_MSG_KIND_SIGNED_TX {
        let raw_tx = &raw[1..];
        if !raw_tx.is_empty() {
            out.push(raw_tx);
        }
    }
}
