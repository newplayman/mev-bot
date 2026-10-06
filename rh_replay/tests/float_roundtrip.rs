#[derive(serde::Deserialize)]
struct NumberField {
    value: f64,
}

#[test]
fn serde_json_float_roundtrip_matches_std_for_struct_and_value_paths() {
    let samples = [
        "1791288288.2644517", "0.1", "1.0000000000000002",
        "1.2345678901234567", "1.2345678901234565", "12345678901234567",
        "0.12345678901234567", "9.999999999999999e-20", "2.2250738585072011e-308",
        "5e-324", "1.7976931348623157e308", "-0.0", "9007199254740991",
        "9007199254740993", "1.0000000000000001", "2.2250738585072014e-308",
        "-1791288288.2644517",
    ];
    for token in samples {
        let expected = token.parse::<f64>().unwrap().to_bits();
        assert_eq!(serde_json::from_str::<f64>(token).unwrap().to_bits(), expected, "scalar {token}");
        let wrapped: NumberField = serde_json::from_str(&format!(r#"{{"value":{token}}}"#)).unwrap();
        assert_eq!(wrapped.value.to_bits(), expected, "struct {token}");
        let value: serde_json::Value = serde_json::from_str(token).unwrap();
        assert_eq!(value.as_f64().unwrap().to_bits(), expected, "Value {token}");
    }
}
