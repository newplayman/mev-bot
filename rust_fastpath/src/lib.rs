#[cfg(feature = "python")]
pub mod conversion;
pub mod local_quote;
pub mod seq_feed;
pub mod swapmath;
pub mod tickmath;

#[cfg(feature = "python")]
use conversion::{py_to_u256, u256_to_py};
#[cfg(feature = "python")]
use pyo3::exceptions::PyValueError;
#[cfg(feature = "python")]
use pyo3::prelude::*;
#[cfg(feature = "python")]
use pyo3::types::IntoPyDict;
#[cfg(feature = "python")]
use ruint::aliases::U256;
#[cfg(feature = "python")]
use std::collections::HashMap;

#[cfg(feature = "python")]
type DecodedL2Message = (
    Vec<String>,
    HashMap<u8, usize>,
    HashMap<u8, usize>,
    Option<String>,
);
#[cfg(feature = "python")]
type PyU256Tuple4<'py> = (
    Bound<'py, PyAny>,
    Bound<'py, PyAny>,
    Bound<'py, PyAny>,
    Bound<'py, PyAny>,
);
#[cfg(feature = "python")]
type PyQuoteLegResult<'py> = (bool, String, Bound<'py, PyAny>, usize, Bound<'py, PyAny>);

#[cfg(feature = "python")]
#[pyfunction]
fn decode_l2_msg_tx_hashes<'py>(
    py: Python<'py>,
    l2msg_b64: &str,
) -> DecodedL2Message {
    let b64_mod = match py.import("base64") {
        Ok(m) => m,
        Err(e) => {
            return (
                Vec::new(),
                HashMap::new(),
                HashMap::new(),
                Some(format!("{e:?}")),
            );
        }
    };
    let kwargs = match [("validate", false)].into_py_dict(py) {
        Ok(k) => k,
        Err(e) => {
            return (
                Vec::new(),
                HashMap::new(),
                HashMap::new(),
                Some(format!("{e:?}")),
            );
        }
    };
    let raw = match b64_mod.call_method("b64decode", (l2msg_b64,), Some(&kwargs)) {
        Ok(bytes_obj) => match bytes_obj.extract::<&[u8]>() {
            Ok(b) => b.to_vec(),
            Err(e) => {
                return (
                    Vec::new(),
                    HashMap::new(),
                    HashMap::new(),
                    Some(format!("{e:?}")),
                );
            }
        },
        Err(e) => {
            return (
                Vec::new(),
                HashMap::new(),
                HashMap::new(),
                Some(format!("{e:?}")),
            );
        }
    };
    let res = seq_feed::decode_l2_message_bytes_top(&raw);
    (
        res.tx_hashes,
        res.kind_counts,
        res.unsupported_kinds,
        res.decode_error,
    )
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_sqrt_ratio_at_tick<'py>(py: Python<'py>, tick: i32) -> PyResult<Bound<'py, PyAny>> {
    let ratio = tickmath::get_sqrt_ratio_at_tick(tick).map_err(PyValueError::new_err)?;
    u256_to_py(py, ratio)
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_tick_at_sqrt_ratio(sqrt_price_x96: &Bound<PyAny>) -> PyResult<i32> {
    let ratio = py_to_u256(sqrt_price_x96)?;
    tickmath::get_tick_at_sqrt_ratio(ratio).map_err(PyValueError::new_err)
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_amount0_delta<'py>(
    py: Python<'py>,
    sqrt_ratio_a: &Bound<'py, PyAny>,
    sqrt_ratio_b: &Bound<'py, PyAny>,
    liquidity: u128,
    round_up: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let a = py_to_u256(sqrt_ratio_a)?;
    let b = py_to_u256(sqrt_ratio_b)?;
    let res = swapmath::get_amount0_delta(a, b, liquidity, round_up);
    u256_to_py(py, res)
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_amount1_delta<'py>(
    py: Python<'py>,
    sqrt_ratio_a: &Bound<'py, PyAny>,
    sqrt_ratio_b: &Bound<'py, PyAny>,
    liquidity: u128,
    round_up: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let a = py_to_u256(sqrt_ratio_a)?;
    let b = py_to_u256(sqrt_ratio_b)?;
    let res = swapmath::get_amount1_delta(a, b, liquidity, round_up);
    u256_to_py(py, res)
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_next_sqrt_price_from_input<'py>(
    py: Python<'py>,
    sqrt_price: &Bound<'py, PyAny>,
    liquidity: u128,
    amount_in: &Bound<'py, PyAny>,
    zero_for_one: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let p = py_to_u256(sqrt_price)?;
    let amt = py_to_u256(amount_in)?;
    let res = swapmath::get_next_sqrt_price_from_input(p, liquidity, amt, zero_for_one);
    u256_to_py(py, res)
}

