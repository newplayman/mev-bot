use rh_core::types::PoolMeta;
use rh_core::v2_math::{compute_v2_amount_out, get_v2_amount_out, resolve_v2_fee, V2FeeTable};
use ruint::aliases::U256;
use serde::Deserialize;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;
use std::str::FromStr;

#[derive(Deserialize)]
struct RawMeta {
    factory: Option<String>,
    fee: Option<i64>,
}

#[derive(Deserialize)]
struct RawFeeResolution {
    ok: bool,
    reason: String,
    fee_numerator: u32,
    fee_denominator: u32,
    source: String,
    verified: bool,
}

#[derive(Deserialize)]
struct VectorEntry {
    k: String, // "res" or "cmp"
    meta: Option<RawMeta>,
    #[serde(rename = "in")]
    amount_in: String,
    rin: String,
    rout: String,
    num: Option<u32>,
    den: Option<u32>,
    res: Option<RawFeeResolution>,
    out: Option<String>,
    err: Option<String>,
}

#[test]
fn test_v2_math_differential_vectors() {
    let vector_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("vectors")
        .join("v2_math.json");
    let file = File::open(&vector_path).expect("Could not open v2_math.json");
    let reader = BufReader::new(file);
    let entries: Vec<VectorEntry> = serde_json::from_reader(reader).expect("Failed to parse v2_math.json");

    let total = entries.len();
    assert!(total >= 20000, "Vector count below threshold: {}", total);

    let fee_table = V2FeeTable::default_table();
    let mut pass_count = 0usize;

    for (i, entry) in entries.iter().enumerate() {
        let amount_in = U256::from_str(&entry.amount_in).unwrap();
        let reserve_in = U256::from_str(&entry.rin).unwrap();
        let reserve_out = U256::from_str(&entry.rout).unwrap();

        if entry.k == "res" {
            let raw_m = entry.meta.as_ref().unwrap();
            let factory_bytes = raw_m.factory.as_ref().and_then(|s| {
                let clean = s.strip_prefix("0x").unwrap_or(s);
                if clean.len() == 40 {
                    let mut b = [0u8; 20];
                    hex::decode_to_slice(clean, &mut b).ok().map(|_| b)
                } else {
                    None
                }
            });

            let fee_u32 = raw_m.fee.and_then(|f| if (0..10_000).contains(&f) { Some(f as u32) } else { None });

            let pool_meta = PoolMeta {
                token0: [0u8; 20],
                token1: [0u8; 20],
                fee: fee_u32,
                is_v3: false,
                is_v4: false,
                tick_spacing: None,
                hooks: None,
                usd_volume: None,
                factory: factory_bytes,
            };

            let resolution = resolve_v2_fee(&pool_meta, Some(&fee_table));
            let exp_res = entry.res.as_ref().unwrap();

            assert_eq!(
                resolution.ok, exp_res.ok,
                "Case {}: fee resolution ok mismatch: {} != {}",
                i, resolution.ok, exp_res.ok
            );
            assert_eq!(
                resolution.reason, exp_res.reason,
                "Case {}: fee resolution reason mismatch: '{}' != '{}'",
                i, resolution.reason, exp_res.reason
            );
            assert_eq!(
                resolution.fee_numerator, exp_res.fee_numerator,
                "Case {}: numerator mismatch",
                i
            );
            assert_eq!(
                resolution.fee_denominator, exp_res.fee_denominator,
                "Case {}: denominator mismatch",
                i
            );
            assert_eq!(
                resolution.source, exp_res.source,
                "Case {}: source mismatch: '{}' != '{}'",
                i, resolution.source, exp_res.source
            );
            assert_eq!(
                resolution.verified, exp_res.verified,
                "Case {}: verified mismatch",
                i
            );

            if resolution.ok {
                let out = get_v2_amount_out(amount_in, reserve_in, reserve_out, &resolution).unwrap();
                let exp_out = U256::from_str(entry.out.as_ref().unwrap()).unwrap();
                assert_eq!(
                    out, exp_out,
                    "Case {}: amount_out mismatch: {} != {}",
                    i, out, exp_out
                );
            } else {
                let res_err = get_v2_amount_out(amount_in, reserve_in, reserve_out, &resolution);
                assert!(res_err.is_err(), "Case {}: expected error, got Ok", i);
                assert_eq!(
                    res_err.unwrap_err(),
                    *entry.err.as_ref().unwrap(),
                    "Case {}: error string mismatch",
                    i
                );
            }
        } else if entry.k == "cmp" {
            let f_num = entry.num.unwrap();
            let f_den = entry.den.unwrap();
            let out = compute_v2_amount_out(amount_in, reserve_in, reserve_out, f_num, f_den).unwrap();
            let exp_out = U256::from_str(entry.out.as_ref().unwrap()).unwrap();
            assert_eq!(
                out, exp_out,
                "Case {}: compute_v2_amount_out mismatch: {} != {}",
                i, out, exp_out
            );
        }

        pass_count += 1;
    }

    println!("v2_math pass count: {}/{}", pass_count, total);
    assert_eq!(pass_count, total);
}
