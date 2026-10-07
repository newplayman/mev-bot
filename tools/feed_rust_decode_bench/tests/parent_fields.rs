use feed_rust_decode_bench::decode_and_recover_single_tx;
use alloy_primitives::{hex, U256};
#[test]
fn parent_180_exact_hash_sender_and_fields() {
 let p=std::env::var("T005_REF_PATH").expect("parent reference path");
 let rows:Vec<serde_json::Value>=serde_json::from_reader(std::fs::File::open(p).unwrap()).unwrap();
 assert_eq!(rows.len(),180);
 for r in rows {
  let raw=hex::decode(r["raw"].as_str().unwrap().trim_start_matches("0x")).unwrap();
  let d=decode_and_recover_single_tx(&raw).unwrap();let e=&r["reference"];
  assert_eq!(format!("{:?}",d.tx_hash),e["tx_hash"].as_str().unwrap());
  assert_eq!(format!("{:?}",d.caller).to_lowercase(),e["from_address"].as_str().unwrap().to_lowercase());
  assert_eq!(d.to.map(|a|format!("{:?}",a).to_lowercase()),e["to_address"].as_str().map(str::to_lowercase));
  assert_eq!(d.nonce,e["nonce"].as_str().unwrap().parse::<u64>().unwrap());
  assert_eq!(d.gas_limit,e["gas_limit"].as_str().unwrap().parse::<u64>().unwrap());
  assert_eq!(d.value,U256::from_str_radix(e["value"].as_str().unwrap(),10).unwrap());
  assert_eq!(d.tx_type,e["tx_type"].as_str().unwrap().parse::<u8>().unwrap());
  assert_eq!(d.chain_id,e["chain_id"].as_str().map(|s|s.parse::<u64>().unwrap()));
  assert_eq!(format!("0x{}",hex::encode(&d.input)),e["input_data"].as_str().unwrap());
  let fee=e["max_fee_per_gas"].as_str().or_else(||e["gas_price"].as_str()).unwrap().parse::<u128>().unwrap();assert_eq!(d.gas_price,fee);
 }
}

#[test]
fn recognized_l1_control_has_no_ordinary_signed_transactions() {
 let frame=r#"{"messages":[{"sequenceNumber":1,"message":{"message":{"header":{"kind":12},"l2Msg":"AA=="}}}]}"#;
 let result=feed_rust_decode_bench::decode_raw_feed_frame(frame).unwrap();
 assert_eq!(result.signed_txs.len(),0);assert_eq!(result.unsupported_count,1);
}
#[test]
fn usize_max_batch_length_returns_error_without_wraparound() {
 let mut raw=vec![3];raw.extend_from_slice(&u64::MAX.to_be_bytes());
 let mut tx=Vec::new();let mut internal=0;let mut unknown=0;
 assert!(feed_rust_decode_bench::extract_l2_slices(&raw,0,&mut tx,&mut internal,&mut unknown).is_err());
}