#[cfg(feature = "python")]
#[pyfunction]
fn get_next_sqrt_price_from_output<'py>(
    py: Python<'py>,
    sqrt_price: &Bound<'py, PyAny>,
    liquidity: u128,
    amount_out: &Bound<'py, PyAny>,
    zero_for_one: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let p = py_to_u256(sqrt_price)?;
    let amt = py_to_u256(amount_out)?;
    let res = swapmath::get_next_sqrt_price_from_output(p, liquidity, amt, zero_for_one)
        .map_err(PyValueError::new_err)?;
    u256_to_py(py, res)
}

#[cfg(feature = "python")]
#[pyfunction]
fn compute_swap_step<'py>(
    py: Python<'py>,
    sqrt_price_current: &Bound<'py, PyAny>,
    sqrt_price_target: &Bound<'py, PyAny>,
    liquidity: u128,
    amount_remaining: &Bound<'py, PyAny>,
    fee_pips: u32,
    zero_for_one: bool,
) -> PyResult<PyU256Tuple4<'py>> {
    let p_cur = py_to_u256(sqrt_price_current)?;
    let p_tgt = py_to_u256(sqrt_price_target)?;
    let rem = py_to_u256(amount_remaining)?;
    let (next_p, used_in, out, fee) =
        swapmath::compute_swap_step(p_cur, p_tgt, liquidity, rem, fee_pips, zero_for_one);
    Ok((
        u256_to_py(py, next_p)?,
        u256_to_py(py, used_in)?,
        u256_to_py(py, out)?,
        u256_to_py(py, fee)?,
    ))
}

#[cfg(feature = "python")]
// Preserve the established Python keyword and positional arguments.
#[allow(clippy::too_many_arguments)] // The explicit inputs are part of the public Python API.
#[pyfunction]
#[pyo3(signature = (sqrt_price_x96, tick, liquidity, fee_pips, tick_spacing, min_observed_tick, max_observed_tick, sorted_ticks, sorted_liq_nets, zero_for_one, amount_in, word_boundary_steps=false))]
fn quote_leg_v3_v4_step_loop<'py>(
    py: Python<'py>,
    sqrt_price_x96: &Bound<'py, PyAny>,
    tick: i32,
    liquidity: u128,
    fee_pips: u32,
    tick_spacing: Option<i32>,
    min_observed_tick: i32,
    max_observed_tick: i32,
    sorted_ticks: Vec<i32>,
    sorted_liq_nets: Vec<i128>,
    zero_for_one: bool,
    amount_in: &Bound<'py, PyAny>,
    word_boundary_steps: bool,
) -> PyResult<PyQuoteLegResult<'py>> {
    let price = py_to_u256(sqrt_price_x96)?;
    let amt = py_to_u256(amount_in)?;
    let res = local_quote::quote_leg_v3_v4_step_loop(
        price,
        tick,
        liquidity,
        fee_pips,
        tick_spacing,
        min_observed_tick,
        max_observed_tick,
        &sorted_ticks,
        &sorted_liq_nets,
        zero_for_one,
        amt,
        word_boundary_steps,
    );
    let out_py = if res.amount_out_neg && res.amount_out > U256::ZERO {
        let mag_py = u256_to_py(py, res.amount_out)?;
        mag_py.call_method0("__neg__")?
    } else {
        u256_to_py(py, res.amount_out)?
    };
    Ok((
        res.ok,
        res.reason,
        out_py,
        res.ticks_crossed,
        u256_to_py(py, res.sqrt_price_after)?,
    ))
}

#[cfg(feature = "python")]
#[pymodule]
fn rh_fastpath(m: &Bound<PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(decode_l2_msg_tx_hashes, m)?)?;
    m.add_function(wrap_pyfunction!(get_sqrt_ratio_at_tick, m)?)?;
    m.add_function(wrap_pyfunction!(get_tick_at_sqrt_ratio, m)?)?;
    m.add_function(wrap_pyfunction!(get_amount0_delta, m)?)?;
    m.add_function(wrap_pyfunction!(get_amount1_delta, m)?)?;
    m.add_function(wrap_pyfunction!(get_next_sqrt_price_from_input, m)?)?;
    m.add_function(wrap_pyfunction!(get_next_sqrt_price_from_output, m)?)?;
    m.add_function(wrap_pyfunction!(compute_swap_step, m)?)?;
    m.add_function(wrap_pyfunction!(quote_leg_v3_v4_step_loop, m)?)?;
    Ok(())
}
