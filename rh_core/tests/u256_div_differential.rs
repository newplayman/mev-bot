use rh_core::types::u256_div_to_f64;
use ruint::aliases::U256;
use std::process::Command;

#[test]
fn test_u256_div_to_f64_100k_differential_with_python() {
    let python_code = r#"
import random, struct, sys

records = []
# 50,000 completely random 256-bit pairs
for _ in range(50000):
    a = random.randint(1, (1 << 256) - 1)
    b = random.randint(1, (1 << 256) - 1)
    f = a / b
    records.append((a, b, f))

# 50,000 structured near-ties and exact ties (> 2^53)
for _ in range(50000):
    b = random.randint(1, 1 << 120) * 2
    q = random.randint(1 << 52, (1 << 53) - 1)
    rem = (b // 2) + random.choice([-1, 0, 1])
    a = q * b + rem
    if a < (1 << 256):
        f = a / b
        records.append((a, b, f))

out = bytearray()
for a, b, f in records:
    out.extend(a.to_bytes(32, 'big'))
    out.extend(b.to_bytes(32, 'big'))
    out.extend(struct.pack('>d', f))

sys.stdout.buffer.write(out)
"#;

    let output = Command::new("python3")
        .arg("-c")
        .arg(python_code)
        .output()
        .expect("Failed to execute python3 for differential test");

    assert!(output.status.success(), "Python script failed");
    let data = output.stdout;
    let record_size = 72;
    let count = data.len() / record_size;
    assert!(
        count >= 100_000,
        "Expected at least 100,000 differential test cases, got {}",
        count
    );

    for chunk in data.chunks_exact(record_size) {
        let a = U256::from_be_slice(&chunk[0..32]);
        let b = U256::from_be_slice(&chunk[32..64]);
        let exp_bits = u64::from_be_bytes(chunk[64..72].try_into().unwrap());
        let res = u256_div_to_f64(a, b);
        assert_eq!(
            res.to_bits(),
            exp_bits,
            "Differential mismatch on a={}, b={}",
            a,
            b
        );
    }
}
