//! Round 5: live-shadow startup windows must be stamped with the live engine's startup monotonic
//! clock, not the synthetic `block * 1e9` replay clock (which sits ~1e3x in the future relative to
//! the recorded `recv_ns`, so fee confirmations never aged out in replay while they did live).
use rh_replay::clock::ClockMode;
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, parse_rfc3339_utc_epoch};
use rh_replay::pipeline::{Pipeline, V3_ONCHAIN_FEE_MAX_AGE_S};
use rh_replay::rpc::TapeRpc;
use std::path::Path;

#[test]
fn rfc3339_parse_matches_known_epoch() {
    // 2026-10-06T12:04:48.219071229+00:00 (run3 corpus meta) == 1791288288.219071229
    let e = parse_rfc3339_utc_epoch("2026-10-06T12:04:48.219071229+00:00").unwrap();
    assert!((e - 1_791_288_288.219_071_2).abs() < 1e-6, "got {e}");
    assert_eq!(parse_rfc3339_utc_epoch("1970-01-01T00:00:00Z"), Some(0.0));
    assert!(parse_rfc3339_utc_epoch("2026-10-06T12:04:48+02:00").is_none());
}

type Row = (u64, Option<u64>);

fn startup_windows(startup: Option<u64>) -> Option<(u64, Vec<Row>)> {
    let dir = std::env::var("RH_DET_RUN3_DIR").unwrap_or_else(|_| {
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3".to_string()
    });
    let dir = Path::new(&dir);
    let tape = dir.join("out/tape.0.jsonl.gz");
    let watchlist = dir.join("live_watchlist.json");
    if !tape.exists() || !watchlist.exists() {
        eprintln!("[SKIP] run3 data not found at {}", dir.display());
        return None;
    }
    let wl = load_watchlist(&watchlist).expect("watchlist");
    let cfg = Config { clock: ClockMode::Recorded, ..Default::default() };
    let tape_rpc = TapeRpc::from_file(&tape).expect("tape");
    let mut pl = Pipeline::new(
        &cfg,
        &wl,
        Some(Box::new(tape_rpc)),
        Default::default(),
        Default::default(),
        None,
    );
    pl.startup_mono_ns = startup;
    let first_block = 81_616_244u64; // run3 corpus meta bootstrap_pinned_block
    pl.run_eager_bootstrap(first_block);
    let mut rows: Vec<Row> = Vec::new();
    for (pid, props) in &wl.pool_props {
        let on_fee_venue = props
            .venue
            .as_ref()
            .map(|v| wl.v3_onchain_venues.contains(&v.trim().to_lowercase()))
            .unwrap_or(false);
        if !on_fee_venue {
            continue;
        }
        if let Some(w) = pl.lss.windows.get(&pid.to_hex()) {
            if w.window.initialized && w.window.onchain_fee_pips.is_some() {
                rows.push((
                    w.window.last_refresh_monotonic_ns.unwrap_or(u64::MAX),
                    w.window.fee_last_confirmed_monotonic_ns,
                ));
            }
        }
    }
    Some((first_block, rows))
}

#[test]
fn startup_windows_use_live_startup_clock() {
    // Recorded run3 clock domain: recv_ns ~ 9.33e13 ns.
    let t0 = 93_313_000_000_000u64;
    let Some((first_block, with)) = startup_windows(Some(t0)) else { return };
    assert!(!with.is_empty(), "no on-chain-fee windows initialised from the tape");
    for (last_refresh, fee_conf) in &with {
        assert_eq!(*last_refresh, 0, "live workers build windows with now_ns = 0");
        assert_eq!(*fee_conf, Some(t0), "fee confirmation must carry the live startup clock");
    }
    // 601 s after startup every such window is stale (V3_ONCHAIN_FEE_MAX_AGE_S = 600).
    let now = t0 + 601_000_000_000;
    let max_age = (V3_ONCHAIN_FEE_MAX_AGE_S * 1e9) as u64;
    assert!(with.iter().all(|(_, f)| now - f.unwrap() > max_age));

    // Without the startup clock (old behaviour) the stamp is block * 1e9 -> never stale.
    let (_, without) = startup_windows(None).unwrap();
    for (_, fee_conf) in &without {
        assert_eq!(*fee_conf, Some(first_block * 1_000_000_000));
    }
    assert!(without.iter().all(|(_, f)| now < f.unwrap()), "old stamp lies in the future of the recorded clock");
}
