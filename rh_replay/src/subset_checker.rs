//! Checker verifying Acceptance criteria ① and ② for `--orders-per-log best1`:
//! ① Subset property: for every log, the order chosen by best1 belongs to the set of orders
//!    the old code (`all`) built for that log, and is the one with max expected_net
//!    under the deterministic tie rule (expected_net desc, pool_cheap asc, pool_expensive asc, direction asc).
//! ② Normalized byte identity: apart from order payload presence and "order_suppressed_best1"
//!    gate outcome marker, decisions.jsonl records are 100% equivalent.

use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

#[derive(Debug, Default, Clone)]
pub struct SubsetCheckReport {
    pub total_logs_compared: u64,
    pub total_signals_compared: u64,
    pub logs_with_orders_all: u64,
    pub logs_with_orders_best1: u64,
    pub total_orders_all: u64,
    pub total_orders_best1: u64,
    pub dropped_orders_count: u64,
    pub sum_expected_net_all: f64,
    pub sum_expected_net_best1: f64,
    pub sum_expected_net_dropped: f64,
    pub subset_violations: u64,
    pub tie_rule_violations: u64,
    pub byte_identity_violations: u64,
    pub first_error: Option<String>,
}

impl SubsetCheckReport {
    pub fn is_success(&self) -> bool {
        self.subset_violations == 0
            && self.tie_rule_violations == 0
            && self.byte_identity_violations == 0
            && self.first_error.is_none()
    }

    pub fn print_summary(&self) {
        println!("============================================================");
        println!("             BEST1 SUBSET & EQUIVALENCE REPORT              ");
        println!("============================================================");
        println!("Total logs compared:              {}", self.total_logs_compared);
        println!("Total signals compared:           {}", self.total_signals_compared);
        println!("Logs producing orders (all):       {}", self.logs_with_orders_all);
        println!("Logs producing orders (best1):     {}", self.logs_with_orders_best1);
        println!("Total orders built (all):         {}", self.total_orders_all);
        println!("Total orders built (best1):       {}", self.total_orders_best1);
        println!("Dropped orders count:             {}", self.dropped_orders_count);
        println!("Sum expected_net_usd (all):       ${:.6}", self.sum_expected_net_all);
        println!("Sum expected_net_usd (best1):     ${:.6}", self.sum_expected_net_best1);
        println!("Sum expected_net_usd (dropped):   ${:.6}", self.sum_expected_net_dropped);
        println!("Subset violations:                {}", self.subset_violations);
        println!("Tie-rule violations:              {}", self.tie_rule_violations);
        println!("Byte-identity violations:         {}", self.byte_identity_violations);
        if let Some(err) = &self.first_error {
            println!("First error encountered:          {}", err);
        }
        let status = if self.is_success() { "PASSED" } else { "FAILED" };
        println!("Status:                           {}", status);
        println!("============================================================");
    }
}

fn parse_hex_float_val(v: &serde_json::Value) -> f64 {
    if let Some(s) = v.as_str() {
        rh_core::types::parse_hex_float(s).unwrap_or(0.0)
    } else {
        v.as_f64().unwrap_or(0.0)
    }
}

fn normalize_order_value(v: &serde_json::Value) -> serde_json::Value {
    let mut cloned = v.clone();
    if let serde_json::Value::Object(ref mut map) = cloned {
        for state_key in ["pool_state_cheap_pre_quote", "pool_state_expensive_pre_quote"] {
            if let Some(serde_json::Value::Object(ref mut st_map)) = map.get_mut(state_key) {
                st_map.remove("updated_wall_utc");
            }
        }
    }
    cloned
}

#[derive(Debug)]
#[allow(dead_code)]
struct CandidateOrderInfo {
    sig_idx: usize,
    pool_cheap: String,
    pool_expensive: String,
    direction: u8,
    expected_net_usd: f64,
    order_val: serde_json::Value,
}

impl CandidateOrderInfo {
    fn is_preferred(&self, other: &Self) -> bool {
        match other.expected_net_usd.total_cmp(&self.expected_net_usd) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        match self.pool_cheap.cmp(&other.pool_cheap) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        match self.pool_expensive.cmp(&other.pool_expensive) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        self.direction < other.direction
    }
}

