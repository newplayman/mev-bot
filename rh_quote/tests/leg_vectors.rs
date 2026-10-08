use rh_core::v2_math::V2FeeResolution;
use rh_quote::*;
use ruint::aliases::U256;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::BufReader;



#[test]
fn test_leg_vectors() {
    let file = File::open("tests/vectors/leg_vectors.json")
        .expect("Failed to open leg_vectors.json");
    let reader = BufReader::new(file);

    // Custom deserialization to handle renamed fields
    let val: serde_json::Value = serde_json::from_reader(reader).unwrap();
    let arr = val.as_array().expect("Expected JSON array");

    let total = arr.len();
    let mut passed = 0;

    for item in arr {
        let t = item["t"].as_str().unwrap();
        let ain = U256::from_str_radix(item["ain"].as_str().unwrap(), 10).unwrap();
        let expected_ok = item["ok"].as_bool().unwrap();
        let expected_reason = item["reason"].as_str().unwrap();
        let expected_aout = U256::from_str_radix(item["aout"].as_str().unwrap(), 10).unwrap();
        let expected_tc = item["tc"].as_u64().unwrap() as usize;

        if t == "v2" {
            let rin = U256::from_str_radix(item["rin"].as_str().unwrap(), 10).unwrap();
            let rout = U256::from_str_radix(item["rout"].as_str().unwrap(), 10).unwrap();
            let fn_val = item["fn"].as_u64().unwrap() as u32;
            let fd_val = item["fd"].as_u64().unwrap() as u32;
            let fok = item["fok"].as_bool().unwrap();
            let fver = item["fver"].as_bool().unwrap();

            let fee_res = V2FeeResolution {
                ok: fok,
                reason: if fok { "OK".to_string() } else { "FEE_ERR".to_string() },
                fee_numerator: fn_val,
                fee_denominator: fd_val,
                source: "test".to_string(),
                verified: fver,
            };

            let res = quote_leg_v2(Some(rin), Some(rout), ain, &fee_res);
            assert_eq!(res.ok, expected_ok, "v2 ok mismatch for ain={ain}");
            assert_eq!(res.reason, expected_reason, "v2 reason mismatch");
            assert_eq!(res.amount_out, expected_aout, "v2 amount_out mismatch");
            assert_eq!(res.ticks_crossed, expected_tc, "v2 ticks_crossed mismatch");
            assert_eq!(res.sqrt_price_after, None);
        } else {
            let sp = U256::from_str_radix(item["sp"].as_str().unwrap(), 10).unwrap();
            let tick = item["tick"].as_i64().unwrap() as i32;
            let liq = U256::from_str_radix(item["liq"].as_str().unwrap(), 10).unwrap();
            let fee = item["fee"].as_u64().unwrap() as u32;
            let ts = item["ts"].as_i64().unwrap() as i32;
            let zfo = item["zfo"].as_bool().unwrap();
            let wb = item["wb"].as_bool().unwrap();

            let win_obj = &item["win"];
            let mut ticks_map = BTreeMap::new();
            for tick_pair in win_obj["ticks"].as_array().unwrap() {
                let t_val = tick_pair[0].as_i64().unwrap() as i32;
                let net_val = tick_pair[1].as_str().unwrap().parse::<i128>().unwrap();
                ticks_map.insert(t_val, net_val);
            }

            let win = LocalTickWindow {
                ticks: ticks_map.into(),
                min_observed_tick: win_obj["min"].as_i64().unwrap() as i32,
                max_observed_tick: win_obj["max"].as_i64().unwrap() as i32,
                tick_spacing: win_obj["ts"].as_i64().unwrap() as i32,
                fee_pips: win_obj["fee"].as_u64().unwrap() as u32,
                initialized: win_obj["init"].as_bool().unwrap(),
                init_reason: win_obj["r"].as_str().unwrap().to_string(),
                ..Default::default()
            };

            let res = quote_leg_v3_v4(Some(sp), Some(tick), Some(liq), fee, Some(ts), &win, zfo, ain, wb);
            assert_eq!(res.ok, expected_ok, "v3 ok mismatch");
            assert_eq!(res.reason, expected_reason, "v3 reason mismatch");
            assert_eq!(res.amount_out, expected_aout, "v3 amount_out mismatch");
            assert_eq!(res.ticks_crossed, expected_tc, "v3 ticks_crossed mismatch");

            let expected_spa = item["spa"]
                .as_str()
                .map(|s| U256::from_str_radix(s, 10).unwrap());
            assert_eq!(res.sqrt_price_after, expected_spa, "v3 sqrt_price_after mismatch");
        }

        passed += 1;
    }

    println!("leg {}/{} passed", passed, total);
    assert_eq!(passed, total);
}
