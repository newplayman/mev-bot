use rh_core::amm_state::PoolStateStore;
use rh_core::types::{parse_address, parse_b256, parse_hex_float, LogRef, PoolId, PoolMeta};
use smallvec::smallvec;
use std::collections::HashMap;

#[test]
fn test_three_real_ulp_cases_regression() {
    // 1. Setup metadata for the 3 pools
    let mut pool_meta = HashMap::new();

    // Pool 282: 0x8018ee3ad3c0321be0e69536733cd28e29564dd4 (V2)
    let p282 = parse_address("0x8018ee3ad3c0321be0e69536733cd28e29564dd4").unwrap();
    pool_meta.insert(
        PoolId::Address(p282),
        PoolMeta {
            token0: parse_address("0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap(),
            token1: parse_address("0x39dbed3a2bd333467115de45665cc57f813c4571").unwrap(),
            fee: Some(0),
            is_v3: false,
            is_v4: false,
            tick_spacing: None,
            hooks: None,
            usd_volume: Some(368487.9093056894),
            factory: Some(parse_address("0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f").unwrap()),
        },
    );

    // Pool 474: 0x126a9f6ee2e4be592c3520579ba9b48327a3d5e0 (V2)
    let p474 = parse_address("0x126a9f6ee2e4be592c3520579ba9b48327a3d5e0").unwrap();
    pool_meta.insert(
        PoolId::Address(p474),
        PoolMeta {
            token0: parse_address("0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap(),
            token1: parse_address("0x20024e485c0b22b42855589700721b28320a7777").unwrap(),
            fee: Some(0),
            is_v3: false,
            is_v4: false,
            tick_spacing: None,
            hooks: None,
            usd_volume: Some(4951795.733456376),
            factory: Some(parse_address("0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f").unwrap()),
        },
    );

    // Pool 973: 0x7a35168956f129c032ec035cc47383a605a71df0 (V3)
    let p973 = parse_address("0x7a35168956f129c032ec035cc47383a605a71df0").unwrap();
    pool_meta.insert(
        PoolId::Address(p973),
        PoolMeta {
            token0: parse_address("0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap(),
            token1: parse_address("0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap(),
            fee: Some(60),
            is_v3: true,
            is_v4: false,
            tick_spacing: None,
            hooks: None,
            usd_volume: Some(93478765.77484323),
            factory: Some(parse_address("0x16494a80e08bcb9285d87b67149d7b01774d82f8").unwrap()),
        },
    );

    let mut store = PoolStateStore::new(pool_meta);

    // Case 282: V2 Sync
    // data: 0x... r0=2932052195257437304, r1=20673642187031895135622
    let data_282 = hex::decode("00000000000000000000000000000000000000000000000028b0bdefd9394c78000000000000000000000000000000000000000000000460b86b63746ddcd586").unwrap();
    let topic_282 = parse_b256("0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1").unwrap();
    let log_282 = LogRef {
        address: p282,
        topics: smallvec![topic_282],
        data: &data_282,
        block: 0x4cd8521,
        log_index: 2,
        tx_index: 1,
        removed: false,
        tx_hash: parse_b256("0xdebce32c3af938cf243aca53c5292ce3705cc741750ce738f33ffe2f01341c6b").unwrap(),
    };
    let st_282 = store.update_from_log(&log_282, 1000).expect("Log 282 must apply");
    let exp_price_282 = parse_hex_float("0x1.b8ae97cd4752cp+12").unwrap();
    assert_eq!(
        st_282.price.to_bits(),
        exp_price_282.to_bits(),
        "Regression Case 282 price mismatch: got {:x}, expected {:x}",
        st_282.price.to_bits(),
        exp_price_282.to_bits()
    );

    // Case 474: V2 Swap
    // data: 0x... a0=581468180923060, a1=287058330368196622450
    let data_474 = hex::decode("000000000000000000000000000000000000000000000000000210d79c5f42b40000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000f8fbc0e91d5163872").unwrap();
    let topic_474_0 = parse_b256("0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822").unwrap();
    let topic_474_1 = parse_b256("0x0000000000000000000000008876789976decbfcbbbe364623c63652db8c0904").unwrap();
    let topic_474_2 = parse_b256("0x000000000000000000000000bc2347b694f64249df90db62badd709ecfa733bc").unwrap();
    let log_474 = LogRef {
        address: p474,
        topics: smallvec![topic_474_0, topic_474_1, topic_474_2],
        data: &data_474,
        block: 0x4cd857e,
        log_index: 7,
        tx_index: 1,
        removed: false,
        tx_hash: parse_b256("0x3df5ae1ecf234f57004c1f35aebe9797b3554697d25cd67754d31949c5832ce8").unwrap(),
    };
    let st_474 = store.update_from_log(&log_474, 2000).expect("Log 474 must apply");
    let exp_price_474 = parse_hex_float("0x1.e21b9f02c18c4p+18").unwrap();
    assert_eq!(
        st_474.price.to_bits(),
        exp_price_474.to_bits(),
        "Regression Case 474 price mismatch: got {:x}, expected {:x}",
        st_474.price.to_bits(),
        exp_price_474.to_bits()
    );

    // Case 973: V3 Swap
    // sqrtPriceX96 = 4125910755812219305734759
    let data_973 = hex::decode("ffffffffffffffffffffffffffffffffffffffffffffffffff4b257164fcf9bf00000000000000000000000000000000000000000000000000000000083aa1b80000000000000000000000000000000000000000000369b211fbaf26be3632670000000000000000000000000000000000000000000000000305cd2955f2f6abfffffffffffffffffffffffffffffffffffffffffffffffffffffffffffcfd6e").unwrap();
    let topic_973_0 = parse_b256("0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67").unwrap();
    let topic_973_1 = parse_b256("0x0000000000000000000000008971d5a8f950f021e97583855925b021bfae2b35").unwrap();
    let topic_973_2 = parse_b256("0x0000000000000000000000007dec8663bc55f3419a130fac7a7209b959ed8d90").unwrap();
    let log_973 = LogRef {
        address: p973,
        topics: smallvec![topic_973_0, topic_973_1, topic_973_2],
        data: &data_973,
        block: 0x4cd868f,
        log_index: 10,
        tx_index: 8,
        removed: false,
        tx_hash: parse_b256("0xb432022ba32fdf869b389962f0deede80371a8f99dddab913d763bf76e81cdc5").unwrap(),
    };
    let st_973 = store.update_from_log(&log_973, 3000).expect("Log 973 must apply");
    let exp_price_973 = parse_hex_float("0x1.74b9ff50727b2p-29").unwrap();
    assert_eq!(
        st_973.price.to_bits(),
        exp_price_973.to_bits(),
        "Regression Case 973 price mismatch: got {:x}, expected {:x}",
        st_973.price.to_bits(),
        exp_price_973.to_bits()
    );
}