pub fn check_best1_subset_decisions_files(
    all_path: &Path,
    best1_path: &Path,
) -> Result<SubsetCheckReport, String> {
    let f_all = File::open(all_path)
        .map_err(|e| format!("Cannot open all decisions {}: {}", all_path.display(), e))?;
    let f_best1 = File::open(best1_path)
        .map_err(|e| format!("Cannot open best1 decisions {}: {}", best1_path.display(), e))?;

    let reader_all = BufReader::new(f_all);
    let reader_best1 = BufReader::new(f_best1);

    let mut lines_all = reader_all.lines();
    let mut lines_best1 = reader_best1.lines();

    let mut report = SubsetCheckReport::default();
    let mut line_no = 0u64;

    loop {
        line_no += 1;
        let l_all = lines_all.next();
        let l_b1 = lines_best1.next();

        match (l_all, l_b1) {
            (None, None) => break,
            (Some(_), None) => {
                return Err(format!(
                    "Line count mismatch at line {}: all has more lines than best1",
                    line_no
                ));
            }
            (None, Some(_)) => {
                return Err(format!(
                    "Line count mismatch at line {}: best1 has more lines than all",
                    line_no
                ));
            }
            (Some(res_a), Some(res_b)) => {
                let text_a = res_a.map_err(|e| format!("Read err all at line {}: {}", line_no, e))?;
                let text_b = res_b.map_err(|e| format!("Read err best1 at line {}: {}", line_no, e))?;

                let v_a: serde_json::Value = serde_json::from_str(&text_a)
                    .map_err(|e| format!("JSON parse err all at line {}: {}", line_no, e))?;
                let v_b: serde_json::Value = serde_json::from_str(&text_b)
                    .map_err(|e| format!("JSON parse err best1 at line {}: {}", line_no, e))?;

                report.total_logs_compared += 1;

                // Check top-level metadata identity
                let blk_a = v_a.get("block").and_then(|v| v.as_u64());
                let blk_b = v_b.get("block").and_then(|v| v.as_u64());
                let idx_a = v_a.get("logIndex").and_then(|v| v.as_u64());
                let idx_b = v_b.get("logIndex").and_then(|v| v.as_u64());

                if blk_a != blk_b || idx_a != idx_b {
                    let err = format!(
                        "Log alignment mismatch at line {}: all=({:?},{:?}), best1=({:?},{:?})",
                        line_no, blk_a, idx_a, blk_b, idx_b
                    );
                    if report.first_error.is_none() {
                        report.first_error = Some(err.clone());
                    }
                    report.byte_identity_violations += 1;
                    return Err(err);
                }

                if v_a.get("applied") != v_b.get("applied")
                    || v_a.get("skip_reason") != v_b.get("skip_reason")
                    || v_a.get("applied_jobs") != v_b.get("applied_jobs")
                {
                    let err = format!("Top-level metadata mismatch at block {:?} line {}", blk_a, line_no);
                    if report.first_error.is_none() {
                        report.first_error = Some(err);
                    }
                    report.byte_identity_violations += 1;
                }

                let sigs_a = v_a.get("signals").and_then(|v| v.as_array());
                let sigs_b = v_b.get("signals").and_then(|v| v.as_array());

                match (sigs_a, sigs_b) {
                    (None, None) => {}
                    (Some(sa), Some(sb)) => {
                        if sa.len() != sb.len() {
                            let err = format!(
                                "Signals len mismatch at block {:?} line {}: all={}, best1={}",
                                blk_a, line_no, sa.len(), sb.len()
                            );
                            if report.first_error.is_none() {
                                report.first_error = Some(err);
                            }
                            report.byte_identity_violations += 1;
                            continue;
                        }
                        report.total_signals_compared += sa.len() as u64;

                        // Identify candidate orders in `all`
                        let mut all_orders: Vec<CandidateOrderInfo> = Vec::new();
                        for (s_idx, s) in sa.iter().enumerate() {
                            let outcome = s.get("gate_outcome").and_then(|v| v.as_str()).unwrap_or("");
                            if outcome == "order" {
                                if let Some(ord_val) = s.get("order") {
                                    if !ord_val.is_null() {
                                        let pc = s.get("pool_cheap").and_then(|v| v.as_str()).unwrap_or("").to_string();
                                        let pe = s.get("pool_expensive").and_then(|v| v.as_str()).unwrap_or("").to_string();
                                        let dir = ord_val.get("direction").and_then(|v| v.as_u64()).unwrap_or(0) as u8;
                                        let net_usd = parse_hex_float_val(ord_val.get("est_net_profit_usd").unwrap_or(&serde_json::Value::Null));
                                        all_orders.push(CandidateOrderInfo {
                                            sig_idx: s_idx,
                                            pool_cheap: pc,
                                            pool_expensive: pe,
                                            direction: dir,
                                            expected_net_usd: net_usd,
                                            order_val: ord_val.clone(),
                                        });
                                    }
                                }
                            }
                        }

                        // Identify orders in `best1`
                        let mut best1_orders: Vec<CandidateOrderInfo> = Vec::new();
                        for (s_idx, s) in sb.iter().enumerate() {
                            let outcome = s.get("gate_outcome").and_then(|v| v.as_str()).unwrap_or("");
                            if outcome == "order" {
                                if let Some(ord_val) = s.get("order") {
                                    if !ord_val.is_null() {
                                        let pc = s.get("pool_cheap").and_then(|v| v.as_str()).unwrap_or("").to_string();
                                        let pe = s.get("pool_expensive").and_then(|v| v.as_str()).unwrap_or("").to_string();
                                        let dir = ord_val.get("direction").and_then(|v| v.as_u64()).unwrap_or(0) as u8;
                                        let net_usd = parse_hex_float_val(ord_val.get("est_net_profit_usd").unwrap_or(&serde_json::Value::Null));
                                        best1_orders.push(CandidateOrderInfo {
                                            sig_idx: s_idx,
                                            pool_cheap: pc,
                                            pool_expensive: pe,
                                            direction: dir,
                                            expected_net_usd: net_usd,
                                            order_val: ord_val.clone(),
                                        });
                                    }
                                }
                            }
                        }

                        if !all_orders.is_empty() {
                            report.logs_with_orders_all += 1;
                        }
                        if !best1_orders.is_empty() {
                            report.logs_with_orders_best1 += 1;
                        }
                        report.total_orders_all += all_orders.len() as u64;
                        report.total_orders_best1 += best1_orders.len() as u64;

                        for o in &all_orders {
                            report.sum_expected_net_all += o.expected_net_usd;
                        }
                        for o in &best1_orders {
                            report.sum_expected_net_best1 += o.expected_net_usd;
                        }

                        // Determine expected winner among all_orders
                        let expected_winner_idx = if all_orders.is_empty() {
                            None
                        } else {
                            let mut win_pos = 0;
                            for (pos, cand) in all_orders.iter().enumerate().skip(1) {
                                if cand.is_preferred(&all_orders[win_pos]) {
                                    win_pos = pos;
                                }
                            }
                            Some(all_orders[win_pos].sig_idx)
                        };

                        // Verify best1 has at most 1 order
                        if best1_orders.len() > 1 {
                            let err = format!(
                                "Best1 built {} (> 1) orders at block {:?} line {}",
                                best1_orders.len(), blk_a, line_no
                            );
                            if report.first_error.is_none() {
                                report.first_error = Some(err);
                            }
                            report.subset_violations += 1;
                        }

                        // Check each signal slot
                        for (s_idx, (sa_sig, sb_sig)) in sa.iter().zip(sb.iter()).enumerate() {
                            let pc_a = sa_sig.get("pool_cheap");
                            let pc_b = sb_sig.get("pool_cheap");
                            let pe_a = sa_sig.get("pool_expensive");
                            let pe_b = sb_sig.get("pool_expensive");
                            let est_a = sa_sig.get("estimate");
                            let est_b = sb_sig.get("estimate");
                            let outcome_a = sa_sig.get("gate_outcome").and_then(|v| v.as_str()).unwrap_or("");
                            let outcome_b = sb_sig.get("gate_outcome").and_then(|v| v.as_str()).unwrap_or("");

                            if pc_a != pc_b || pe_a != pe_b {
                                let err = format!(
                                    "Pool mismatch at block {:?} logIndex {:?} signal {}: all=({:?},{:?}), b1=({:?},{:?})",
                                    blk_a, idx_a, s_idx, pc_a, pe_a, pc_b, pe_b
                                );
                                if report.first_error.is_none() {
                                    report.first_error = Some(err);
                                }
                                report.byte_identity_violations += 1;
                            }

                            if est_a != est_b {
                                let err = format!(
                                    "Estimate mismatch at block {:?} logIndex {:?} signal {}",
                                    blk_a, idx_a, s_idx
                                );
                                if report.first_error.is_none() {
                                    report.first_error = Some(err);
                                }
                                report.byte_identity_violations += 1;
                            }

                            let is_all_order = outcome_a == "order" && sa_sig.get("order").is_some() && !sa_sig.get("order").unwrap().is_null();

                            if is_all_order {
                                let is_winner = expected_winner_idx == Some(s_idx);
                                if is_winner {
                                    // Winner must be built in best1
                                    if outcome_b != "order" {
                                        let err = format!(
                                            "Expected winner at signal {} not marked 'order' in best1 (got {})",
                                            s_idx, outcome_b
                                        );
                                        if report.first_error.is_none() {
                                            report.first_error = Some(err);
                                        }
                                        report.tie_rule_violations += 1;
                                    }
                                    let ord_a = sa_sig.get("order");
                                    let ord_b = sb_sig.get("order");
                                    if ord_a != ord_b {
                                        let norm_a = ord_a.map(normalize_order_value);
                                        let norm_b = ord_b.map(normalize_order_value);
                                        if norm_a != norm_b {
                                            let mut diffs = Vec::new();
                                            if let (Some(oa), Some(ob)) = (norm_a.as_ref().and_then(|v| v.as_object()), norm_b.as_ref().and_then(|v| v.as_object())) {
                                                for (k, va) in oa {
                                                    if let Some(vb) = ob.get(k) {
                                                        if va != vb {
                                                            diffs.push(format!("{}: all={:?} vs b1={:?}", k, va, vb));
                                                        }
                                                    } else {
                                                        diffs.push(format!("missing in b1: {}", k));
                                                    }
                                                }
                                                for k in ob.keys() {
                                                    if !oa.contains_key(k) {
                                                        diffs.push(format!("missing in all: {}", k));
                                                    }
                                                }
                                            }
                                            let err = format!(
                                                "Winner order payload differs between all and best1 at signal {}: diffs=[{}]",
                                                s_idx, diffs.join("; ")
                                            );
                                            if report.first_error.is_none() {
                                                report.first_error = Some(err);
                                            }
                                            report.subset_violations += 1;
                                        }
                                    }
                                } else {
                                    // Non-winner must be suppressed
                                    if outcome_b != "order_suppressed_best1" {
                                        let err = format!(
                                            "Candidate at signal {} expected 'order_suppressed_best1', got {}",
                                            s_idx, outcome_b
                                        );
                                        if report.first_error.is_none() {
                                            report.first_error = Some(err);
                                        }
                                        report.byte_identity_violations += 1;
                                    }
                                    if let Some(ord_b) = sb_sig.get("order") {
                                        if !ord_b.is_null() {
                                            let err = format!(
                                                "Suppressed signal {} in best1 carries non-null order payload",
                                                s_idx
                                            );
                                            if report.first_error.is_none() {
                                                report.first_error = Some(err);
                                            }
                                            report.byte_identity_violations += 1;
                                        }
                                    }
                                    // Track dropped order expected net
                                    let dropped_net = parse_hex_float_val(sa_sig.get("order").unwrap().get("est_net_profit_usd").unwrap_or(&serde_json::Value::Null));
                                    report.sum_expected_net_dropped += dropped_net;
                                    report.dropped_orders_count += 1;
                                }
                            } else {
                                // Non-order signal must be byte-identical
                                if outcome_a != outcome_b {
                                    let err = format!(
                                        "Non-order outcome differs at signal {}: all={}, best1={}",
                                        s_idx, outcome_a, outcome_b
                                    );
                                    if report.first_error.is_none() {
                                        report.first_error = Some(err);
                                    }
                                    report.byte_identity_violations += 1;
                                }
                                if sa_sig.get("order") != sb_sig.get("order") {
                                    let err = format!(
                                        "Non-order signal has differing order field at signal {}",
                                        s_idx
                                    );
                                    if report.first_error.is_none() {
                                        report.first_error = Some(err);
                                    }
                                    report.byte_identity_violations += 1;
                                }
                            }
                        }
                    }
                    _ => {
                        let err = format!("Signal structure mismatch at line {}", line_no);
                        if report.first_error.is_none() {
                            report.first_error = Some(err);
                        }
                        report.byte_identity_violations += 1;
                    }
                }
            }
        }
    }

    Ok(report)
}
