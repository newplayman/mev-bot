use serde_json::Value;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BaseTaxVerdict {
    Clear,
    Unknown,
    Stale,
    Nonzero,
}

/// Fail-closed base-tax classification shared by planning, submit parsing, and the adapter.
/// Each direction is a separate leg: both must carry finite JSON numbers equal to zero.
pub fn classify_base_tax(status: Option<&str>, order: &Value) -> BaseTaxVerdict {
    match status.unwrap_or("UNKNOWN").to_ascii_uppercase().as_str() {
        "STALE" => return BaseTaxVerdict::Stale,
        "NONZERO" => return BaseTaxVerdict::Nonzero,
        "KNOWN" => {}
        _ => return BaseTaxVerdict::Unknown,
    }

    let mut nonzero = false;
    for key in ["tax_deficit_bps_cheap", "tax_deficit_bps_expensive"] {
        let Some(value) = order.get(key) else { return BaseTaxVerdict::Unknown };
        let Some(number) = value.as_f64() else { return BaseTaxVerdict::Unknown };
        if !number.is_finite() { return BaseTaxVerdict::Unknown; }
        nonzero |= number.abs() > 0.0;
    }
    if nonzero { BaseTaxVerdict::Nonzero } else { BaseTaxVerdict::Clear }
}

#[cfg(test)]
mod tests {
    use super::{classify_base_tax, BaseTaxVerdict::*};
    use serde_json::json;

    #[test]
    fn base_tax_requires_two_real_zero_leg_deficits() {
        for order in [
            json!({"tax_deficit_bps_cheap": 0.0, "tax_deficit_bps_expensive": null, "tax_cost_usd": 0.0}),
            json!({"tax_deficit_bps_cheap": 0.0}),
            json!({"tax_deficit_bps_cheap": null, "tax_deficit_bps_expensive": null}),
            json!({"tax_deficit_bps_cheap": true, "tax_deficit_bps_expensive": 0.0}),
            json!({"tax_deficit_bps_cheap": "0", "tax_deficit_bps_expensive": 0.0}),
        ] { assert_eq!(classify_base_tax(Some("KNOWN"), &order), Unknown); }
        assert_eq!(classify_base_tax(Some("KNOWN"), &json!({"tax_deficit_bps_cheap": 0.0, "tax_deficit_bps_expensive": 0.0, "tax_cost_usd": 0.0})), Clear);
        assert_eq!(classify_base_tax(Some("KNOWN"), &json!({"tax_deficit_bps_cheap": 0.0, "tax_deficit_bps_expensive": 0.5})), Nonzero);
        assert_eq!(classify_base_tax(Some("OK"), &json!({"tax_deficit_bps_cheap": 0.0, "tax_deficit_bps_expensive": 0.0})), Unknown);
    }
}
