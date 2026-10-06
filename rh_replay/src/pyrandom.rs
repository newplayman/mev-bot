//! Bit-exact port of CPython's `random.Random(seed)` (MT19937 + `random()` + `uniform()`).
//!
//! The Python pipeline draws its scheduling jitter from `random.Random(42)`
//! (`pipe._jitter_rng`, see `tools/hotpath_oracle/oracle_dump.py::_make_pipeline_and_interceptor`):
//! one `uniform(-jit, jit)` per successfully installed window (refresh jitter) and one
//! `uniform(0, cd_jit)` per failed bootstrap (cooldown jitter). To reproduce *when* the Python
//! scheduler retries / refreshes a pool the draw sequence must be identical, hence this port.

const N: usize = 624;
const M: usize = 397;
const MATRIX_A: u32 = 0x9908_b0df;
const UPPER_MASK: u32 = 0x8000_0000;
const LOWER_MASK: u32 = 0x7fff_ffff;

pub struct PyRandom {
    mt: [u32; N],
    idx: usize,
}

impl PyRandom {
    /// `random.Random(seed)` for a non-negative integer seed that fits in 32 bits
    /// (CPython seeds MT via `init_by_array` over the 32-bit little-endian digits of `abs(seed)`).
    pub fn new(seed: u32) -> Self {
        let mut r = Self { mt: [0; N], idx: N };
        r.init_by_array(&[seed]);
        r
    }

    fn init_genrand(&mut self, s: u32) {
        self.mt[0] = s;
        for i in 1..N {
            let prev = self.mt[i - 1];
            self.mt[i] = 1_812_433_253u32
                .wrapping_mul(prev ^ (prev >> 30))
                .wrapping_add(i as u32);
        }
        self.idx = N;
    }

    fn init_by_array(&mut self, key: &[u32]) {
        self.init_genrand(19_650_218);
        let mut i = 1usize;
        let mut j = 0usize;
        let mut k = N.max(key.len());
        while k > 0 {
            let prev = self.mt[i - 1];
            self.mt[i] = (self.mt[i] ^ (prev ^ (prev >> 30)).wrapping_mul(1_664_525))
                .wrapping_add(key[j])
                .wrapping_add(j as u32);
            i += 1;
            j += 1;
            if i >= N {
                self.mt[0] = self.mt[N - 1];
                i = 1;
            }
            if j >= key.len() {
                j = 0;
            }
            k -= 1;
        }
        k = N - 1;
        while k > 0 {
            let prev = self.mt[i - 1];
            self.mt[i] = (self.mt[i] ^ (prev ^ (prev >> 30)).wrapping_mul(1_566_083_941))
                .wrapping_sub(i as u32);
            i += 1;
            if i >= N {
                self.mt[0] = self.mt[N - 1];
                i = 1;
            }
            k -= 1;
        }
        self.mt[0] = 0x8000_0000;
        self.idx = N;
    }

    fn genrand_u32(&mut self) -> u32 {
        if self.idx >= N {
            for kk in 0..(N - M) {
                let y = (self.mt[kk] & UPPER_MASK) | (self.mt[kk + 1] & LOWER_MASK);
                self.mt[kk] = self.mt[kk + M] ^ (y >> 1) ^ if y & 1 != 0 { MATRIX_A } else { 0 };
            }
            for kk in (N - M)..(N - 1) {
                let y = (self.mt[kk] & UPPER_MASK) | (self.mt[kk + 1] & LOWER_MASK);
                self.mt[kk] =
                    self.mt[kk + M - N] ^ (y >> 1) ^ if y & 1 != 0 { MATRIX_A } else { 0 };
            }
            let y = (self.mt[N - 1] & UPPER_MASK) | (self.mt[0] & LOWER_MASK);
            self.mt[N - 1] = self.mt[M - 1] ^ (y >> 1) ^ if y & 1 != 0 { MATRIX_A } else { 0 };
            self.idx = 0;
        }
        let mut y = self.mt[self.idx];
        self.idx += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^= y >> 18;
        y
    }

    /// `random.random()`: 53-bit float in [0, 1).
    pub fn random(&mut self) -> f64 {
        let a = (self.genrand_u32() >> 5) as f64;
        let b = (self.genrand_u32() >> 6) as f64;
        (a * 67_108_864.0 + b) * (1.0 / 9_007_199_254_740_992.0)
    }

    /// `random.uniform(a, b)` = `a + (b - a) * random()`.
    pub fn uniform(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.random()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(v: f64) -> String {
        crate::types::format_hex_float(v)
    }

    // Reference values produced by CPython: random.Random(42).random() x3 etc.
    #[test]
    fn matches_cpython_random() {
        let mut r = PyRandom::new(42);
        assert_eq!(hex(r.random()), "0x1.4762f307200c5p-1");
        assert_eq!(hex(r.random()), "0x1.99c6b5eeb2060p-6");
        assert_eq!(hex(r.random()), "0x1.19a1491f589dcp-2");
    }

    #[test]
    fn matches_cpython_uniform() {
        let mut r = PyRandom::new(42);
        assert_eq!(hex(r.uniform(-0.2, 0.2)), "0x1.c8dfacfa66b50p-5");
        assert_eq!(hex(r.uniform(-0.2, 0.2)), "-0x1.851c76e743e62p-3");
        assert_eq!(hex(r.uniform(-0.2, 0.2)), "-0x1.70978b010bd07p-4");
        assert_eq!(hex(r.uniform(0.0, 0.2)), "0x1.6db55e82fa34ap-5");
        assert_eq!(hex(r.uniform(0.0, 0.2)), "0x1.2da89a9ed9065p-3");
        assert_eq!(hex(r.uniform(0.0, 0.2)), "0x1.152d158c527afp-3");
    }

    #[test]
    fn matches_cpython_after_state_regeneration() {
        let mut r = PyRandom::new(42);
        for _ in 0..1000 {
            r.random();
        }
        assert_eq!(hex(r.random()), "0x1.96f4dff63c280p-4");
    }
}
